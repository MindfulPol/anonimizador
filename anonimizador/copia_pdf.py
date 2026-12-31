"""Copia anonimizada de un PDF con el mismo aspecto que el original.

Cada dato personal se cambia por su etiqueta ([PERSONA_1], [DNI_2]...), la misma que en el .txt, sobre fondo
amarillo claro para que se vea qué se ha quitado. El texto original se BORRA del archivo (no solo se tapa).

Al final, comprobar() abre la copia por separado y busca cualquier resto: si queda algo, la copia no se guarda.

Páginas escaneadas: el modelo de OCR no dice dónde está cada palabra, así que esas páginas se cambian por un
recuadro gris con un aviso (su texto anonimizado está en el .txt).
"""
import math, re, unicodedata
from dataclasses import dataclass, field

import pymupdf

from . import core
from .extract import quitar_rayas

AMARILLO = (1.0, 0.93, 0.55)
GRIS = (0.88, 0.88, 0.88)
LETRA_MIN = 4.0
# Sin TEXT_MEDIABOX_CLIP: también el texto que queda fuera de la página visible. Sin
# TEXT_PRESERVE_LIGATURES: "ﬁ" sale como "fi", para que los nombres coincidan con las reglas.
FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE
# MuPDF borra cualquier carácter que toque el recuadro, aunque sea un poco: se recorta para no
# llevarse la línea de arriba o de abajo ni la letra de al lado.
RECORTE_ALTO, RECORTE_ANCHO = 0.30, 0.15


@dataclass
class Copia:
    data: bytes | None = None                     # el PDF anonimizado, o None si no se debe guardar
    avisos: list = field(default_factory=list)    # cosas que revisar (la copia sí se guarda)
    motivo: str = ''                              # por qué no se guarda


# ---------------------------------------------------------------- texto de la página con posiciones
def _direccion(line):
    dx, dy = line['dir']
    return round(math.degrees(math.atan2(-dy, dx))) % 360


def texto_con_posiciones(page):
    """Texto de la página en orden de lectura y, por cada carácter, su posición (None si es un separador añadido).

    Las líneas que están a la misma altura se juntan en una fila, como hace get_text(sort=True) al extraer el .txt."""
    horiz, otras = [], []
    for b in page.get_text('rawdict', flags=FLAGS)['blocks']:
        if b.get('type') != 0:
            continue
        for ln in b['lines']:
            chars = [(ch['c'], pymupdf.Rect(ch['bbox']), ch['origin'], sp['size'], (sp['font'], sp['flags'], sp['color']))
                     for sp in ln['spans'] for ch in sp['chars']]
            if chars:
                (horiz if _direccion(ln) == 0 else otras).append((ln, chars))
    horiz.sort(key=lambda x: x[0]['bbox'][3])
    filas = []
    for item in horiz:
        y1, alto = item[0]['bbox'][3], item[0]['bbox'][3] - item[0]['bbox'][1]
        if filas and abs(y1 - filas[-1][0]) < 0.5 * max(alto, 1):
            filas[-1][1].append(item)
        else:
            filas.append([y1, [item]])
    filas = [sorted(f[1], key=lambda x: x[0]['bbox'][0]) for f in filas] + [[o] for o in otras]

    text, info = [], []
    for ri, fila in enumerate(filas):
        if ri:
            text.append('\n'); info.append(None)
        for li, (ln, chars) in enumerate(fila):
            if li:
                # columnas separadas: tantos espacios como quepan en el hueco, como get_text(sort=True) al hacer el .txt,
                # para que una búsqueda no junte dos columnas en la copia si no las junta en el texto
                hueco = ln['bbox'][0] - fila[li - 1][0]['bbox'][2]
                n = max(1, min(40, int(hueco / (0.5 * max(chars[0][3], 1)))))
                text.append(' ' * n); info.extend([None] * n)
            prev = None
            for c, rect, origin, size, letra in chars:
                # entre trozos de una misma línea separados por un hueco, un espacio (si el PDF no lo trae)
                if prev and c != ' ' and prev[0] != ' ' and _direccion(ln) == 0 and rect.x0 - prev[1].x1 > 0.25 * size:
                    text.append(' '); info.append(None)
                text.append(c); info.append((id(ln), rect, origin, size, _direccion(ln), letra))
                prev = (c, rect)
    return ''.join(text), info


def _es_ilegible(text):
    """Texto con fuentes sin tabla de caracteres: sale basura y no se puede buscar en él."""
    vis = [c for c in text if not c.isspace()]
    if not vis:
        return False
    raro = sum(1 for c in vis if c == '�' or 0xE000 <= ord(c) <= 0xF8FF or unicodedata.category(c) == 'Cc')
    return raro > 0.1 * len(vis)


def _alnum_fuera(text, spans):
    """Letras y números que NO se sustituyen (para comprobar que la copia no pierde nada más)."""
    keep, pos = [], 0
    for s, e, _ in spans:
        keep.append(text[pos:s]); pos = e
    keep.append(text[pos:])
    return len(re.sub(r'[\W_]', '', ''.join(keep)))


# ---------------------------------------------------------------- crear la copia
def _poner_etiqueta(page, label, rect, origin, size, angulo):
    largo_disp = rect.width if angulo in (0, 180) else rect.height
    largo_1 = pymupdf.get_text_length(label, fontname='helv', fontsize=1)
    fs = max(LETRA_MIN, min(size, largo_disp / largo_1 if largo_1 else size))
    if angulo % 90:
        page.insert_text((rect.x0, rect.y1), label, fontsize=fs, fontname='helv', color=(0, 0, 0))
    else:
        page.insert_text(origin, label, fontsize=fs, fontname='helv', color=(0, 0, 0), rotate=angulo)


def _pagina_gris(doc, i, mensaje):
    w, h = doc[i].rect.width, doc[i].rect.height
    doc.delete_page(i)
    pg = doc.new_page(i, width=w, height=h)
    pg.draw_rect(pg.rect, color=None, fill=GRIS)
    pg.insert_textbox(pymupdf.Rect(40, h / 2 - 60, w - 40, h / 2 + 60), mensaje, fontsize=13,
                      fontname='helv', align=pymupdf.TEXT_ALIGN_CENTER)


def crear_copia(path, reg, nombre_txt, paginas_escaneadas=()):
    """Devuelve una Copia. reg es el Registry del caso, ya compilado."""
    res = Copia()
    try:
        doc = pymupdf.open(path)
    except Exception as e:
        res.motivo = f'no se pudo abrir el PDF ({type(e).__name__})'
        return res
    with doc:
        if doc.needs_pass:
            res.motivo = 'el PDF tiene contraseña'
            return res
        n = doc.page_count
        try:
            doc.bake()          # campos de formulario y notas pasan a ser texto de la página, y se anonimizan con él
        except Exception:
            pass
        grises, antes, etiquetas_alnum, con_imagenes, escaneo_con_texto = [], 0, 0, [], []
        for i, page in enumerate(doc):
            if i in paginas_escaneadas:
                grises.append((i, 'escaneada'))
                continue
            if page.rotation:
                page.remove_rotation()
            text, info = texto_con_posiciones(page)
            if _es_ilegible(text):
                grises.append((i, 'ilegible'))
                continue
            spans = reg.spans(text)
            antes += _alnum_fuera(text, spans)
            # Imágenes (logos, firmas, sellos...): no se pueden leer, así que se quitan de la copia. Si la imagen es
            # la página entera (escaneo con texto por debajo), se borran solo los trozos bajo cada etiqueta.
            area = abs(page.rect) or 1
            escaneo, quitar = False, []
            for im in page.get_image_info():
                r = pymupdf.Rect(im['bbox']) & page.rect
                if r.is_empty:
                    continue
                if abs(r) / area > 0.6:
                    escaneo = True
                else:
                    quitar.append(r)
            if escaneo:
                escaneo_con_texto.append(i + 1)
            if quitar:
                con_imagenes.append(i + 1)
            for r in quitar:
                page.add_redact_annot(r, fill=False, cross_out=False)

            marcas = []    # (etiqueta o None, recuadro completo, origen, tamaño, ángulo)
            for s, e, ph in spans:
                grupos = {}
                for k in range(s, e):
                    if info[k] is None or text[k].isspace():
                        continue
                    key, rect, origin, size, ang, _ = info[k]
                    g = grupos.setdefault(key, [pymupdf.Rect(rect), origin, size, ang, rect, rect])
                    g[0] |= rect
                    g[5] = rect
                grupos = list(grupos.values())
                ancho = lambda g: g[0].width if g[3] in (0, 180) else g[0].height
                con_etiqueta = max(range(len(grupos)), key=lambda j: ancho(grupos[j])) if grupos else -1
                for gi, (full, origin, size, ang, first, last) in enumerate(grupos):
                    if ang in (0, 180):
                        r = pymupdf.Rect(full.x0 + RECORTE_ANCHO * first.width, full.y0 + RECORTE_ALTO * full.height,
                                         full.x1 - RECORTE_ANCHO * last.width, full.y1 - RECORTE_ALTO * full.height)
                    else:
                        r = pymupdf.Rect(full.x0 + RECORTE_ALTO * full.width, full.y0 + RECORTE_ANCHO * first.height,
                                         full.x1 - RECORTE_ALTO * full.width, full.y1 - RECORTE_ANCHO * last.height)
                    page.add_redact_annot(r.normalize(), fill=False, cross_out=False)
                    if gi == con_etiqueta and ang == 0:    # etiqueta al principio del tramo más ancho
                        origin = (full.x0, origin[1])
                    # la etiqueta va en el tramo más ancho, y se repite en los demás si cabe con letra legible
                    cabe = ancho(grupos[gi]) / pymupdf.get_text_length(ph, fontname='helv', fontsize=1) >= 5
                    marcas.append((ph if gi == con_etiqueta or cabe else None, full, origin, size, ang, first, last))
            if marcas or quitar:
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS if escaneo else pymupdf.PDF_REDACT_IMAGE_REMOVE,
                                      graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)
                for r in quitar:
                    page.draw_rect(r, color=(0.6, 0.6, 0.6), fill=GRIS, width=0.5, overlay=True)
                    if r.width > 40 and r.height > 10:
                        if page.insert_textbox(r, 'imagen quitada', fontsize=min(8, r.height * 0.6), fontname='helv',
                                               color=(0.35, 0.35, 0.35), align=pymupdf.TEXT_ALIGN_CENTER) >= 0:
                            etiquetas_alnum += len('imagenquitada')
                for label, full, origin, size, ang, first, last in marcas:
                    # un poco hacia dentro, para no tapar el borde de la letra de al lado
                    m = 0.08
                    fondo = (pymupdf.Rect(full.x0 + m * first.width, full.y0, full.x1 - m * last.width, full.y1)
                             if ang in (0, 180) else
                             pymupdf.Rect(full.x0, full.y0 + m * first.height, full.x1, full.y1 - m * last.height))
                    page.draw_rect(fondo, color=None, fill=AMARILLO, overlay=True)
                for label, full, origin, size, ang, first, last in marcas:
                    if label:
                        _poner_etiqueta(page, label, full, origin, size, ang)
                        etiquetas_alnum += len(re.sub(r'[\W_]', '', label))

        for i, por in grises:
            msg = (f'Página {i + 1}: escaneada.\nEn esta copia no se puede anonimizar sobre la imagen.\n'
                   f'Su texto anonimizado está en {nombre_txt}.') if por == 'escaneada' else \
                  (f'Página {i + 1}: el texto de esta página no se puede leer bien.\n'
                   f'Revisa el original a mano; no se ha incluido en la copia.')
            _pagina_gris(doc, i, msg)
            if por == 'ilegible':
                res.avisos.append(f'página {i + 1}: su texto sale ilegible (fuentes raras); se ha tapado entera en la copia. '
                                  'Revisa también el .txt de esa página')
        try:
            doc.set_toc([])
        except Exception:
            pass
        doc.scrub(attached_files=True, embedded_files=True, hidden_text=True, javascript=True, metadata=True,
                  redactions=True, remove_links=True, reset_fields=True, reset_responses=True, thumbnails=True,
                  xml_metadata=True, clean_pages=True)
        doc.set_metadata({})
        data = doc.tobytes(garbage=4, deflate=True, clean=True, encryption=pymupdf.PDF_ENCRYPT_NONE)

    if escaneo_con_texto:
        res.avisos.append('página ' + ', '.join(map(str, escaneo_con_texto)) + ': es un escaneo con texto por debajo. '
                          'Se ha borrado también la imagen bajo cada etiqueta, pero compruébala a ojo')
    if con_imagenes:
        donde = (f'{len(con_imagenes)} páginas' if len(con_imagenes) > 5 else 'página ' + ', '.join(map(str, con_imagenes)))
        res.avisos.append(f'se han quitado de la copia las imágenes (logos, firmas, sellos...) de {donde}: pueden llevar '
                          'nombres o CIF que la herramienta no lee. En el original siguen estando')

    problemas, despues = comprobar(data, reg, n, etiquetas_alnum, {i for i, _ in grises})
    if problemas:
        res.motivo = '; '.join(problemas[:5])
        return res
    if despues < antes - 2:
        res.avisos.append(f'puede que se hayan borrado {antes - despues} letras o cifras de más junto a alguna etiqueta. '
                          'Compara la copia con el original')
    res.data = data
    return res


# ---------------------------------------------------------------- comprobación independiente
def comprobar(data, reg, paginas, etiquetas_alnum=0, sin_contar=()):
    """Abre la copia ya guardada y busca cualquier resto. Devuelve (problemas, letras_y_cifras_que_quedan).

    No reutiliza nada del proceso de creación salvo leer el texto: lee de tres maneras distintas para no fiarse
    del orden de una sola."""
    problemas, textos, quedan = [], [], 0
    with pymupdf.open(stream=data, filetype='pdf') as doc:
        if doc.page_count != paginas:
            problemas.append(f'la copia tiene {doc.page_count} páginas y el original {paginas}')
        if doc.embfile_count():
            problemas.append('la copia lleva archivos adjuntos')
        for pg in doc:
            if list(pg.annots()) or list(pg.widgets()):
                problemas.append(f'página {pg.number + 1}: quedan notas o campos de formulario')
            if any(abs(pymupdf.Rect(im['bbox']) & pg.rect) < 0.6 * abs(pg.rect) for im in pg.get_image_info()):
                problemas.append(f'página {pg.number + 1}: quedan imágenes (logos, firmas, sellos...)')
            if pg.get_links():
                problemas.append(f'página {pg.number + 1}: quedan enlaces')
            textos.append(quitar_rayas(pg.get_text('text', flags=FLAGS, sort=True)))
            textos.append(pg.get_text('text', flags=FLAGS | pymupdf.TEXT_PRESERVE_LIGATURES))
            t, _ = texto_con_posiciones(pg)
            textos.append(t)
            if pg.number not in sin_contar:
                quedan += len(re.sub(r'[\W_]', '', t))
        textos.append(' '.join(str(v) for v in (doc.metadata or {}).values() if v))
        textos.append(doc.get_xml_metadata() or '')
        textos.append(' '.join(str(x[1]) for x in doc.get_toc()))
    for t in textos:
        for s, e, ph in reg.spans(t):
            problemas.append(f'queda sin quitar un dato de {ph}')
            break
    return list(dict.fromkeys(problemas)), quedan - etiquetas_alnum
