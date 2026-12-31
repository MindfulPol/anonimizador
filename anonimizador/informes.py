"""Anonimización de informes y actas de la Inspección de Trabajo.

Sigue unas instrucciones cerradas: etiquetas con titular ((DNI TRABAJADOR_1), (CIF EMPRESA_1)...), borrado de
membretes, firmas y datos de validación, erratas unificadas y una tabla de equivalencias.

Los modelos locales solo ENUMERAN nombres y eligen entre opciones cerradas (¿trabajador o administrador?). Todo lo
demás (de quién es cada dato, numeración, letras, qué se borra) son reglas fijas: así el resultado es estable con
un modelo pequeño, que nunca reescribe el documento.

El texto se trata siempre por posiciones: el resultado son tramos (inicio, fin, sustituto), que word.py e
informe_pdf.py llevan a su sitio en el documento. Un sustituto vacío es un borrado.
"""
import json, logging, re, urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import core
from .core import fold

log = logging.getLogger(__name__)

SIN_TITULAR = '[DATO SIN TITULAR]'
MISMO_DOMICILIO = '[COMPROBAR SI ES EL MISMO DOMICILIO]'
MISMA_PERSONA = '[COMPROBAR: POSIBLE MISMA PERSONA]'

ROLES = ('TRABAJADOR', 'ADMINISTRADOR', 'REPRESENTANTE', 'TESTIGO', 'FAMILIAR', 'ASESORIA', 'PERSONA')
TIPO_DATO = {'EMPRESA': 'Empresa', 'TRABAJADOR': 'Trabajador', 'ASESORIA': 'Asesoría', 'ADMINISTRADOR': 'Administrador',
             'REPRESENTANTE': 'Representante', 'TESTIGO': 'Testigo', 'FAMILIAR': 'Familiar', 'PERSONA': 'Persona',
             'CIF': 'CIF', 'CCC': 'CCC', 'DNI': 'DNI/NIE', 'NIE': 'DNI/NIE', 'NAF': 'NAF', 'DIRECCION': 'Domicilio',
             'TELEFONO': 'Teléfono', 'CORREO': 'Correo electrónico', 'OS': 'Orden de servicio',
             'ACTA LIQUIDACION': 'Acta de liquidación', 'ACTA INFRACCION': 'Acta de infracción', 'ACTA': 'Acta',
             'MUNICIPIO': 'Municipio'}

PROVINCIAS = """A Coruña|La Coruña|Coruña|Álava|Albacete|Alicante|Almería|Asturias|Oviedo|Ávila|Badajoz|Barcelona|Burgos|Cáceres|
Cádiz|Cantabria|Santander|Castellón|Ciudad Real|Córdoba|Cuenca|Gerona|Girona|Granada|Guadalajara|Guipúzcoa|Huelva|Huesca|Jaén|
León|Lérida|Lleida|Logroño|Lugo|Madrid|Málaga|Murcia|Navarra|Pamplona|Orense|Ourense|Palencia|Las Palmas|Pontevedra|La Rioja|
Salamanca|Segovia|Sevilla|Soria|Tarragona|Santa Cruz de Tenerife|Tenerife|Teruel|Toledo|Valencia|Valladolid|Vizcaya|Bilbao|
Zamora|Zaragoza|Ceuta|Melilla|Vitoria|San Sebastián""".replace('\n', '').split('|')

PARTICULAS = {'DE', 'DEL', 'LA', 'LAS', 'LOS', 'EL', 'Y', 'I', 'E', 'DA', 'DO', 'DOS', 'VAN', 'VON'}
MAY = 'A-ZÁÉÍÓÚÜÑÇÀÈÌÒÙÂÊÎÔÛÄËÏÖ'
LEGAL = (r'(?:S\.?\s?L\.?\s?U\.?|S\.?\s?L\.?\s?L\.?|S\.?\s?L\.?\s?P\.?|S\.?\s?L\.?|S\.?\s?A\.?\s?U\.?|S\.?\s?A\.?|C\.?\s?B\.?|'
         r'S\.?\s?C\.?|S\.?\s?COOP\.?|SOCIEDAD\s+LIMITADA|SOCIEDAD\s+ANONIMA|SOCIEDAD\s+COOPERATIVA|COMUNIDAD\s+DE\s+BIENES)(?![A-Z])')


# ================================================================ utilidades
def lev(a, b, tope=3):
    """Distancia de edición (con tope, para no gastar tiempo en palabras que no se parecen)."""
    if abs(len(a) - len(b)) > tope:
        return tope + 1
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def solapa(s, e, tramos):
    return any(s < b and a < e for a, b, *_ in tramos)


def _limpio(s):
    return re.sub(r'\s+', ' ', s).strip()


def tapar(texto, tramos):
    """El mismo texto con los tramos en blanco: conserva las posiciones."""
    t = list(texto)
    for s, e, *_ in tramos:
        for i in range(s, e):
            if t[i] != '\n':
                t[i] = ' '
    return ''.join(t)


def aplicar(texto, tramos):
    out, pos = [], 0
    for s, e, r in tramos:
        out.append(texto[pos:s]); out.append(r); pos = e
    out.append(texto[pos:])
    return ''.join(out)


# ================================================================ ¿es un informe o un acta?
def es_informe(texto):
    f = fold(texto)
    titulo = bool(re.search(r'\bINFORME\b|I N F O R M E|\bACTA DE (?:LIQUIDACION|INFRACCION|OBSTRUCCION)|\bDILIGENCIA\b', f))
    señales = [r'\bSUB ?INSPECTORA?\b|\bINSPECTORA? DE TRABAJO', r'ACTUACIONES (?:PRACTICADAS|INSPECTORAS)|ACTUACION INSPECTORA',
               r'HECHOS (?:COMPROBADOS|PROBADOS|CONSTATADOS)', r'\bQUE SUSCRIBE\b|\bACTUANTE\b', r'ORDEN DE SERVICIO',
               r'VISITA DE INSPECCION', r'INSPECCION DE TRABAJO']
    return titulo and sum(bool(re.search(p, f)) for p in señales) >= 2


# ================================================================ borrados: membrete, validación y firma
_MEMBRETE_VOCAB = set("""MINISTERIO DE DEL LA LAS EL LOS Y E TRABAJO ECONOMIA SOCIAL ORGANISMO ESTATAL INSPECCION SEGURIDAD PROVINCIAL
DIRECCION TESORERIA GENERAL AGENCIA TRIBUTARIA INSTITUTO NACIONAL SERVICIO PUBLICO EMPLEO HACIENDA TERRITORIAL UNIDAD
ESPECIALIZADA GOBIERNO ESPANA SECRETARIA ESTADO MIGRACIONES INCLUSION FUNCION DELEGACION SUBDELEGACION ESPECIAL ITSS TGSS INSS
SEPE AEAT""".split()) | {w for p in PROVINCIAS for w in fold(p).split()}
_MEMBRETE_FUERTE = re.compile(r'MINISTERIO|ORGANISMO|INSPECCION|TESORERIA|AGENCIA|INSTITUTO|SEGURIDAD|ECONOMIA|DELEGACION|HACIENDA|'
                              r'GOBIERNO|SOCIAL|SERVICIO PUBLICO')
_CONTACTO = re.compile(r'^\W*(?:TFNO|TELF?|TELEFONO|FAX|CORREO ELECTRONICO|E-?MAIL|CODIGO DIR3|DIR3|C\.?P\.?:|(?:0[1-9]|[1-4]\d|5[0-2])\d{3}\b|'
                       r'(?:PZA|PLAZA|C/|CALLE|AVDA|AVENIDA|PASEO|PS)\b)|^\W*[\w.+-]+@[\w.-]+\W*$')
_VALIDACION = re.compile(r'^\W*(?:C\.?S\.?V\.?\b|CODIGO (?:SEGURO|DE VERIFICACION|ELECTRONICO)|DIRECCION DE VALIDACION|FIRMANTES?\b|'
                         r'SELLO DE TIEMPO|VERIFICACION\b.*(?:HTTP|WWW)|(?:PUEDE|PODRA) (?:VERIFICAR|COMPROBAR).*(?:HTTP|WWW|SEDE|CSV)|'
                         r'HTTPS?://|WWW\.)|\bCSV\s*:|SELLO DE TIEMPO|CODIGO SEGURO DE VERIFICACION')
_VALOR_SUELTO = re.compile(r'^\W*(?:(?:FECHA|HORA)\b.*|HTTPS?://\S+|WWW\.\S+|[A-Z0-9-]{10,}|[\d/:. -]{6,}(?:\s*(?:UTC|CET|CEST|GMT)\S*)?)\W*$')
_FIRMA = re.compile(r'^\W*(?:FDO\b|FIRMADO\b|(?:DOCUMENTO |ESTE DOCUMENTO (?:HA SIDO )?)?FIRMADO (?:ELECTRONICA|DIGITAL)|FIRMA (?:ELECTRONICA|DIGITAL)|'
                    r'V\W{0,2}[O0]?\W{0,2}\s?B\W{0,2}[O0]?\b\W*$)')
_CARGO = re.compile(r'^\W*(?:(?:EL|LA|LOS|LAS)\s+)?(?:SUB ?INSPECTOR|INSPECTOR|JEF[AE]\b|DIRECTORA?\b)[A-Z ,./ªº()-]*$')
_MES = r'(?:ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|AGOSTO|SEPTIEMBRE|SETIEMBRE|OCTUBRE|NOVIEMBRE|DICIEMBRE)'
_LUGAR_FECHA = re.compile(r'^\W*(?:EN\s+)?[A-Z][A-Z .\-]{1,40},?\s+(?:A\s+)?(?:FECHA\s+)?\d{1,2}\s+DE\s+' + _MES + r'\s+(?:DE|DEL)\s+\d{4}\W*$')
_PAGINA = re.compile(r'^\W*(?:PAG(?:INA)?\.?\s*)?\d{0,3}\s*(?:(?:DE|/)\s*\d{0,3})?\W*$')


def es_membrete(linea):
    """Línea formada solo por palabras de organismos, en mayúsculas ("INSPECCIÓN PROVINCIAL", "SOCIAL DE ZAMORA")."""
    if any(c.islower() for c in linea):
        return False
    w = re.findall(r'[A-Z]+', fold(linea))
    return bool(w) and all(x in _MEMBRETE_VOCAB for x in w) and bool(_MEMBRETE_FUERTE.search(fold(linea)))


def es_contacto(linea):
    return bool(_CONTACTO.search(fold(linea)))


def es_validacion(linea):
    return bool(_VALIDACION.search(fold(linea)))


def es_pagina(linea):
    return bool(_PAGINA.match(fold(linea)))


def _parece_nombre(linea):
    w = re.findall(r"[^\W\d_]+", linea)
    sig = [x for x in w if fold(x) not in PARTICULAS]
    return 2 <= len(sig) <= 6 and all(x[0].isupper() for x in sig) and not re.search(r'[\d:;@]', linea) \
        and not (set(map(fold, w)) & _NO_PERSONA)


def _lineas(texto):
    out, pos = [], 0
    for ln in texto.split('\n'):
        out.append((pos, pos + len(ln), ln)); pos += len(ln) + 1
    return out


def limpiar(texto):
    """Qué líneas se borran enteras. Devuelve (tramos, nombres de quienes firman)."""
    ls = _lineas(texto)
    f = [fold(x[2]) for x in ls]
    vacia = [not x.strip() for x in f]
    quitar, firmantes = set(), []

    def vecina(i, paso):
        i += paso
        while 0 <= i < len(ls) and (vacia[i] or es_pagina(ls[i][2])):     # la firma puede empezar en una página y seguir en otra
            i += paso
        return i if 0 <= i < len(ls) else None

    for i, (_, _, ln) in enumerate(ls):
        if vacia[i]:
            continue
        if es_membrete(ln):
            quitar.add(i)
            j = vecina(i, 1)          # datos de contacto justo debajo del membrete
            while j is not None and (es_contacto(ls[j][2]) and len(ln) < 90):
                quitar.add(j); j = vecina(j, 1)
        elif es_validacion(ln):
            quitar.add(i)
            for paso in (1, -1):
                j, n = vecina(i, paso), 0
                while j is not None and n < 4 and (_VALOR_SUELTO.match(f[j]) or es_validacion(ls[j][2])) \
                        and not re.match(r'\W*FECHA\W+\d\S+\s*$', f[j] if paso == -1 else ''):
                    quitar.add(j); j = vecina(j, paso); n += 1
            m = re.search(r'(?i)firmantes?\s*:?\s*(.+)', ln)
            if m:
                firmantes.append(re.split(r'(?i)\bfecha\b|\d|\|', m.group(1))[0])

    # "MINISTERIO / DE TRABAJO / Y ECONOMÍA SOCIAL": trozos de membrete partidos en líneas
    for i, (_, _, ln) in enumerate(ls):
        if i in quitar or vacia[i] or any(c.islower() for c in ln):
            continue
        w = re.findall(r'[A-Z]+', f[i])
        if w and all(x in _MEMBRETE_VOCAB for x in w) and {vecina(i, 1), vecina(i, -1)} & quitar:
            quitar.add(i)

    firma = lambda i: bool(_FIRMA.search(f[i])) and len(f[i]) < 160
    parte = lambda i: firma(i) or bool(_CARGO.match(f[i])) and len(f[i]) < 110 or bool(_LUGAR_FECHA.match(f[i]))
    ultimo = max((i for i in range(len(ls)) if not vacia[i] and i not in quitar and not es_pagina(ls[i][2])), default=-1)
    semillas = [i for i in range(len(ls)) if not vacia[i] and firma(i)]
    # un cargo o "Zamora, a 3 de marzo de 2025" al final del todo, aunque no haya "Fdo."
    j = ultimo
    while j is not None and j >= 0 and (i := j) not in semillas and parte(i):
        semillas.append(i); j = vecina(i, -1)
    for i in semillas:
        quitar.add(i)
        m = re.search(r'(?i)(?:fdo\.?|firmado(?:\s+por)?)\s*[:.]?\s*(.+)', ls[i][2])
        if m and _parece_nombre(m.group(1)):
            firmantes.append(m.group(1))
        for paso in (-1, 1):
            j = vecina(i, paso)
            while j is not None and (parte(j) or j in quitar or _parece_nombre(ls[j][2])
                                     or re.match(r'\W*(?:DE TRABAJO|DE EMPLEO|Y SEGURIDAD SOCIAL)\W*$', f[j])):
                if j not in quitar and _parece_nombre(ls[j][2]) and not parte(j):
                    firmantes.append(ls[j][2])
                quitar.add(j); j = vecina(j, paso)
    return [(ls[i][0], ls[i][1], '') for i in sorted(quitar) if ls[i][1] > ls[i][0]], [_limpio(x) for x in firmantes]


# ================================================================ personas
_NO_PERSONA = set("""TRABAJADOR TRABAJADORA TRABAJADORES TRABAJADORAS EMPRESA EMPRESARIO EMPRESARIA EMPRESAS SUBINSPECTOR SUBINSPECTORA
INSPECTOR INSPECTORA INSPECCION SEGURIDAD SOCIAL TRABAJO EMPLEO JEFATURA TESORERIA GENERAL MINISTERIO ORGANISMO AGENCIA ACTA ACTAS
LIQUIDACION INFRACCION INFORME CAMPANA CONVENIO LEY REAL DECRETO REGLAMENTO ARTICULO CONCLUSION HECHOS ACTUACIONES FUNDAMENTACION
ORDEN SERVICIO CENTRO ADMINISTRADOR ADMINISTRADORA ENCARGADO ENCARGADA GERENTE CALLE AVENIDA PLAZA SISTEMA ESTATUTO TEXTO BASE
CODIGO CUENTA PRIMERO SEGUNDO TERCERO CUARTO QUINTO SEXTO SEPTIMO OCTAVO NOVENO DECIMO REGISTRO MERCANTIL FUNCIONARIO FUNCIONARIA
ACTUANTE ASUNTO FECHA DESTINATARIO SOCIEDAD LIMITADA""".split())
_TRATO = re.compile(r'^\W*(?:(?:D|DON|DÑA|DNA|DOÑA|DONA|Dª|Dña|SR|SRA|SRES|FDO|FIRMADO|TRABAJADORA?|NOMBRE|ENCARGAD[OA]|EMPRESARI[OA]|'
                    r'ADMINISTRADORA?|(?:SUB)?INSPECTORA?)\b[\s.:ªº]*)+', re.I)
_COMUNES_TILDE = set("""MARIA JOSE JESUS ANGEL ANGELA ANDRES RAMON RAUL RUBEN OSCAR VICTOR HECTOR IVAN ADRIAN SEBASTIAN MARTIN JOAQUIN
AGUSTIN FERMIN VALENTIN BENJAMIN TOMAS NICOLAS ELIAS MATIAS MONICA VERONICA ROCIO SOFIA LUCIA INES BELEN ASUNCION CONCEPCION
ENCARNACION GARCIA DIAZ LEON GARZON CALDERON RINCON CHACON ALARCON MILLAN ROMAN DURAN FARINAS BERMUDEZ PENA""".split()) - {'PENA', 'FARINAS'}


def toks_nombre(s):
    """Palabras que cuentan para comparar nombres: sin partículas ni tratamientos. "Mª" es María."""
    s = re.sub(r'\bM[ªa]\.?(?=\s)', 'MARIA', s)
    return [t for t in re.findall(r'[A-Z]+', fold(s)) if t not in PARTICULAS]


def limpiar_nombre(s):
    s = _TRATO.sub('', _limpio(s)).strip(' .,;:()-"“”')
    w = re.findall(r"[^\W\d_]+", s)
    sig = [x for x in w if fold(x) not in PARTICULAS]
    if re.search(r'\d', s) or len(sig) < 2 or sum(len(x) >= 3 for x in sig) < 2 or len(sig) > 7:
        return None
    if any(not x[0].isupper() for x in sig) or set(map(fold, sig)) & _NO_PERSONA:
        return None
    if any(p in fold(s) for p in core.PUBLIC) or re.search(LEGAL + r'\W*$', fold(s)):
        return None
    return s


def _tok_igual(a, b):
    """0 = iguales, 1 = una letra de diferencia (errata), None = palabras distintas."""
    if a == b:
        return 0
    if min(len(a), len(b)) == 1 and a[0] == b[0]:      # inicial: "J. Pérez"
        return 0
    if min(len(a), len(b)) < 4 or lev(a, b, 1) > 1:
        return None
    # Antonio/Antonia, Juan/Juana, Mario/María: son nombres distintos, no erratas
    if (a[:-1] == b[:-1] and {a[-1], b[-1]} == {'O', 'A'}) or a + 'A' == b or b + 'A' == a:
        return None
    return 1


def comparar_nombres(a, b):
    """'igual', 'errata', 'parcial' o None. a y b son listas de palabras, en cualquier orden."""
    corto, largo = sorted((a, b), key=len)
    libres, erratas = list(largo), 0
    for t in corto:
        op = sorted(((d, x) for x in libres if (d := _tok_igual(t, x)) is not None), key=lambda x: x[0])
        if not op:
            return None
        erratas += op[0][0]; libres.remove(op[0][1])
    if sum(len(t) > 1 for t in corto) < 2 or erratas > 1:
        return None
    if libres:
        return 'parcial'
    return 'errata' if erratas else 'igual'


@dataclass(eq=False)
class Entidad:
    clase: str                                     # PERSONA, EMPRESA
    formas: Counter = field(default_factory=Counter)
    rol: str = ''
    menciones: list = field(default_factory=list)  # (doc, inicio, fin)
    funcionario: bool = False
    etiqueta: str = ''                             # TRABAJADOR_1, sin paréntesis
    dnis: Counter = field(default_factory=Counter)
    homonimo: object = None                        # otra persona con el mismo nombre
    dudosa: object = None                          # posible misma persona

    def toks(self):
        return toks_nombre(max(self.formas, key=lambda s: len(toks_nombre(s))))


def _patron(palabras, sep=r'[\s,.]+'):
    return r'(?<![A-Z0-9])' + sep.join(map(re.escape, palabras)) + r'(?![A-Z0-9])'


# ================================================================ datos con número
@dataclass(eq=False)
class Dato:
    tipo: str
    clave: str
    menciones: list = field(default_factory=list)     # (doc, inicio, fin, texto)
    titulares: list = field(default_factory=list)
    etiqueta: str = ''
    dudoso: object = None

    def equivalencia(self):
        n = Counter(_limpio(m[3]) for m in self.menciones)
        if self.tipo == 'DIRECCION':
            return max(n, key=len)
        return max(n, key=lambda k: (n[k], len(k)))


_NUM = r'(?:N\s?[ºO°.]{1,2}|NUM(?:ERO)?\.?)?'
_DNI_ROT = r'(?:(?:D\.?\s?N\.?\s?I\.?|N\.?\s?I\.?\s?E\.?|N\.?\s?I\.?\s?F\.?)(?:\s?/\s?(?:N\.?I\.?[EF]\.?))?\s*' + _NUM + r'\s*[:.]?\s*)'
RX_DNI = re.compile(r'(?<![A-Z0-9])' + _DNI_ROT + r'?(?P<v>(?<![A-Z0-9,.])(?:[XYZ][ .-]?\d{7}|\d{2}\.?\d{3}\.?\d{3})[ .-]{0,2}[A-Z])(?![A-Z0-9])')
RX_CIF = re.compile(r'(?<![A-Z0-9])(?P<v>[ABCDEFGHJNPQRSUVW][ -]?\d{2}\.?\d{3}\.?\d{2}[0-9A-J])(?![A-Z0-9])')
RX_IBAN = re.compile(r'(?:IBAN\s*' + _NUM + r'\s*:?\s*)?(?<![A-Z0-9])(?:ES\d{2}(?:[\s-]?\d{4}){5}|\d{4}[\s-]\d{4}[\s-]\d{2}[\s-]\d{10})(?!\d)')
RX_OS = re.compile(r'(?:(?<![A-Z.])(?:OO?\.?\s?SS?\.?)\s*' + _NUM + r'\s*:?\s*)?(?<![\d/])(?P<v>\d{1,2}/\d{7}/\d{2})(?![\d/])')
RX_LARGO = re.compile(r'(?<![\d.,/A-Z])(?P<v>\d{2}[ /-]?\d{7,8}[ /-]?\d{2})(?![\d/]|[.,]\d)')
RX_ACTA = re.compile(r'(?<![\d.,/A-Z])(?P<v>[IL]?[ -]?\d{15}|[IL]?\d{2,3}[/-]?20\d{2}[/-]?\d{6,9})(?![\d/])')
RX_ACTA_ROT = re.compile(r'ACTAS?\s+(?:DE\s+(?P<t>LIQUIDACION|INFRACCION)\s+)?(?:' + _NUM + r')\s*:?\s*(?P<v>[A-Z]{0,2}\d[\d/ -]{4,20}\d)(?![\d/])')
RX_EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
RX_TEL = re.compile(r'(?<![\d.,/])(?:\+34 ?|0034 ?)?[6789]\d{1,2}(?:[ .]?\d{2,3}){2,3}(?![\d/]|[.,]\d)')
RX_TEL_PARTIDO = re.compile(r'(?<![\d.,/])[6789]\d{1,2}(?:[ .\n]\d{2,3}){2,3}(?![\d/]|[.,]\d)')      # "980 11\n22 33", solo con rótulo
RX_URL = re.compile(r'(?:HTTPS?://|WWW\.)[^\s)]*[^\s).,;]')
RX_EXPTE = re.compile(r'(?:N\S{0,3}\s*(?:DE\s+)?)?(?:EXPEDIENTE|EXPTE\.?|REGISTRO (?:DE )?(?:ENTRADA|SALIDA))\s*' + _NUM + r'\s*:?\s*(?P<v>(?=[A-Z0-9/.-]*\d{3})[A-Z0-9][A-Z0-9/.-]*[A-Z0-9])')
_GOB = re.compile(r'@(?:[\w-]+\.)*(?:GOB\.ES|MITES\.\w+|SEG-SOCIAL\.ES|SEPE\.ES|AEAT\.ES|ITSS\.\w+)$')

# ---- domicilios
_VIA = (r'(?:C/|CL\.|CALLE|AVDA\.?|AVENIDA|AV\.|PASEO|P[ºO°]\.?|PLAZA|PZA\.?|PLZA\.?|CTRA\.?|CARRETERA|URB\.|URBANIZACION|'
        r'POL(?:IGONO)?\.?(?:\s+IND(?:USTRIAL)?\.?)?|CAMINO|TRAVESIA|TRVA\.?|RONDA|GLORIETA|CUESTA|AUTOVIA)')
RX_VIA = re.compile(r'(?<![A-Z0-9])' + _VIA + r'(?=[\s.:]|(?<=/)[A-Z])')
_CORTE = {'CON', 'DONDE', 'SIENDO', 'EN', 'PARA', 'A', 'QUE', 'DESDE', 'SE', 'HASTA', 'POR', 'CUYO', 'CUYA', 'SEGUN', 'HACIENDO', 'NO',
          'DEDICADA', 'DEDICADO', 'CNAE', 'TELEFONO', 'TFNO', 'TEL', 'CIF', 'CCC', 'DNI', 'NIE', 'NIF', 'NAF', 'E-MAIL', 'CORREO', 'ES'}
_PIEZA = {'N', 'NO', 'NUM', 'NUMERO', 'S/N', 'SN', 'PISO', 'PTA', 'PUERTA', 'ESC', 'ESCALERA', 'BAJO', 'BJ', 'LOCAL', 'NAVE', 'PORTAL',
          'KM', 'PK', 'BLOQUE', 'BQ', 'IZQ', 'IZQDA', 'DCHA', 'PLANTA', 'PARCELA', 'CP', 'C.P', 'ENTREPLANTA', 'ATICO', 'OFICINA', 'EDIFICIO'}


def fin_domicilio(t, ini, tope):
    """Hasta dónde llega un domicilio que empieza en ini: calle, número, piso, código postal y municipio."""
    f = fold(t)
    m = RX_VIA.match(f, ini)
    pos = fin = m.end() if m else ini
    numero = False
    for m in re.compile(r'(\s*)([,(–-]?)(\s*)([^\s,;()]+)(\)?)').finditer(t, pos, tope):
        if m.start() != pos:                          # un signo que no forma parte de un domicilio
            break
        sep, pal, cierre = m.group(2), m.group(4), m.group(5)
        if '\n\n' in m.group(1) + m.group(3):
            break
        nucleo = pal.strip('.:ºª°')
        F = fold(nucleo)
        cp = re.match(r'(?:C\.?P\.?:?)?\d{5}(?:\W|$)', fold(pal))
        if numero and F in ('Y', 'E'):
            break
        if F in ('Y', 'E'):
            sig = re.compile(r'\s+(\S+)').match(t, m.end())
            if not sig or not sig.group(1)[0].isupper() or RX_VIA.match(fold(t), sig.start(1)):
                break
        elif F in _CORTE and not (F == 'NO' and re.match(r'\W*\d', t[m.end():m.end() + 4])) and not (F == 'A' and numero and nucleo.isupper()):
            break
        elif not (re.search(r'\d', F) or F in _PIEZA or F in PARTICULAS or nucleo[:1].isupper() or not nucleo or cp):
            break
        if sep == '(' and not (cierre or re.match(r'[^()\n]{0,30}\)', t[m.end():])):
            break
        if sep == '(' and not nucleo[:1].isupper():
            break
        if sep == '(' and (F in _CORTE or re.search(r'\d{4}', F) and not cp):
            break
        if re.search(r'\d', F) or F in ('S/N', 'SN'):
            numero = True
        pos = m.end()
        if F not in PARTICULAS:
            fin = pos
        if pal.endswith('.') and F not in _PIEZA and numero:                      # fin de frase: "Calle Luna, 12. Atiende..."
            sig = re.compile(r'\s+([^\s,;()]+)').match(t, m.end())
            if len(F) > 2 or sig and sig.group(1)[0].isupper() and fold(sig.group(1)).strip('.:') not in _PIEZA:
                break
        if pal.endswith(':') and not cp and F not in _PIEZA:
            break
    while fin > ini and t[fin - 1] in ' \n.,;:-–':
        fin -= 1
    if t[ini:fin].count('(') < t[ini:fin].count(')'):
        fin -= 1
    return fin, numero


def clave_domicilio(s):
    """Calle + números, sin tipo de vía, CP ni municipio: "C/ Mayor 5" y "Calle Mayor, 5" dan lo mismo."""
    f = RX_VIA.sub(' ', fold(s), count=1)
    f = re.sub(r'\bC\.?P\.?\s*:?\s*\d{5}\b|\b\d{5}\b.*$', ' ', f)
    f = re.sub(r'\b(?:N[ºO°]?\.?|NUM\.?|NUMERO|KM|PISO|PTA|PUERTA)(?=[\s\d.])', ' ', f)
    t = re.findall(r'[A-Z]+|\d+', f)
    i = next((k for k, x in enumerate(t) if x.isdigit()), len(t))
    calle = tuple(x for x in t[:i] if x not in PARTICULAS)
    resto = []
    for x in t[i:]:
        if x.isdigit() or len(x) <= 4 and x not in PARTICULAS:   # 5, 1, A, IZQ... y se para en el municipio
            resto.append(x)
        else:
            break
    return calle, tuple(resto)


# ================================================================ modelo local: preguntas cerradas
def _preguntar(model, prompt, timeout=300, tokens=2048):
    body = {'model': model, 'stream': False, 'think': False, 'messages': [{'role': 'user', 'content': prompt}],
            'options': {'temperature': 0, 'num_ctx': 8192, 'num_predict': tokens}}
    req = urllib.request.Request(core.OLLAMA_URL + '/api/chat', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    r = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    txt = r['message']['content']
    m = re.search(r'\{.*\}', txt, re.S)
    return json.loads(m.group()) if m else {}


PROMPT_DETECTAR = """Eres un detector de datos en informes de la Inspección de Trabajo. Extrae TODAS las menciones de:
- PERSONA: nombre y apellidos de personas físicas, en cualquier orden. No incluyas cargos ("la subinspectora", "el trabajador").
- EMPRESA: razón social, nombre comercial o siglas de empresas privadas, aseguradoras, asesorías o autónomos, aunque no lleven S.L. o S.A. NO incluyas organismos públicos (Inspección, TGSS, Tesorería, INSS, SEPE, Ministerios) ni programas informáticos.
- DIRECCION: domicilios completos (calle, número, piso, código postal y municipio).
- LUGAR: municipios, localidades y provincias, aunque aparezcan sueltos.
Copia cada mención EXACTAMENTE como aparece. No incluyas importes, fechas, conceptos salariales ni normas.
Responde SOLO con JSON: {{"entidades": [{{"texto": "...", "tipo": "PERSONA|EMPRESA|DIRECCION|LUGAR"}}]}}

TEXTO:
<<<
{chunk}
>>>"""

PROMPT_ROLES = """En un informe de la Inspección de Trabajo aparecen los nombres de la lista, cada uno con frases donde sale marcado como <<nombre>>.
Para cada uno elige UNA opción según lo que dicen las frases:
- TRABAJADOR: trabaja o trabajó en la empresa (también encargados y empleados)
- ADMINISTRADOR: administrador de la empresa
- REPRESENTANTE: representa a la empresa o tiene poderes
- TESTIGO: testigo
- FAMILIAR: familiar de alguien, sin que conste que trabaje
- ASESORIA: asesor, gestor o asesoría
- AUTONOMO: empresario individual, dueño del negocio
- EMPRESA: empresa privada, aseguradora o marca comercial
- FUNCIONARIO: inspector, subinspector o funcionario
- ORGANISMO: organismo público, sistema informático, norma o concepto que no es una empresa
- NO_CONSTA: las frases no lo dicen
Responde SOLO con JSON: {{"respuestas": [{{"n": 1, "opcion": "..."}}]}}

{lista}"""

PROMPT_SENSIBLE = """De la frase de un informe hay que borrar SOLO lo que revele {que}. Copia EXACTAMENTE el trozo más corto que hay que borrar para que no se sepa y la frase siga teniendo sentido. Si la frase no revela nada de eso, deja la lista vacía.
Responde SOLO con JSON: {{"borrar": ["..."]}}

FRASE: {frase}"""

SENSIBLES = [
    ('que hubo una denuncia o quién la puso', re.compile(r'\bDENUNCI(?:A|AS|ANTE|ANTES|ADO POR)\b'), 'una referencia a una denuncia'),
    ('la enfermedad o el diagnóstico de una persona (puede quedar "incapacidad temporal")',
     re.compile(r'\b(?:DIAGNOSTIC\w+|DEPRESI\w+|ANSIEDAD|CANCER|LUMBALGIA|FRACTURA|TRASTORNO|EMBARAZ\w+|DISCAPACIDAD|PATOLOGIA|VIH|HERNIA|TUMOR|INFARTO)\b'), 'un dato de salud'),
    ('la afiliación sindical de una persona',
     re.compile(r'\b(?:AFILIAD[OA]S? (?:A|AL) (?!LA SEGURIDAD|REGIMEN)|AFILIACION SINDICAL|CC\.? ?OO\b|COMISIONES OBRERAS|UGT|UNION GENERAL DE TRABAJADORES|CGT|CSIF|USO\b(?= \())'), 'una afiliación sindical'),
    ('la situación de extranjería de una persona (permisos, nacionalidad, asilo)',
     re.compile(r'\b(?:AUTORIZACION (?:ADMINISTRATIVA )?(?:DE|PARA) (?:RESIDENCIA|TRABAJAR)|PERMISO DE (?:RESIDENCIA|TRABAJO)|TARJETA DE RESIDENCIA|SITUACION (?:IR)?REGULAR|ASILO|PROTECCION INTERNACIONAL|NACIONALIDAD|EXTRANJERIA)\b'), 'una situación de extranjería'),
]

_CONTEXTO_ROL = [   # (rol, patrón antes del nombre, patrón después, peso)
    ('FUNCIONARIO', r'(?:SUB ?INSPECTORA?|INSPECTORA?|FUNCIONARI[OA])(?: \w+){0,6}[\s,:]*$', r'^[\s,]*(?:SUB ?INSPECTORA?|INSPECTORA? DE)', 6),
    ('TRABAJADOR', r'(?:TRABAJADOR(?:A|ES|AS)?|EMPLEAD[OA]S?|OPERARI[OA]S?|CAMARER[OA]S?)\W*(?:DON|DONA|D|DNA|SR|SRA|MENCIONAD[OA])?\W*$', None, 3),
    ('TRABAJADOR', None, r'^.{0,60}?(?:FIGURA(?:DO)?|(?:HA )?(?:FIGURADO|CAUSADO|ESTADO)|CONSTA|SE ENCUENTRA)\s+(?:DAD[OA] DE|EN|DE)\s+(?:ALTA|BAJA)', 5),
    ('TRABAJADOR', None, r'^.{0,60}?(?:PREST[OA]\w* (?:SUS )?SERVICIOS|TRABAJA(?:N|BA|BAN)?\b|(?:ES|DICE SER|MANIFIESTA SER)\s+(?:EL |LA |UN |UNA )?(?:ENCARGAD|EMPLEAD|CAMARER|TRABAJADOR))', 3),
    ('ADMINISTRADOR', r'ADMINISTRADOR(?:A|ES)?(?: UNIC[OA]| SOLIDARI[OA]S?| MANCOMUNAD[OA]S?)?(?: DE LA (?:EMPRESA|SOCIEDAD|MERCANTIL))?\W*(?:ES )?(?:DON|DONA|D|DNA)?\W*$', r'^[^.;]{0,45}?\bADMINISTRADORA?\b', 4),
    ('REPRESENTANTE', r'(?:REPRESENTANTE(?: LEGAL)?|REPRESENTAD[OA] POR|APODERAD[OA])(?: DE LA (?:EMPRESA|SOCIEDAD|MERCANTIL))?\W*(?:DON|DONA|D|DNA)?\W*$', r'^[^.;]{0,45}?(?:EN REPRESENTACION|(?:COMO|CALIDAD DE) (?:REPRESENTANTE|APODERAD))', 4),
    ('TESTIGO', r'TESTIGOS?\W*(?:DON|DONA|D|DNA)?\W*$', r'^[^.;]{0,30}?(?:COMO|CALIDAD DE) TESTIGO', 4),
    ('ASESORIA', r'(?:ASESORA?|ASESORIA|GESTORA?|GESTORIA|GRADUAD[OA] SOCIAL)(?: LABORAL| DE LA EMPRESA)?\W*(?:DON|DONA|D|DNA)?\W*$', r'^[^.;]{0,30}?(?:ASESORA?\b|ASESORIA|GESTORA?\b|GESTORIA|GRADUAD[OA] SOCIAL)', 4),
    ('AUTONOMO', r'(?:EMPRESARI[OA](?: INDIVIDUAL| AUTONOM[OA])?|AUTONOM[OA]|TITULAR DEL (?:NEGOCIO|BAR|ESTABLECIMIENTO|RESTAURANTE))\W*(?:DON|DONA|D|DNA)?\W*$', r'^[^.;]{0,45}?(?:EMPRESARI[OA] (?:INDIVIDUAL|AUTONOM)|TRABAJADORA? (?:AUTONOM|POR CUENTA PROPIA)|TITULAR DEL (?:NEGOCIO|BAR|ESTABLECIMIENTO))', 5),
    ('FAMILIAR', r'\b(?:SU|EL|LA) (?:HIJ[OA]|PADRE|MADRE|HERMAN[OA]|ESPOS[OA]|MARIDO|MUJER|CONYUGE|SOBRIN[OA]|PRIM[OA]|CUNAD[OA]|PAREJA)\W*(?:DON|DONA|D|DNA)?\W*$', None, 2),
]
_PALABRA_ROL = {'TESTIGO': r'\bTESTI(?:GO|FIC)', 'ADMINISTRADOR': r'\bADMINISTR', 'REPRESENTANTE': r'\b(?:REPRESENT|APODERAD|PODER)',
                'ASESORIA': r'\b(?:ASESOR|GESTOR|GRADUAD)'}
_PARENTESCO = re.compile(r'\b(?:HIJ[OA]|PADRE|MADRE|HERMAN[OA]|ESPOS[OA]|MARIDO|MUJER|SOBRIN[OA]|PRIM[OA]|ABUEL[OA]|NIET[OA]|TI[OA])\W+(?:DON\W+|DONA\W+|D\W+|DNA\W+)?$')
_NO_EMPRESA = re.compile(r'\b(?:CC\.? ?OO\b|COMISIONES OBRERAS|UGT|UNION GENERAL DE TRABAJADORES|CSIF|CGT|SINDICATO|TGSS|INSS|SEPE|AEAT|ITSS|E-?SIL|CASIA|IRPF|IVA|CRA|LGSS|TRLGSS|RGCL|CNAE|RED|SILTRA|SISTEMA|INFORMACION|JEFATURA|LEY|REGLAMENTO|'
                         r'ESTATUTO|CODIGO|MINISTERIO|INSPECCION|SUBINSPECTORA?|SEGURIDAD|SOCIAL|AGENCIA|CAMPANA|BOE|RETRIB\w*|INCENTIVOS|TRABAJADOR(?:ES)?|EMPRESAS?|ESCALA|BASE|DATOS)\b')


# ================================================================ el caso
@dataclass
class Fila:
    etiqueta: str
    equivalencia: str
    tipo: str
    titular: str
    observaciones: str = ''


class Caso:
    """Uno o varios documentos del mismo asunto: comparten etiquetas y tabla."""

    def __init__(self, textos, borrados=None):
        self.textos = list(textos)
        self.previos = [list(b) for b in (borrados or [[] for _ in textos])]   # tramos que ya vienen marcados para borrar
        self.avisos, self.sin_quitar = [], []
        self.firmantes, self.borrar = [], []
        for t, prev in zip(self.textos, self.previos):
            q, nombres = limpiar(tapar(t, prev))
            self.borrar.append(prev + q)
            self.firmantes += nombres
        self.vistos = [tapar(t, b) for t, b in zip(self.textos, self.borrar)]   # texto sin lo borrado
        self.candidatos = defaultdict(set)      # tipo -> textos propuestos por los detectores
        self.filas, self.tramos, self.personas, self.empresas, self.datos = [], [], [], [], []

    # ------------------------------------------------------------ 1. detección
    def detectar(self, llm=None, gliner=False, progreso=None):
        for di, t in enumerate(self.vistos):
            if gliner:
                self._gliner(t, progreso, di)
            if llm:
                self._llm(t, llm, progreso, di)

    def _gliner(self, t, progreso, di):
        for s, tipo in core.detect_gliner(t, on_chunk=lambda i, n: progreso and progreso('gliner', di, i, n)):
            if tipo in ('PERSONA', 'EMPRESA', 'DIRECCION'):
                self.candidatos[tipo].add(s)

    def _llm(self, t, model, progreso, di):
        partes = list(core.chunks(core.llm_view(t), 2500, 250))
        for i, ch in enumerate(partes):
            if progreso:
                progreso('llm', di, i, len(partes))
            try:
                ents = _preguntar(model, PROMPT_DETECTAR.format(chunk=ch)).get('entidades', [])
            except Exception as e:
                log.warning('LLM error: %s', type(e).__name__)
                self._avisar('', 'El modelo de IA falló en una parte del documento: puede haber nombres sin quitar', 'Documento %d' % (di + 1), grave=True)
                continue
            fch = fold(ch)
            for e in ents:
                s = str(e.get('texto', '')).strip() if isinstance(e, dict) else ''
                if len(s) >= 3 and fold(s) in fch:                 # nada inventado
                    self.candidatos[e.get('tipo', '')].add(s)

    # ------------------------------------------------------------ avisos
    def _avisar(self, etiqueta, texto, donde='', grave=False):
        """etiqueta puede ser una Entidad o un Dato: se convierte en texto al final, cuando ya hay numeración."""
        if not any(a[0] is etiqueta and a[1] == texto and a[2] == donde for a in self.avisos):
            self.avisos.append([etiqueta, texto, donde])
        if grave:
            self.sin_quitar.append(texto)

    def _donde(self, menciones):
        """Apartados donde aparecen unas menciones: "Hechos comprobados, PRIMERO"."""
        out = []
        for d, s, *_ in menciones:
            sec, ordinal = '', ''
            for a, _, ln in _lineas(self.vistos[d][:s + 1]):
                f = fold(ln).strip()
                m = re.match(r'(PRIMERO|SEG?UN?D?NO|SEGUNDO|TERCERO|CUARTO|QUINTO|SEXTO|SEPTIMO|OCTAVO|NOVENO|DECIMO)\W', f)
                if m:
                    ordinal = m.group(1)
                elif re.match(r'(?:[\dIVX]+[.)-]*\s*)?(?:ANTECEDENTES|ACTUACION\w*|HECHOS|FUNDAMENT\w+|CONCLUSI\w+|NORMATIVA|PROPUESTA|INFRACCION\w*)[A-Z ]*\W*$', f):
                    sec, ordinal = re.sub(r'^[\dIVX]+[.)-]+\s*', '', ln.strip()).strip(' :.').capitalize(), ''
            x = ', '.join(filter(None, [f'Doc. {d + 1}' if len(self.textos) > 1 else '', sec or 'Cabecera', ordinal]))
            if x not in out:
                out.append(x)
        return '; '.join(out[:6])

    # ------------------------------------------------------------ 2. resolver
    def resolver(self, llm=None):
        self.ocupado = [[] for _ in self.textos]      # tramos ya asignados: (inicio, fin, objeto)
        self._borrar_codigos()
        self._buscar_numeros()
        self._buscar_empresas(llm)
        self._buscar_personas()
        self._buscar_domicilios()
        self._titulares()
        self._homonimos()
        self._parecidos()
        self._roles(llm)
        self._unir_erratas_de_datos()
        self._buscar_lugares()
        self._sensibles(llm)
        self._numerar()
        self._montar()
        return self

    def _ocupar(self, d, s, e, obj):
        self.ocupado[d].append((s, e, obj))

    def _libre(self, d, s, e):
        return not solapa(s, e, self.ocupado[d]) and not solapa(s, e, self.borrar[d])

    # ---- borrados dentro del texto
    def _borrar_codigos(self):
        for d, t in enumerate(self.vistos):
            f = fold(t)
            for rx in (RX_IBAN, RX_URL, RX_EMAIL, RX_EXPTE):
                for m in rx.finditer(f):
                    s, e = m.start(), m.end()
                    if rx is RX_EMAIL and not _GOB.search(m.group()):
                        continue
                    if rx is RX_EXPTE and RX_OS.search(m.group()):
                        continue
                    if rx is RX_EXPTE:
                        s, e = m.span('v')
                    if self._libre(d, s, e):
                        self._borrar(d, s, e)
                        if rx is RX_EMAIL:
                            self._avisar('', 'Se ha eliminado un correo de la Inspección: comprobar que la frase se entiende', self._donde([(d, s)]))
            # S/REF o N/REF que no sea una orden de servicio: es un número de expediente
            for m in re.finditer(r'\b[SN]/REF\w*\W{1,4}((?=[A-Z0-9/.-]*\d)[A-Z0-9][A-Z0-9/.-]{3,})', f):
                if not RX_OS.search(m.group(1)) and self._libre(d, m.start(1), m.end(1)):
                    self._borrar(d, m.start(1), m.end(1))

    def _borrar(self, d, s, e):
        """Borra un tramo y el espacio que lo precede, para no dejar huecos dobles."""
        t = self.textos[d]
        if t[s - 1:s] == '(' and t[e:e + 1] == ')':
            s, e = s - 1, e + 1
        while s > 0 and t[s - 1] == ' ' and (e >= len(t) or not t[e].isalnum()):
            s -= 1
        self.borrar[d].append((s, e, ''))

    # ---- números
    def _dato(self, tipo, clave, d, s, e):
        x = next((x for x in self.datos if x.tipo == tipo and x.clave == clave), None)
        if x is None:
            x = Dato(tipo, clave); self.datos.append(x)
        x.menciones.append((d, s, e, self.textos[d][s:e]))
        self._ocupar(d, s, e, x)
        return x

    def _buscar_numeros(self):
        actas = {}
        pend = []
        for d, t in enumerate(self.vistos):
            f = fold(t)
            for m in RX_DNI.finditer(f):
                s, e = m.span()
                if not self._libre(d, s, e):
                    continue
                antes = t[:s].rstrip()
                if m.start('v') > s and antes.endswith('(') and re.match(r'\s*\)', t[e:]):    # "(DNI: ...)" entero
                    s, e = len(antes) - 1, e + t[e:].index(')') + 1
                v = core.alnum(m.group('v'))
                self._dato('NIE' if v[0] in 'XYZ' else 'DNI', v, d, s, e)
            for m in RX_CIF.finditer(f):
                if self._libre(d, *m.span('v')):
                    self._dato('CIF', core.alnum(m.group('v')), d, *m.span('v'))
            for rx in (RX_ACTA_ROT, RX_ACTA):
                for m in rx.finditer(f):
                    s, e = m.span('v')
                    if not self._libre(d, s, e) or RX_OS.search(m.group('v')):
                        continue
                    tipo = m.groupdict().get('t')
                    if not tipo:
                        prev = re.findall(r'\bACTAS?\b(?: DE (LIQUIDACION|INFRACCION))?', f[max(0, s - 80):s])   # la mención más cercana
                        tipo = prev[-1] if prev and prev[-1] else {'I': 'INFRACCION', 'L': 'LIQUIDACION'}.get(m.group('v').strip()[0])
                    clave = re.sub(r'\D', '', m.group('v'))
                    if tipo:
                        actas[clave] = tipo
                    pend.append((clave, d, s, e)); self._ocupar(d, s, e, None)
            for m in RX_OS.finditer(f):
                s, e = m.span()
                if self._libre(d, s, e):
                    v = m.group('v')
                    if re.search(r'(?:C\.?C\.?C\.?|COTIZACION)\W{0,6}$', f[max(0, s - 30):s]):
                        self._dato('CCC', re.sub(r'\D', '', v), d, *m.span('v'))
                    else:
                        self._dato('OS', re.sub(r'\D', '', v), d, s, e)
            for m in RX_LARGO.finditer(f):
                s, e = m.span('v')
                if not self._libre(d, s, e):
                    continue
                n, ant = re.sub(r'\D', '', m.group('v')), f[max(0, s - 60):s]
                naf = len(n) == 12 and not re.search(r'(?:CCC|COTIZACION)\W{0,6}$', ant) or \
                    re.search(r'(?:NAF|N\.?S\.?S|AFILIACION)[^\d]{0,25}$', ant)
                self._dato('NAF' if naf else 'CCC', n, d, s, e)
            for m in RX_EMAIL.finditer(f):
                if self._libre(d, *m.span()):
                    self._dato('CORREO', m.group().strip('.'), d, m.start(), m.start() + len(m.group().rstrip('.')))
            for m in [*RX_TEL.finditer(f), *RX_TEL_PARTIDO.finditer(f)]:
                n = re.sub(r'\D', '', m.group())
                rotulo = re.search(r'(?:TEL|TFNO|TLF|MOVIL|FAX|NUMERO|LLAMA)\w*\W[^\d]{0,25}$', f[max(0, m.start() - 40):m.start()])
                if len(n) in (9, 11, 13) and self._libre(d, *m.span()) and (rotulo or n[-9] in '679' and '\n' not in m.group()):
                    if self._es_de_inspeccion(d, m.start()):
                        self._borrar(d, *m.span())
                    else:
                        self._dato('TELEFONO', n[-9:], d, *m.span())
        for clave, d, s, e in pend:
            self.ocupado[d] = [x for x in self.ocupado[d] if x[:2] != (s, e)]
            tipo = actas.get(clave)
            x = self._dato('ACTA ' + tipo if tipo else 'ACTA', clave, d, s, e)
            if not tipo:
                self._avisar(x, 'El texto no dice si el acta es de infracción o de liquidación', self._donde([(d, s)]))

    def _es_de_inspeccion(self, d, s):
        """¿El teléfono o la dirección es de la propia Inspección? ("en las oficinas de esta Inspección, sitas en...")"""
        ini = max([s - 160, 0] + [b for a, b, o in self.ocupado[d] if isinstance(o, Entidad) and b <= s])
        frase = re.split(r'[.;:]\s|\n\s*\n', fold(self.vistos[d][ini:s]))[-1]
        pos = [m.end() for m in re.finditer(r'INSPECCION(?: PROVINCIAL)?(?: DE TRABAJO)?|SUB ?INSPECTORA?|FUNCIONARI[OA] ACTUANTE', frase)]
        emp = [m.end() for m in re.finditer(r'EMPRESA|MERCANTIL|CENTRO DE TRABAJO|TRABAJADOR|DOMICILIO SOCIAL|' + LEGAL, frase)]
        return bool(pos) and pos[-1] > max(emp, default=-1) and not re.search(r'VISITA DE INSPECCION[^,]*$', frase)

    # ---- empresas
    def _buscar_empresas(self, llm):
        cand = Counter()
        # un punto solo vale dentro de la palabra (A.B.C.): si no, es el final de la frase anterior
        rx = re.compile(r'(?:(?:[' + MAY + r'\d][\w&\'’-]*(?:\.[\w&\'’-]+)*|[' + MAY + r']\.|&|y|de|del|la|los|e)[ \n]+){0,6}[' + MAY + r'\d][\w&\'’-]*,?[ \n]+(?=' + LEGAL.replace(r'\s', r'[ \n]') + ')')
        for t in self.vistos:
            for m in rx.finditer(t):
                fin = re.compile(LEGAL).match(fold(t), m.end())
                if fin:
                    cand[t[m.start():fin.end()]] += 1
        vistas = {fold(x[0]) for s in self.candidatos['EMPRESA'] if (x := self._limpiar_empresa(s))}
        gente = [toks_nombre(p) for p in self.candidatos['PERSONA'] if limpiar_nombre(p)]
        for s in list(cand):                                  # "Ana Gil Paz y BAR UNO S.L.": son dos cosas
            for m in re.finditer(r'\s+(?:y|e)\s+|,\s+', s):
                cabeza, cola = s[:m.start()], self._limpiar_empresa(s[m.end():])
                if cola and (fold(cola[0]) in vistas or any(comparar_nombres(toks_nombre(cabeza), g) for g in gente)):
                    del cand[s]; cand[s[m.end():]] += 1
                    break
        for s in self.candidatos['EMPRESA']:
            cand[s] += 1
        ents, dudosas = [], []
        for s in cand:
            s2 = self._limpiar_empresa(s)
            if not s2:
                continue
            nucleo, legal = s2
            f = fold(nucleo)
            if any(p in f for p in core.PUBLIC) or _NO_EMPRESA.search(f):
                continue
            if not legal:
                pal = [w for w in nucleo.split() if fold(w) not in PARTICULAS]
                if not pal or not all(w[0].isupper() or w[0].isdigit() for w in pal) or len(re.sub(r'\W', '', nucleo)) < 3:
                    continue
                if self._es_encabezado(nucleo) or limpiar_nombre(nucleo) and any(
                        comparar_nombres(toks_nombre(nucleo), toks_nombre(p)) for p in self.candidatos['PERSONA'] if limpiar_nombre(p)):
                    continue
                dudosas.append(nucleo)
            else:
                ents.append(nucleo)
        dudosas = [x for x in dict.fromkeys(dudosas) if not any(self._misma_empresa(x, y) for y in ents)]
        if dudosas and llm:
            op = self._preguntar_roles(dudosas, llm)
            dudosas = [x for x in dudosas if op.get(x, 'EMPRESA') not in ('ORGANISMO', 'FUNCIONARIO', 'NO_CONSTA')]
        for nucleo in sorted(set(ents) | set(dudosas), key=len, reverse=True):
            x = next((x for x in self.empresas if any(self._misma_empresa(nucleo, k) for k in x.nucleos)), None)
            if x is None:
                x = Entidad('EMPRESA'); x.nucleos = []; self.empresas.append(x)
            x.nucleos.append(nucleo)
        # "TALLERES EJEMPLO S.L. (en adelante, TALLERES)": siglas y nombre comercial
        for t in self.vistos:
            for m in re.finditer(r'(?:en\s+adelante|nombre\s+comercial(?:\s+de)?|conocid[ao]\s+como|\bsiglas)\W{1,4}([' + MAY + r'][\w&.-]*(?:\s[' + MAY + r'][\w&.-]*){0,4})', t):
                previa = [x for x in self.empresas if any(re.search(self._rx_empresa(k), fold(t[max(0, m.start() - 160):m.start()])) for k in x.nucleos)]
                nuevo = _limpio(m.group(1)).strip(' .')
                if len(previa) == 1 and len(nuevo) > 2 and not _NO_EMPRESA.search(fold(nuevo)):
                    for y in [y for y in self.empresas if y is not previa[0] and any(self._misma_empresa(nuevo, k) for k in y.nucleos)]:
                        previa[0].nucleos += y.nucleos; self.empresas.remove(y)
                    previa[0].nucleos.append(nuevo)
        hallados = []
        for x in self.empresas:
            for k in dict.fromkeys(map(fold, x.nucleos)):
                rxk = re.compile(self._rx_empresa(k))
                for d, t in enumerate(self.vistos):
                    for m in rxk.finditer(fold(t)):
                        hallados.append((d, m.start(), m.end(), x))
        for d, s, e, x in sorted(hallados, key=lambda h: h[1] - h[2]):
            if self._libre(d, s, e):
                x.menciones.append((d, s, e)); x.formas[_limpio(self.textos[d][s:e])] += 1
                self._ocupar(d, s, e, x)
        self.empresas = [x for x in self.empresas if x.menciones]
        for x in self.empresas:                               # antes de repartir los datos: un centro de trabajo no es de la gestoría
            x.rol = 'EMPRESA'
            ctx = [fold(self.vistos[d][max(0, s - 45):s]) for d, s, _ in x.menciones]
            if any(re.search(r'\b(?:ASESORIA|GESTORIA|ASESORES|GESTORES|CONSULTORIA)\b', fold(n)) for n in x.formas) or \
                    any(re.search(r'\b(?:ASESORIA|GESTORIA|DESPACHO)(?: LABORAL| FISCAL| DE LA EMPRESA| EXTERNA)*\W*$', c) for c in ctx):
                x.rol = 'ASESORIA'

    @staticmethod
    def _limpiar_empresa(s):
        s = _limpio(s).strip(' ,;:()"“”«»')
        m = re.search(r'[\s,]+' + LEGAL + r'[\s.]*$', fold(s))
        nucleo = s[:m.start()] if m else s
        nucleo = re.sub(r'^(?:(?:la|el|una?|de|del|y|a|con|por|para)\s+)*(?:(?:empresas?|mercantil(?:es)?|sociedad|entidad|raz[oó]n social|centro de trabajo)\b[\s:]*)+(?:de\s+)?', '', nucleo, flags=re.I)
        nucleo = re.sub(r'^(?:(?:de|del|la|los|y|e|en|a|Y|E|A|En|Con|CON)\s+)+(?=\S)', '', nucleo).strip(' ,.')
        # "PRIMERO. La empresa TALLERES..." o "Visita a Talleres": quedarse con lo que sigue al último punto
        nucleo = re.split(r'(?<=[a-zñ]{3})\.\s+|:\s+', nucleo)[-1]
        return (nucleo, bool(m)) if len(re.sub(r'\W', '', nucleo)) >= 2 else None

    @staticmethod
    def _misma_empresa(a, b):
        a, b = (re.sub(r'[^A-Z0-9]', '', fold(x)) for x in (a, b))
        n = min(len(a), len(b))
        return a == b or lev(a, b, 2) <= (2 if n >= 14 else 1 if n >= 6 else 0)

    @staticmethod
    def _rx_empresa(nucleo):
        pal = re.findall(r'[A-Z0-9]+', fold(nucleo))
        return r'(?<![A-Z0-9])' + r'[\s,.&\-]+'.join(pal) + r'(?![A-Z0-9])(?:\s*,?\s*' + LEGAL + ')?'

    def _es_encabezado(self, s):
        return any(fold(ln).strip(' .:-0123456789') == fold(s) for t in self.vistos for _, _, ln in _lineas(t) if ln.isupper())

    # ---- personas
    def _buscar_personas(self):
        formas = Counter()
        for s in self.candidatos['PERSONA']:
            for trozo in re.split(r'[;\n]\s*(?=\S+ \S+ \S)|\s+y\s+(?=[' + MAY + r']\S+ [' + MAY + '])', s) if ';' in s else [s]:
                n = limpiar_nombre(trozo)
                if n:
                    formas[n] += 1
        modelo = list(formas)
        # nombres pegados a un DNI o detrás de "D./Dña.", aunque ningún modelo los haya visto
        nom = r'((?:[' + MAY + r'][\w\'’-]+(?:\s+(?:de|del|la|las|los|DE|DEL|LA|LOS|LAS))*[\s,]+){1,5}[' + MAY + r'][\w\'’-]+)'
        for t in self.vistos:
            for rx in (nom + r'\s*,?\s*\(?\s*(?:con\s+)?(?:DNI|NIE|D\.N\.I\.|N\.I\.E\.|NIF)\b', r'\b(?:D\.|Dª\.?|Dña\.?|Don|Doña|Sr\.|Sra\.)\s*' + nom):
                for m in re.finditer(rx, t):
                    n = limpiar_nombre(re.sub(r'^\s*(?:Comparecen?|Atienden?|Seg[uú]n|Visitad[oa]|Entrevistad[oa]|Consta|Firma|Asiste|Manifiesta|Declara|Don|Doña)\s+', '', m.group(1)))
                    # "Interviene Ana Gil Paz": si un modelo ya ha visto "Ana Gil Paz", la palabra de delante sobra
                    if n and not any(set(toks_nombre(k)) < set(toks_nombre(n)) for k in modelo):
                        formas[n] += 1
        firm = [n for x in self.firmantes if (n := limpiar_nombre(x))]
        for n in firm:
            formas[n] += 1
        quitados = [x.nucleos for x in self.empresas]
        grupos = []
        for n in sorted(formas, key=lambda n: (-len(toks_nombre(n)), n)):
            tk = toks_nombre(n)
            if any(self._misma_empresa(n, k) for ks in quitados for k in ks):
                continue
            rel = [(g, r) for g in grupos if (r := next((r for f in g.formas if (r := comparar_nombres(tk, toks_nombre(f)))), None))]
            buenos = [g for g, r in rel if r in ('igual', 'errata')] or [g for g, r in rel]
            if len(buenos) == 1:
                buenos[0].formas[n] += 1
            elif not buenos:
                g = Entidad('PERSONA'); g.formas[n] += 1; grupos.append(g)
            # si encaja con varias (nombre incompleto), se resuelve por menciones: ver _parciales
        self.personas = grupos
        for g in grupos:
            g.funcionario = any(comparar_nombres(toks_nombre(f), toks_nombre(n)) for f in g.formas for n in firm)
        self._menciones_personas()

    def _menciones_personas(self):
        hall = []
        for d, t in enumerate(self.vistos):
            f = fold(t)
            pal = [(m.group(), m.start(), m.end()) for m in re.finditer(r'[A-Z]+', f)]
            for g in self.personas:
                vistas = set()
                for n in list(g.formas):
                    todos = re.findall(r'[A-Z]+', fold(n))
                    for r in range(len(todos)):                       # "APELLIDOS, NOMBRE" y "NOMBRE APELLIDOS"
                        rot = todos[r:] + todos[:r]
                        if tuple(rot) in vistas or rot[0] in PARTICULAS and r:
                            continue
                        vistas.add(tuple(rot))
                        for m in re.finditer(_patron(rot), f):
                            hall.append((d, m.start(), m.end(), g))
                    # una errata que ningún modelo haya señalado: misma longitud, palabra a palabra
                    if len(todos) >= 3:
                        for i in range(len(pal) - len(todos) + 1):
                            v = pal[i:i + len(todos)]
                            if (v[0][0] == todos[0] or v[-1][0] == todos[-1]) and v[-1][2] - v[0][1] < sum(map(len, todos)) + 4 * len(todos):
                                ds = [0 if a == b[0] else _tok_igual(a, b[0]) for a, b in zip(todos, v)]
                                if None not in ds and sum(ds) == 1:
                                    hall.append((d, v[0][1], v[-1][2], g))
        for d, s, e, g in sorted(hall, key=lambda h: h[1] - h[2]):
            if self._libre(d, s, e):
                g.menciones.append((d, s, e)); g.formas[_limpio(self.textos[d][s:e])] += 1
                self._ocupar(d, s, e, g)
        self._parciales()
        self._apellido_en_otra_linea()
        for g in self.personas:
            g.menciones.sort()
        self.personas = [g for g in self.personas if g.menciones or g.funcionario]

    def _apellido_en_otra_linea(self):
        """Tablas de un PDF: "José Pérez   40 horas" y debajo, en la misma celda, "Gil". El resto del nombre se borra."""
        for d, t in enumerate(self.vistos):
            ls = [x for x in _lineas(t) if x[2].strip()]
            for (a0, b0, _), (a, b, ln) in zip(ls, ls[1:]):
                tk = toks_nombre(ln)
                if not tk or not re.fullmatch(r"[^\W\d_]+(?:[ '’-]+[^\W\d_]+)*\W*", ln.strip()) or not ln.strip()[0].isupper():
                    continue
                for g in self.personas:
                    for dd, s, e in g.menciones:
                        falta = set(g.toks()) - set(toks_nombre(self.textos[d][s:e]))
                        if dd == d and a0 <= s and e <= b0 and set(tk) <= falta:
                            ini = a + len(ln) - len(ln.lstrip())
                            if self._libre(d, ini, a + len(ln.rstrip())):
                                self.borrar[d].append((ini, a + len(ln.rstrip()), ''))

    def _parciales(self):
        """Apellidos sueltos ("el Sr. Pérez", "Pérez Gil"): de una sola persona, su etiqueta; de varias, COMPROBAR."""
        dueños = defaultdict(list)
        for g in self.personas:
            for tk in {x for n in g.formas for x in toks_nombre(n)}:      # también la forma con errata
                if len(tk) >= 3:
                    dueños[tk].append(g)
        self.ambiguos = []
        for d, t in enumerate(self.vistos):
            f = fold(t)
            pal = [m for m in re.finditer(r'[A-Z]+', f)]
            i = 0
            while i < len(pal):
                j, comunes = i, None
                while j < len(pal) and pal[j].group() in dueños and t[pal[j].start()].isupper() \
                        and (j == i or not re.search(r'[^\s,.]', f[pal[j - 1].end():pal[j].start()])):
                    c = dueños[pal[j].group()]
                    n = c if comunes is None else [g for g in comunes if g in c]
                    if not n:
                        break
                    comunes = n; j += 1
                if not comunes:
                    i += 1
                    continue
                s, e = pal[i].start(), pal[j - 1].end()
                trato = re.search(r'(?:\bSR|\bSRA|\bD|\bDON|\bDONA|\bDNA|TRABAJADORA?|\bSRES)\W*$', f[max(0, s - 14):s])
                inicio = re.search(r'(?:^|[.\n:])\s*$', t[max(0, s - 3):s])
                largo = e - s >= 4
                # una sola palabra: solo con tratamiento, o en mitad de frase y con mayúscula inicial
                if self._libre(d, s, e) and (j - i >= 2 or trato or largo and not inicio and not t[s:e].isupper()):
                    if len(comunes) == 1:
                        comunes[0].menciones.append((d, s, e)); self._ocupar(d, s, e, comunes[0])
                        if j - i == 1 and not trato:
                            self._avisar(comunes[0], 'Se ha sustituido una mención incompleta del nombre: comprobar que es esta persona', self._donde([(d, s)]))
                    else:
                        self.ambiguos.append((d, s, e, comunes)); self._ocupar(d, s, e, None)
                i = j

    # ---- domicilios
    def _buscar_domicilios(self):
        hall = []
        for d, t in enumerate(self.vistos):
            f = fold(t)
            inicios = [m.start() for m in RX_VIA.finditer(f)]
            for s in self.candidatos['DIRECCION']:
                pal = re.findall(r'[A-Z0-9]+', fold(s))
                if len(''.join(pal)) >= 6 and re.search(r'\d', s) and not core.es_fecha(s):
                    inicios += [m.start() for m in re.finditer(_patron(pal, r'[^A-Z0-9]{1,5}'), f)]
            for s in sorted(set(inicios)):
                sig = min((a for a, b, x in self.ocupado[d] if a > s and x is not None), default=len(t))
                e, numero = fin_domicilio(t, s, min(sig, s + 220))
                m = RX_VIA.match(f, s)
                if m and e <= m.end():
                    continue
                resto = t[m.end():e].strip(' .:') if m else t[s:e]
                if not resto or not (numero or re.search(r'(?:DOMICILIO|SIT[AO]|SITUAD[AO]|UBICAD[AO]|DIRECCION)\W+(?:\w+\W+){0,3}$', f[max(0, s - 40):s])):
                    continue
                nom = re.sub(r'^(?:(?:de|del|la|las|los|el)\s+)+', '', resto)
                if m and not (nom[:1].isupper() or nom[:1].isdigit()):       # "camino de", "plaza de aparcamiento 2"
                    continue
                hall.append((d, s, e))
        for d, s, e in sorted(hall, key=lambda h: h[1] - h[2]):
            if not self._libre(d, s, e):
                continue
            if self._es_de_inspeccion(d, s):
                self._borrar(d, s, e)
                continue
            calle, num = clave_domicilio(self.textos[d][s:e])
            self._dato('DIRECCION', ' '.join(calle) + '|' + ' '.join(num), d, s, e)
        dirs = [x for x in self.datos if x.tipo == 'DIRECCION']
        for i, a in enumerate(dirs):
            for b in dirs[:i]:
                (ca, na), (cb, nb) = ([p.split() for p in x.clave.split('|')] for x in (a, b))
                corto = min(len(na), len(nb))
                if ca == cb and corto and na[:corto] == nb[:corto] or \
                        na == nb and na and lev(''.join(ca), ''.join(cb), 2) <= 1:
                    a.dudoso = b

    # ---- de quién es cada dato
    def _titulares(self):
        for x in self.datos:
            if x.tipo in ('OS', 'MUNICIPIO') or x.tipo.startswith('ACTA'):
                continue
            for d, s, e, _ in x.menciones:
                for g in self._titular_de(x, d, s, e):
                    if g not in x.titulares:
                        x.titulares.append(g)
                if x.tipo in ('DNI', 'NIE', 'NAF', 'CIF', 'CCC', 'CORREO', 'TELEFONO') and x.titulares:
                    break
            if not x.titulares and x.tipo in ('CIF', 'CCC') and len(self.empresas) == 1:
                x.titulares = [self.empresas[0]]
            if not x.titulares:
                self._avisar(x, 'No está claro de quién es este dato', self._donde(x.menciones))

    def _titular_de(self, x, d, s, e):
        f = fold(self.vistos[d])
        ents = sorted((a, b, o) for a, b, o in self.ocupado[d] if isinstance(o, Entidad))
        ents.sort(key=lambda z: z[0])
        antes = [z for z in ents if z[1] <= s and s - z[1] < 400]
        despues = [z for z in ents if z[0] >= e and z[0] - e < 60]
        per = lambda zs: [z for z in zs if z[2].clase == 'PERSONA']
        emp = lambda zs: [z for z in zs if z[2].clase == 'EMPRESA']
        if x.tipo in ('CIF', 'CCC'):
            z = emp(antes)[-1:] or emp(despues)[:1]
            return [z[0][2]] if z else []
        if x.tipo in ('DNI', 'NIE', 'NAF'):
            p = per(antes)
            if p and s - p[-1][1] < (160 if x.tipo == 'NAF' else 90):
                return [p[-1][2]]
            q = per(despues)[:1]
            if q:
                return [q[0][2]]
            c = emp(antes)                                # autónomo tratado como empresa
            return [c[-1][2]] if c and s - c[-1][1] < 40 else []
        frase_ini = max([m.end() for m in re.finditer(r'(?<![ .][A-Z])(?<!\bNO)[.;]\s+(?=[A-Z(])|\n\s*\n', f[:s])] or [0])
        previo = f[max(0, s - 90):s]
        en_frase = [z for z in antes if z[0] >= frase_ini]
        ambos = re.search(r'\b(AMBOS|AMBAS|LOS DOS|LAS DOS|LOS TRES|LAS TRES|LOS CUATRO|TODOS ELLOS|TODAS ELLAS)\b[^.;]{0,50}$', previo)
        if ambos and per(en_frase):
            u = list(dict.fromkeys(z[2] for z in per(en_frase)))
            u = [z[2] for z in per(en_frase)] if len(u) == 1 and len(per(en_frase)) > 1 else u
            n = {'TRES': 3, 'CUATRO': 4, 'ELLOS': 99, 'ELLAS': 99}.get(ambos.group(1).split()[-1], 2)
            x.compartido = [z[:2] for z in per(en_frase)[-n:]]
            return u[-n:]
        if re.search(r'CENTROS?(?: DE TRABAJO)?\b|SEDE|SOCIAL|ESTABLECIMIENTO|LOCAL\b|OFICINAS|EMPRESA', re.split(r'TRABAJADORA?', previo)[-1]):
            z = emp(en_frase)[-1:]                            # un centro de trabajo no es de la gestoría que se cita al lado
            if z and (z[0][2].rol != 'ASESORIA' or x.tipo != 'DIRECCION' or not re.search(r'\bCENTRO|EMPRESA', f[z[0][1]:s])):
                return [z[0][2]]
            propias = [o for o in self.empresas if o.rol != 'ASESORIA']
            z = [z for z in emp(antes) if z[2].rol != 'ASESORIA'][-1:] or ([(0, 0, propias[0])] if len(propias) == 1 else [])
            return [z[0][2]] if z else []
        z = en_frase[-1:]                                     # de una frase anterior no se deduce: [DATO SIN TITULAR]
        return [z[0][2]] if z else []

    # ---- mismo nombre, personas distintas
    def _parecidos(self):
        """Más de una letra distinta y sin un DNI que lo aclare: etiquetas distintas y [COMPROBAR: POSIBLE MISMA PERSONA]."""
        dni = lambda g: [x for x in self.datos if x.tipo in ('DNI', 'NIE') and g in x.titulares]
        for i, a in enumerate(self.personas):
            for b in self.personas[:i]:
                x, y = a.toks(), b.toks()
                if len(x) != len(y) or a.dudosa or b.dudosa or dni(a) and dni(b):
                    continue
                ds = [_tok_igual(p, q) for p, q in zip(x, y)]
                if None not in ds and 2 <= sum(ds) <= 3:
                    dos, uno = sorted((a, b), key=lambda g: min(g.menciones, default=(0, 0)), reverse=True)
                    dos.dudosa = uno
                    self._avisar(dos, 'El nombre se parece mucho al de otra persona: posible misma persona', self._donde(dos.menciones))

    def _homonimos(self):
        for g in list(self.personas):
            dnis = [x for x in self.datos if x.tipo in ('DNI', 'NIE') and g in x.titulares]
            distintos = []
            for x in dnis:
                if all(lev(x.clave, y.clave, 9) > 2 for y in distintos):
                    distintos.append(x)
            familia = []
            for k, (d, s, e) in enumerate(g.menciones):
                if k and _PARENTESCO.search(fold(self.vistos[d][max(0, s - 40):s])) \
                        and s - g.menciones[k - 1][2] < 120 and d == g.menciones[k - 1][0]:
                    familia.append((d, s, e))
            if len(distintos) < 2 and not familia:
                continue
            otro = Entidad('PERSONA', formas=Counter(g.formas)); otro.homonimo, g.homonimo = g, otro
            asign = {}
            for m in g.menciones:
                d, s, e = m
                pegado = next((x for x in dnis for dd, a, b, _ in x.menciones if dd == d and 0 <= a - e < 25), None)
                if len(distintos) >= 2 and pegado:
                    asign[m] = g if lev(pegado.clave, distintos[0].clave, 9) <= 2 else otro
                elif familia and m == familia[0]:
                    asign[m] = otro
                elif familia and m < familia[0]:
                    asign[m] = g
                elif pegado and len(distintos) == 1:      # el DNI ya está ligado a quien lo llevaba la primera vez
                    a = next((asign[q] for q in asign for dd, aa, bb, _ in pegado.menciones if dd == q[0] and 0 <= aa - q[2] < 25), None)
                    asign[m] = a
                else:
                    asign[m] = None
            for x in dnis:
                due = next((asign.get(m) for m in g.menciones for dd, a, b, _ in x.menciones if dd == m[0] and 0 <= a - m[2] < 25), None)
                if due is otro:
                    x.titulares = [otro if t is g else t for t in x.titulares]
            for x in self.datos:                           # "ambos con domicilio en..."
                if g in x.titulares and getattr(x, 'compartido', None):
                    if {asign.get(m) for m in g.menciones if m[1:] in x.compartido} >= {g, otro}:
                        x.titulares.append(otro)
            self.personas.append(otro)
            todas, g.menciones = g.menciones, []
            for m in todas:
                d, s, e = m
                self.ocupado[d] = [z for z in self.ocupado[d] if z[:2] != (s, e)]
                if asign[m] is None:
                    self.ambiguos.append((d, s, e, [g, otro])); self._ocupar(d, s, e, None)
                else:
                    asign[m].menciones.append(m); self._ocupar(d, s, e, asign[m])
            self._avisar(g, 'Hay dos personas distintas con el mismo nombre', self._donde(todas))

    # ---- papel de cada persona
    def _roles(self, llm):
        dudas = []
        for g in self.personas:
            votos = Counter()
            for d, s, e in g.menciones:
                f = fold(self.vistos[d])
                antes, desp = f[max(0, s - 80):s], re.sub(r'\s+', ' ', f[e:e + 130])
                # el DNI entre medias no separa el nombre de lo que se dice de él
                desp = re.sub(r'^\W*(?:CON\s+)?(?:DNI|NIE)\W*\w+\W*', ' ', desp)
                siguiente = min([a - e for a, _, o in self.ocupado[d] if isinstance(o, Entidad) and a > e], default=130)
                for rol, ra, rd, peso in _CONTEXTO_ROL:
                    if ra and re.search(ra, antes) or rd and re.search(rd, desp[:max(0, siguiente)]):
                        votos[rol] += peso
                # lista: "los trabajadores; Ana Gil Paz; Luis Ros Mas..."
                frase = re.split(r'[.\n]\s', f[max(0, s - 500):s])[-1]
                m = re.search(r'TRABAJADOR(?:ES|AS)\b(.*)$', frase, re.S)
                if m and re.fullmatch(r'[\s,;:YE()]*|.*(?:FUERON|SON|SIGUIENTES|:|;)\W*', re.sub(r'\w+', '', self._sin_nombres(d, s - len(m.group(1)), s)) or '', re.S):
                    votos['TRABAJADOR'] += 3
            if g.homonimo and not votos:
                continue
            if votos:
                g.rol = votos.most_common(1)[0][0]
                if votos['TRABAJADOR'] >= 3 and g.rol == 'FAMILIAR':
                    g.rol = 'TRABAJADOR'
            elif g.menciones and not g.funcionario:
                dudas.append(g)
        if dudas and llm:
            op = self._preguntar_roles([max(g.formas, key=len) for g in dudas], llm)
            for g in dudas:
                rol = op.get(max(g.formas, key=len), '')
                g.rol = rol if rol not in _PALABRA_ROL or self._consta(g, _PALABRA_ROL[rol]) else ''
        # "ambos trabajan para...": el papel del plural vale para todos los de la frase
        for d, t in enumerate(self.vistos):
            for m in re.finditer(r'\b(?:TRABAJAN|PRESTAN (?:SUS )?SERVICIOS|FIGURAN (?:DADOS DE|EN|DE) ALTA|SON TRABAJADORES)\b', fold(t)):
                ini = max([z.end() for z in re.finditer(r'\.\s+(?=[A-Z])', fold(t)[:m.start()])] or [0])
                for a, b, o in self.ocupado[d]:
                    if isinstance(o, Entidad) and o.clase == 'PERSONA' and ini <= a < m.start() and o.rol in ('', 'FAMILIAR', 'NO_CONSTA', 'PERSONA'):
                        o.rol = 'TRABAJADOR'
        for g in self.personas:
            if g.homonimo and not g.rol:
                g.rol = g.homonimo.rol
            if g.rol == 'FUNCIONARIO':
                g.funcionario = True
            elif g.funcionario and g.rol in ('TRABAJADOR', 'ADMINISTRADOR', 'REPRESENTANTE', 'TESTIGO', 'AUTONOMO'):
                g.funcionario = False                         # firmó como interesado, no como funcionario
            if g.rol == 'AUTONOMO':
                g.rol = 'EMPRESA'
            elif g.rol not in ROLES:
                g.rol = 'PERSONA'
                if not g.funcionario:
                    self._avisar(g, 'No consta el papel de esta persona', self._donde(g.menciones))
        for g in self.personas:
            if g.funcionario:
                for d, s, e in g.menciones:
                    self.ocupado[d] = [z for z in self.ocupado[d] if z[:2] != (s, e)]
                    self._borrar(d, s, e)
        quitados = [g for g in self.personas if g.funcionario]
        self.personas = [g for g in self.personas if not g.funcionario]
        for x in [x for x in self.datos if x.titulares and all(t in quitados for t in x.titulares)]:
            for d, s, e, _ in x.menciones:                    # DNI, correo o teléfono de un funcionario
                self.ocupado[d] = [z for z in self.ocupado[d] if z[:2] != (s, e)]
                self._borrar(d, s, e)
            self.datos.remove(x)

    def _consta(self, g, rx):
        """¿Alguna frase donde sale la persona dice ese papel?"""
        for d, s, e in g.menciones:
            f = fold(self.vistos[d])
            if re.search(rx, re.split(r'[.;]\s', f[max(0, s - 200):s])[-1] + ' ' + re.split(r'[.;]\s', f[e:e + 200])[0]):
                return True
        return False

    def _sin_nombres(self, d, s, e):
        t = list(fold(self.vistos[d][s:e]))
        for a, b, o in self.ocupado[d]:
            for i in range(max(a, s), min(b, e)):
                t[i - s] = ' '
        return ''.join(t)

    def _preguntar_roles(self, nombres, llm):
        out = {}
        for k in range(0, len(nombres), 6):
            grupo, lista = nombres[k:k + 6], []
            for i, n in enumerate(grupo, 1):
                frases = []
                for t in self.vistos:
                    for m in list(re.finditer(_patron(re.findall(r'[A-Z0-9]+', fold(n)), r'[^A-Z0-9]+'), fold(t)))[:3]:
                        frases.append('"…' + _limpio(t[max(0, m.start() - 160):m.start()] + '<<' + t[m.start():m.end()] + '>>' + t[m.end():m.end() + 160]) + '…"')
                lista.append(f'{i}. {_limpio(n)}\n' + '\n'.join('   - ' + x for x in frases[:3]))
            try:
                r = _preguntar(llm, PROMPT_ROLES.format(lista='\n'.join(lista)), tokens=600)
                for x in r.get('respuestas', []):
                    if 1 <= int(x.get('n', 0)) <= len(grupo):
                        out[grupo[int(x['n']) - 1]] = str(x.get('opcion', '')).upper()
            except Exception as e:
                log.warning('LLM error (roles): %s', type(e).__name__)
        return out

    # ---- erratas en DNI, CIF...
    def _unir_erratas_de_datos(self):
        for tipo in ('DNI', 'NIE', 'NAF', 'CIF', 'CCC'):
            xs = [x for x in self.datos if x.tipo == tipo]
            for i, a in enumerate(xs):
                for b in xs[:i]:
                    if b in self.datos and a in self.datos and set(a.titulares) & set(b.titulares) and lev(a.clave, b.clave, 2) <= 1:
                        principal, otra = (b, a) if len(b.menciones) >= len(a.menciones) else (a, b)
                        principal.menciones += otra.menciones; self.datos.remove(otra)
                        for d in range(len(self.textos)):
                            self.ocupado[d] = [(s, e, principal if o is otra else o) for s, e, o in self.ocupado[d]]
                        self._avisar(principal, 'Aparece escrito con una cifra o letra distinta; unificado', self._donde(otra.menciones))
        # mismo DNI con nombres distintos, o nombres casi iguales que no se han unido: que lo mire una persona
        for x in self.datos:
            if x.tipo in ('DNI', 'NIE'):
                for d, s, e, _ in x.menciones:
                    t = self._titular_de(x, d, s, e)
                    if t and t[0] in self.personas and x.titulares and t[0] not in x.titulares and x.titulares[0] is not t[0].homonimo:
                        t[0].dudosa = x.titulares[0]
                        self._avisar(t[0], 'Mismo DNI/NIE que otra persona: posible misma persona', self._donde([(d, s)]))

    # ---- municipios
    def _buscar_lugares(self):
        lug = {p for p in PROVINCIAS} | {_limpio(s).strip(' .,()') for s in self.candidatos['LUGAR']}
        lug = {p for p in lug if 3 <= len(p) <= 40 and p[0].isupper() and not re.search(r'\d', p) and not es_membrete(p)
               and not _NO_EMPRESA.search(fold(p)) and fold(p) not in ('ESPANA', 'UNION EUROPEA', 'EUROPA')}
        for d, t in enumerate(self.vistos):
            f = fold(t)
            for p in sorted(lug, key=len, reverse=True):
                for m in re.finditer(_patron(re.findall(r'[A-Z]+', fold(p)), r'[\s\-]+'), f):
                    s, e = m.span()
                    if not t[s].isupper() or not self._libre(d, s, e):
                        continue
                    if re.search(r'(?:TRIBUNAL|AUDIENCIA|\bS?TSJ|JUZGADO|CONVENIO COLECTIVO)\b[^.;]{0,70}$', f[max(0, s - 90):s]) and 'CONVENIO' not in f[max(0, s - 90):s]:
                        continue                               # jurisprudencia: es un precepto, se conserva
                    cp = re.search(r'(?:C\.?P\.?:?\s*)?\b\d{5}[\s,-]+$', t[max(0, s - 14):s])
                    ini = s - len(cp.group()) if cp else s
                    par = re.match(r'\s*\)', t[e:])
                    if t[:ini].rstrip().endswith('(') and par:
                        self._borrar(d, t[:ini].rstrip().rindex('('), e + par.end())
                        continue
                    pre = re.search(r'(?:\s*,)?\s+(EN|DE|DEL)\s+(?:(?:LA|EL)\s+)?(?:(?:PROVINCIA|MUNICIPIO|LOCALIDAD|CIUDAD|TERMINO MUNICIPAL)\s+DE\s+)?$', f[max(0, ini - 50):ini])
                    verbo = re.search(r'(?:RESID|VIV|TRASLAD|DESPLAZ|UBICAD|SITUAD|SIT[AO]\b|VIAJ|ENTRE\b|DESDE)\w*\W+(?:\w+\W+){0,2}$', f[max(0, ini - 40):ini])
                    if pre and not verbo and not re.match(r'\s+(?:A|HASTA)\s', f[e:]):
                        self._borrar(d, max(0, ini - 50) + pre.start() if ini > 50 else pre.start(), e)
                    elif re.search(r',\s*$', t[:ini]) and re.match(r'\s*[,.;)\n]', t[e:]):
                        self._borrar(d, t[:ini].rstrip().rindex(','), e)
                    else:
                        x = self._dato('MUNICIPIO', fold(p), d, ini, e)
                        self._avisar(x, 'Localidad dentro de una frase: valorar si se puede eliminar', self._donde([(d, ini)]))
            for m in re.finditer(r'(?<![\d.,/])(?:C\.?P\.?\s*:?\s*)(?:0[1-9]|[1-4]\d|5[0-2])\d{3}(?![\d,/])', f):
                if self._libre(d, *m.span()):
                    self._borrar(d, *m.span())

    # ---- denuncia, salud, afiliación sindical, extranjería
    def _sensibles(self, llm):
        for d, t in enumerate(self.vistos):
            f = fold(t)
            for que, rx, nombre in SENSIBLES:
                hechas = []
                for m in rx.finditer(f):
                    a = max([z.end() for z in re.finditer(r'\.\s+(?=[A-Z])|\n\s*\n', f[:m.start()])] or [0])
                    z = re.search(r'\.(?=\s|$)|\n\s*\n', f[m.end():])
                    b = m.end() + z.end() if z else len(f)
                    if solapa(m.start(), m.end(), hechas) or solapa(m.start(), m.end(), self.borrar[d]):
                        continue
                    frag = []
                    if llm:
                        try:
                            frag = _preguntar(llm, PROMPT_SENSIBLE.format(que=que, frase=_limpio(t[a:b])), tokens=300).get('borrar', [])
                        except Exception as e:
                            log.warning('LLM error (sensibles): %s', type(e).__name__)
                    hecho = False
                    for x in frag:
                        pal = re.findall(r'\S+', str(x))
                        k = pal and re.search(r'\s+'.join(map(re.escape, pal)), t[a:b])
                        if k:
                            s, e = a + k.start(), a + k.end()
                            # nunca se lleva por delante un nombre o un dato: solo se borra el texto de alrededor
                            if not solapa(s, e, self.ocupado[d]) and s <= m.start() < e:
                                # "está afiliada a X y se encuentra...": sobra también la "y"
                                y = re.match(r'\s+Y\s+(?=(?:SE|ESTA|ES|HA|FUE|TIENE|FIGURA|CONSTA)\b)', f[e:])
                                if y and re.match(r'(?:ESTA|ES|FIGURA|CONSTA|TIENE|HA)\b', f[s:e]):
                                    e += y.end() - 1
                                self._borrar(d, s, e); hechas.append((s, e)); hecho = True
                    if hecho:
                        self._avisar('', f'Se ha eliminado {nombre}: comprobar que la frase se entiende', self._donde([(d, m.start())]))
                    else:
                        self._avisar('', f'Puede quedar {nombre}: revisar y eliminar a mano si procede', self._donde([(d, m.start())]))
                        hechas.append((a, b))

    # ------------------------------------------------------------ 3. numeración y etiquetas
    def _numerar(self):
        cnt = Counter()
        orden = [(min(x.menciones)[:2], x) for x in self.empresas + self.personas if x.menciones]
        for _, x in sorted(orden, key=lambda z: z[0]):
            cnt[x.rol] += 1
            x.etiqueta = f'{x.rol}_{cnt[x.rol]}'
        for g in self.personas:                                 # homónimo sin ninguna mención segura
            if not g.etiqueta:
                cnt[g.rol] += 1; g.etiqueta = f'{g.rol}_{cnt[g.rol]}'
        grupos = defaultdict(list)
        for x in sorted(self.datos, key=lambda x: min(x.menciones)[:2]):
            if x.tipo in ('OS', 'ACTA', 'MUNICIPIO') or x.tipo.startswith('ACTA'):
                cnt[x.tipo] += 1
                x.etiqueta = f'({x.tipo}_{cnt[x.tipo]})'
            elif not x.titulares:
                x.etiqueta = SIN_TITULAR
            else:
                if x.tipo in ('DNI', 'NIE') and x.titulares[0].rol == 'EMPRESA':
                    x.tipo = 'CIF'                                # el NIF de un autónomo hace de CIF
                ts = sorted(dict.fromkeys(t.etiqueta for t in x.titulares), key=lambda e: (e.split('_')[0] != 'EMPRESA', e.rsplit('_', 1)[0], int(e.rsplit('_', 1)[1])))
                nombre = ts[0]
                for i, e in enumerate(ts[1:], 1):                 # TRABAJADOR_1_2_Y_3, EMPRESA_1_Y_TRABAJADOR_2
                    base, n = e.rsplit('_', 1)
                    corto = n if ts[i - 1].rsplit('_', 1)[0] == base else e
                    nombre += ('_Y_' if i == len(ts) - 1 else '_') + corto
                grupos[(x.tipo, nombre)].append(x)
        for (tipo, nombre), xs in grupos.items():
            for i, x in enumerate(xs):
                letra = '' if len(xs) == 1 else chr(65 + i) if i < 26 else f'Z{i}'
                x.etiqueta = f'({tipo} {nombre}{letra})'

    # ------------------------------------------------------------ 4. tramos, tabla y avisos
    def _montar(self):
        for d in range(len(self.textos)):
            tr = [(s, e, '', 0) for s, e, _ in self.borrar[d]]
            for s, e, o in self.ocupado[d]:
                if isinstance(o, Entidad):
                    r = f'({o.etiqueta})' + (f' {MISMA_PERSONA}' if o.dudosa else '')
                    tr.append((s, e, r, 1))
                elif isinstance(o, Dato):
                    tr.append((s, e, o.etiqueta + (f' {MISMO_DOMICILIO}' if o.dudoso else ''), 1))
            for dd, s, e, gs in self.ambiguos:
                gs = [g for g in gs if g.etiqueta]
                if dd == d and gs:
                    r = f'({gs[0].etiqueta})' if len(gs) == 1 else '[COMPROBAR: ' + ' O '.join(g.etiqueta for g in gs) + ']'
                    tr.append((s, e, r, 1))
                    if len(gs) > 1:
                        self._avisar(gs[0], 'No se sabe a cuál de las personas se refiere: ' + ' o '.join(f'({g.etiqueta})' for g in gs), self._donde([(d, s)]))
            tr.sort(key=lambda x: (x[0], x[3], -x[1]))
            out, pos = [], 0
            for s, e, r, _ in tr:
                if s < pos:                                     # borrados que se pisan: se juntan
                    if not r and out and not out[-1][2] and e > pos:
                        out[-1] = (out[-1][0], e, ''); pos = e
                    elif not r and e > pos:
                        out.append((pos, e, '')); pos = e
                    continue
                if e > s:
                    out.append((s, e, r)); pos = e
            self.tramos.append(out)
        self._avisos_formas()
        self._tabla()
        txt = lambda o: o if isinstance(o, str) else f'({o.etiqueta})' if isinstance(o, Entidad) else o.etiqueta
        self.avisos = [(txt(o), a, w) for o, a, w in self.avisos if isinstance(o, str) or o.etiqueta]

    def _avisos_formas(self):
        for x in self.empresas + self.personas:
            f = [n for n in x.formas if x.clase == 'EMPRESA' or len(toks_nombre(n)) == len(x.toks())]
            reales = Counter(_limpio(self.textos[d][s:e]) for d, s, e in x.menciones)
            f = [n for n in f if n in reales]
            tildes = defaultdict(set)
            for n in f:
                for w in re.findall(r"[^\W\d_]+", n):
                    tildes[fold(w)].add(w.upper())
            donde = self._donde(x.menciones)
            if any(len(v) > 1 for v in tildes.values()):
                self._avisar(x, 'El nombre aparece con y sin tilde; unificado', donde)
            if len({re.sub(r'\W', '', fold(n)) for n in f}) > 1 and x.clase == 'EMPRESA':
                self._avisar(x, 'El nombre aparece escrito de varias formas; unificado', donde)
            elif x.clase == 'EMPRESA' and len({fold(n) for n in f}) > 1:
                self._avisar(x, 'El nombre aparece con y sin punto o coma; unificado', donde)
            if x.clase == 'PERSONA':
                if any(comparar_nombres(toks_nombre(a), toks_nombre(b)) == 'errata' for i, a in enumerate(f) for b in f[:i]):
                    self._avisar(x, 'El nombre aparece con una letra distinta; unificado como errata', donde)
                if f and all(n.isupper() and n == fold(n).replace('N', 'N') or n.isupper() and not re.search('[ÁÉÍÓÚ]', n) for n in f):
                    if any(w in _COMUNES_TILDE or re.search(r'(?:[AEIOU][^AEIOU]?[^AEIOU])EZ$', w) and len(w) > 4 for w in x.toks()):
                        self._avisar(x, 'El nombre solo aparece en mayúsculas y sin tilde: comprobar si la lleva', donde)
        for x in self.datos:
            if x.dudoso:
                self._avisar(x, f'Se parece a {x.dudoso.etiqueta}: comprobar si es el mismo domicilio', self._donde(x.menciones))

    def nombre_persona(self, x):
        """Nombre completo, con mayúscula inicial y con tilde si aparece con ella en algún sitio."""
        reales = Counter(_limpio(self.textos[d][s:e]) for d, s, e in x.menciones) or x.formas
        n = max(len(toks_nombre(k)) for k in reales)
        base = max((k for k in reales if len(toks_nombre(k)) == n), key=lambda k: (reales[k], not k.isupper(), ',' not in k))
        if ',' in base:
            ap, _, nom = base.partition(',')
            base = f'{nom.strip()} {ap.strip()}'
        con_tilde = {}
        for k in reales:
            for w in re.findall(r"[^\W\d_]+", k):
                if w.upper() != fold(w):
                    con_tilde[fold(w)] = w
        pal = [con_tilde.get(fold(w), w) for w in base.split()]
        return ' '.join(w.lower() if fold(w) in PARTICULAS and i else '-'.join(z[:1].upper() + z[1:].lower() for z in w.split('-')) for i, w in enumerate(pal))

    def nombre_empresa(self, x):
        def nota(n):
            return (bool(re.search(LEGAL + r'\s*$', fold(n))), sum(c != fold(c) for c in n.upper() if c != 'Ñ'), n.endswith('.'), x.formas[n], len(n))
        return max(x.formas, key=nota).upper()

    def _tabla(self):
        usadas = {r for tr in self.tramos for _, _, r in tr}
        en_doc = lambda e: any(e in r for r in usadas)
        filas = []
        compartidas = lambda x: len(x.titulares) > 1
        expediente = [x for x in self.datos if x.tipo in ('OS', 'MUNICIPIO') or x.tipo.startswith('ACTA')]
        for x in sorted(expediente, key=lambda x: (x.tipo == 'MUNICIPIO', x.tipo != 'OS', min(x.menciones)[:2])):
            filas.append(Fila(x.etiqueta, x.equivalencia(), TIPO_DATO[x.tipo], self._titular_expediente(x), self._observacion(x)))
        ents = sorted((x for x in self.empresas + self.personas if x.etiqueta),
                      key=lambda x: (x.rol != 'EMPRESA', (list(('EMPRESA',) + ROLES)).index(x.rol), int(x.etiqueta.rsplit('_', 1)[1])))
        orden = ['CIF', 'CCC', 'DNI', 'NIE', 'NAF', 'DIRECCION', 'TELEFONO', 'CORREO']
        puestas = set()
        for x in ents:
            if not en_doc(f'({x.etiqueta})') and not any(re.search(rf'\b{x.etiqueta}\b', r) for r in usadas):
                continue
            nombre = self.nombre_empresa(x) if x.clase == 'EMPRESA' else self.nombre_persona(x).upper() if x.rol == 'EMPRESA' else self.nombre_persona(x)
            suyos = [y for y in self.datos if x in y.titulares and y.etiqueta]
            inspeccionada = x.rol == 'EMPRESA' and any(y.tipo in ('CIF', 'CCC') for y in suyos)
            obs = 'Empresa inspeccionada' if inspeccionada and x.etiqueta == 'EMPRESA_1' else 'Mismo nombre que otra persona' if x.homonimo else ''
            obs = '; '.join(filter(None, (obs, self._observacion(x))))
            filas.append(Fila(f'({x.etiqueta})', nombre, TIPO_DATO[x.rol], x.etiqueta, obs))
            for y in sorted(suyos, key=lambda y: (orden.index(y.tipo), y.etiqueta)):
                if id(y) in puestas:
                    continue
                puestas.add(id(y))
                tit = ' y '.join(t.etiqueta for t in y.titulares)
                filas.append(Fila(y.etiqueta, y.equivalencia(), TIPO_DATO[y.tipo], tit, '; '.join(filter(None, ('mismo domicilio' if compartidas(y) else '', self._observacion(y))))))
        self.filas = filas
        # datos sin titular: no tienen etiqueta propia, pero la persona debe poder consultarlos
        self.sueltos = [Fila(SIN_TITULAR, x.equivalencia(), TIPO_DATO[x.tipo], '', self._donde(x.menciones)) for x in self.datos if not x.titulares and x.etiqueta == SIN_TITULAR]

    def _observacion(self, x):
        """Lo que el texto dice de un dato, con fórmulas fijas y solo con etiquetas. Si no lo dice, vacío."""
        ctx = []                                                # (antes en la misma frase, antes, después)
        for d, s, e, *_ in x.menciones:
            f = re.sub(r'\s', ' ', fold(self.vistos[d]))
            antes = f[max(0, s - 300):s]
            # la frase empieza tras un punto y mayúscula: "BAR UNO S.L. las actuaciones" no la corta
            cortes = [m.end() for m in re.finditer(r'[.;]\s+(?=[' + MAY + r'(])', self.vistos[d][max(0, s - 300):s])]
            ctx.append((antes[cortes[-1] if cortes else 0:], antes, re.split(r'[.;] ', f[e:e + 200])[0]))
        hay = lambda rx, k: any(re.search(rx, c[k]) for c in ctx)
        cerca = lambda tipo, d, s, n: next((o for a, _, o in sorted(self.ocupado[d], key=lambda z: -z[0])
                                            if isinstance(o, Dato) and o.tipo.startswith(tipo) and 0 <= s - a < n), None)
        if isinstance(x, Dato):
            if x.tipo == 'OS' and sum(y.tipo == 'OS' for y in self.datos) > 1:
                if hay(r'N/REF\W*$|SE (?:LE )?ASIGNA', 0):
                    return 'Actuación actual'
                return 'Antecedente' if hay(r'\bANTECEDENTES?\b', 0) else ''
            if x.tipo.startswith('ACTA'):
                d, s = min(x.menciones)[:2]
                os_ = cerca('OS', d, s, 200)
                return f'Extendida en {os_.etiqueta.strip("()")}' if os_ and re.search(r'\bEXTEND|\bEXTIEND|\bLEVANT', ctx[0][1][-120:]) else ''
            if x.tipo == 'DIRECCION' and any(t.rol == 'EMPRESA' for t in x.titulares):
                notas = [n for n, rx in (('Domicilio social', r'DOMICILIO SOCIAL[^,;]{0,40}$'), ('Centro de trabajo', r'CENTROS? DE TRABAJO\b[^;]{0,120}$')) if hay(rx, 0)]
                if len(notas) == 2 and not hay(r'DOMICILIO SOCIAL Y CENTRO', 0) and len(x.menciones) == 1:
                    notas = notas[:1]                             # el rótulo más cercano es el suyo
                unica = sum(y.tipo == 'DIRECCION' and bool(set(y.titulares) & set(x.titulares)) for y in self.datos) == 1
                if not notas and unica and any(re.search(r'CENTRO DE TRABAJO (?:INDICADO|CITADO|MENCIONADO|REFERIDO|SEÑALADO|SENALADO|ANTERIOR)', re.sub(r'\s+', ' ', fold(t))) for t in self.vistos):
                    notas = ['Centro de trabajo']
                return '; '.join(notas)
            return ''
        if x.clase == 'EMPRESA':
            return next((n for n, rx in (('Seguro médico', r'(?:SEGURO|POLIZA) (?:MEDIC[OA]|DE SALUD)(?: (?:DE|CON|CON LA|DE LA))?\W*$'), ('Mutua', r'\bMUTUA\W*$'),
                                         ('Aseguradora', r'\bASEGURADORA\W*$')) if hay(rx, 0)), '')
        notas = []
        for m, f in (('Encargado', 'ENCARGADO'), ('Encargada', 'ENCARGADA'), ('Gerente', 'GERENTE')):
            if hay(rf'^\W*(?:CON \W*)?(?:\(?DNI\W*\w+\W*)?(?:QUIEN |QUE )?(?:DICE SER|MANIFIESTA SER|ES|COMO)? ?(?:EL |LA )?{f}\b', 2) or hay(rf'\b(?:EL|LA) {f}\W*(?:DON|DONA|D|DNA)?\W*$', 0):
                notas.append(m)
        if hay(r'\bATENDID[OA]\b[^,;]{0,40}\bPOR\W*(?:EL |LA )?(?:DON|DONA|D|DNA)?\W*$|\bATIENDE\b[^,;]{0,30}\W(?:DON|DONA|D|DNA)?\W*$', 0):
            notas.append('Atiende la visita' if not notas else 'atiende la visita')
        actas = [y for y in self.datos if y.tipo.startswith('ACTA')]
        if not notas and len(actas) == 1 and ctx and all(re.search(r'\bDICHA (?:ACTUACION|ACTA)\b', c[0]) for c in ctx):
            return f'Solo consta en {actas[0].etiqueta.strip("()")}'
        return '; '.join(notas)

    def _titular_expediente(self, x):
        if x.tipo == 'MUNICIPIO':
            return 'Lugar'
        if x.tipo.startswith('ACTA'):                            # un acta es de la empresa citada justo antes
            d, s = min(x.menciones)[:2]
            antes = [(a, o) for a, _, o in self.ocupado[d] if isinstance(o, Entidad) and o.rol == 'EMPRESA' and a < s]
            if antes:
                return max(antes, key=lambda z: z[0])[1].etiqueta
        return 'Expediente'

    # ------------------------------------------------------------ comprobación final
    def restos(self, texto):
        """¿Queda algún dato real en un texto ya anonimizado? Devuelve (seguros, sospechas), descritos SIN el dato.

        seguros: un dato conocido sigue ahí (el documento no se entrega). sospechas: algo tiene pinta de dato."""
        f, seguros, dudas = fold(texto), [], []
        for x in self.empresas:
            if any(re.search(self._rx_empresa(k), f) for k in x.nucleos):
                seguros.append(f'queda el nombre de ({x.etiqueta})')
        for x in self.personas:
            if any(re.search(_patron(re.findall(r'[A-Z]+', fold(n))), f) for n in x.formas if len(toks_nombre(n)) >= 2):
                seguros.append(f'queda el nombre de ({x.etiqueta})')
        for n in self.firmantes:
            p = re.findall(r'[A-Z]+', fold(limpiar_nombre(n) or ''))
            if p and re.search(_patron(p), f):
                seguros.append('queda el nombre de quien firma')
        compacto = re.sub(r'[^A-Z0-9]', '', f)
        for x in self.datos:
            if x.tipo == 'MUNICIPIO':
                continue
            if any(len(v) >= 8 and v in compacto for v in {re.sub(r'[^A-Z0-9]', '', fold(m[3])) for m in x.menciones}):
                seguros.append(f'queda el dato de {x.etiqueta}')
        for nombre, rx in (('un DNI o NIE', RX_DNI), ('un CIF', RX_CIF), ('una cuenta bancaria', RX_IBAN), ('un correo', RX_EMAIL),
                           ('una página web', RX_URL), ('un número de orden de servicio', RX_OS), ('un CCC o NAF', RX_LARGO),
                           ('un número de acta', RX_ACTA)):
            if rx.search(f):
                seguros.append(f'queda {nombre}')
        if re.search(r'(?m)\bCSV\b\s*:|SELLO DE TIEMPO|DIRECCION DE VALIDACION|^\W*FIRMANTE\b|^\W*FDO\b', f):
            seguros.append('quedan datos de firma o validación')
        if 'ARCHIVO INCRUSTADO' in f:
            seguros.append('quedan imágenes o archivos incrustados')
        for m in RX_VIA.finditer(f):                              # sin los filtros con los que se buscan los domicilios
            sig = re.match(r'[\s.:]*(?:(?:de|del|la|las|los|el)\s+)*([' + MAY + r'])[^\n;()]{2,45}?\d', texto[m.end():])
            if sig:
                dudas.append('puede quedar un domicilio')
        conocidos = {w for x in self.personas for w in x.toks() if len(w) >= 3}
        for ln in texto.split('\n'):
            if ln.strip()[:1].isupper() and (tk := toks_nombre(ln)) and not re.search(r'[\d(\[]', ln) and set(tk) <= conocidos:
                dudas.append('puede quedar un apellido suelto')
        if RX_TEL.search(f):
            dudas.append('puede quedar un teléfono')
        etiquetas = {x.etiqueta for x in self.empresas + self.personas}
        for m in re.finditer(r'\b(?:D\.|Dª\.?|Dña\.?|Don|Doña|Sr\.|Sra\.)\s+[' + MAY + r'][a-zñáéíóú]+', texto):
            dudas.append('puede quedar un nombre detrás de "D.", "Dña.", "Sr." o "Sra."')
        for m in re.finditer(r'\(((?:[A-Z]+ )*(?:EMPRESA|' + '|'.join(ROLES) + r')_[\w]+)\)', texto):
            if m.group(1).split(' ')[-1] in etiquetas or f'({m.group(1)})' in {q.etiqueta for q in self.filas}:
                continue
            dudas.append(f'la etiqueta ({m.group(1)}) no está en la tabla')
        return list(dict.fromkeys(seguros)), list(dict.fromkeys(dudas))
