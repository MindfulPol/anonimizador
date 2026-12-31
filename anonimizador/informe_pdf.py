"""Informes y actas en PDF: el mismo documento con las etiquetas escritas en su sitio.

A diferencia de copia_pdf.py (nóminas y formularios, con cada dato en amarillo), aquí las etiquetas quedan dentro del
texto corrido: se borran las líneas del párrafo afectado y se vuelven a componer con un tipo de letra equivalente, en
el mismo sitio. Los párrafos sin datos no se tocan. Membretes, márgenes, firma y logos se borran del archivo.
"""
import re
from dataclasses import dataclass, field

import pymupdf

from . import copia_pdf
from .core import fold
from .informes import es_contacto, es_membrete, es_pagina, es_validacion

ARRIBA, ABAJO = 0.16, 0.90          # zonas de encabezado y pie, en fracción de la altura
_VINETA = re.compile(r'^\s*(?:\d{1,2}(?:\.\d{1,2})*[.)ºª]+-?|[a-zA-Z][.)]|[-–•·▪●*o])\s+\S')


@dataclass
class Linea:
    s: int                       # posición en el texto del documento
    e: int
    rect: object
    base: float
    size: float
    ang: int
    fila: int = 0


@dataclass
class Pagina:
    ini: int
    texto: str
    info: list
    lineas: list = field(default_factory=list)
    reconstruir: bool = False    # escaneada: se compone una página nueva con el texto


class InformePDF:
    def __init__(self, path, textos_ocr=None):
        """textos_ocr: {nº de página: texto} de las páginas escaneadas."""
        self.doc = pymupdf.open(path)
        if self.doc.needs_pass:
            raise ValueError('el PDF tiene contraseña')
        try:
            self.doc.bake()
        except Exception:
            pass
        self.paginas, self.ilegibles, pos, partes = [], [], 0, []
        for i, pg in enumerate(self.doc):
            if pg.rotation:
                pg.remove_rotation()
            if textos_ocr and i in textos_ocr:
                p = Pagina(pos, textos_ocr[i], [], reconstruir=True)
            else:
                t, info = copia_pdf.texto_con_posiciones(pg)
                if copia_pdf._es_ilegible(t):
                    self.ilegibles.append(i + 1)
                    t, info = '', []
                p = Pagina(pos, t, info)
                p.lineas = self._lineas(p)
                area = abs(pg.rect) or 1                        # escaneo con el texto (invisible) por debajo
                if any(abs(pymupdf.Rect(im['bbox']) & pg.rect) > 0.6 * area for im in pg.get_image_info()):
                    p.reconstruir = True
            self.paginas.append(p); partes.append(p.texto); pos += len(p.texto) + 1
        self.texto = re.sub('[\xa0\u2007\u202f\u2009]', ' ', '\n'.join(partes))
        self.borrados = self._zonas()

    @staticmethod
    def _lineas(p):
        out, k, n, fila = [], 0, len(p.texto), 0
        while k < n:
            if p.info[k] is None:
                fila += p.texto[k] == '\n'; k += 1
                continue
            clave, s = p.info[k][0], k
            while k < n and (p.info[k] is None and p.texto[k] != '\n' and k + 1 < n and p.info[k + 1] and p.info[k + 1][0] == clave
                             or p.info[k] is not None and p.info[k][0] == clave):
                k += 1
            vis = [p.info[j] for j in range(s, k) if p.info[j] and not p.texto[j].isspace()]
            if vis:
                r = pymupdf.Rect(vis[0][1])
                for x in vis:
                    r |= x[1]
                out.append(Linea(p.ini + s, p.ini + k, r, vis[0][2][1], max(x[3] for x in vis), vis[0][4], fila))
        return out

    # ------------------------------------------------------------ membrete, márgenes y pie, por su posición
    def _zonas(self):
        repetidas = {}
        for i, p in enumerate(self.paginas):
            for ln in p.lineas:
                k = (re.sub(r'\W|\d', '', fold(self._t(ln))), round(ln.rect.x0 / 4), round(ln.rect.y0 / 4))
                repetidas.setdefault(k, set()).add(i)
        out = []
        for i, p in enumerate(self.paginas):
            alto, ancho = self.doc[i].rect.height, self.doc[i].rect.width
            cuerpo = [ln for ln in p.lineas if ln.ang == 0 and ARRIBA * alto < ln.rect.y0 < ABAJO * alto and ln.rect.width > 0.4 * ancho]
            izq = min((ln.rect.x0 for ln in cuerpo), default=0)
            der = max((ln.rect.x1 for ln in cuerpo), default=ancho)
            borrar = []
            for ln in p.lineas:
                t = self._t(ln)
                rep = len(repetidas[(re.sub(r'\W|\d', '', fold(t)), round(ln.rect.x0 / 4), round(ln.rect.y0 / 4))]) > 1
                arriba, abajo = ln.rect.y1 < ARRIBA * alto, ln.rect.y0 > ABAJO * alto
                titulo = re.match(r'^\W*(?:I\s?N\s?F\s?O\s?R\s?M\s?E|INFORME|ACTA|DILIGENCIA)\b', fold(t))
                if ln.ang != 0 or cuerpo and (ln.rect.x1 < izq - 2 and ln.rect.width < 60 and not re.match(r'\W*\w{0,4}\W*$', t) or ln.rect.x0 > der + 2):
                    borrar.append(ln)                            # márgenes: texto en vertical o fuera de la caja del texto
                elif es_validacion(t) or es_membrete(t) and (arriba or abajo or rep):
                    borrar.append(ln)
                elif (arriba or abajo) and not es_pagina(t) and not titulo and (rep or es_contacto(t)):
                    borrar.append(ln)
            out += [(ln.s, ln.e, '') for ln in borrar]
        return out

    def _t(self, ln):
        return self.texto[ln.s:ln.e] if hasattr(self, 'texto') else ''

    # ------------------------------------------------------------ escribir
    def aplicar(self, tramos):
        """Devuelve (bytes del PDF, avisos)."""
        avisos, vacias, con_imagenes = [], [], []
        for i, p in enumerate(self.paginas):
            pg, fin = self.doc[i], p.ini + len(p.texto)
            mios = [(s, e, r) for s, e, r in tramos if s < fin and e > p.ini]
            if p.reconstruir:
                self._rehacer(i, p, mios)
                avisos.append(f'página {i + 1}: era un escaneo; se ha vuelto a escribir con el texto leído. Compárala con el original')
                continue
            if i + 1 in self.ilegibles:
                copia_pdf._pagina_gris(self.doc, i, f'Página {i + 1}: su texto no se puede leer y se ha quitado.\nRevisa el original a mano.')
                avisos.append(f'página {i + 1}: su texto no se puede leer (fuentes raras) y se ha quitado entera')
                continue
            if self._pagina(pg, p, mios, avisos, i):
                con_imagenes.append(i + 1)
            t, _ = copia_pdf.texto_con_posiciones(pg)
            quedan = [x for x in t.split('\n') if x.strip() and not es_pagina(x)]
            if not quedan and p.texto.strip():
                vacias.append(i)
        if con_imagenes:
            avisos.append('se han quitado imágenes del cuerpo del documento (página ' + ', '.join(map(str, con_imagenes)) + '): pueden llevar datos que la herramienta no lee')
        if vacias and len(vacias) < len(self.doc):
            self.doc.delete_pages(vacias)                        # solo tenían la firma o el membrete
        try:
            self.doc.set_toc([])
        except Exception:
            pass
        self.doc.scrub(attached_files=True, embedded_files=True, hidden_text=True, javascript=True, metadata=True, redactions=True,
                       remove_links=True, reset_fields=True, reset_responses=True, thumbnails=True, xml_metadata=True, clean_pages=True)
        self.doc.set_metadata({})
        try:
            self.doc.subset_fonts()
        except Exception:
            pass
        return self.doc.tobytes(garbage=4, deflate=True, clean=True, encryption=pymupdf.PDF_ENCRYPT_NONE), avisos

    def _pagina(self, pg, p, tramos, avisos, i):
        alto = pg.rect.height
        borradas = [ln for ln in p.lineas if any(s <= ln.s and ln.e <= e and not r for s, e, r in tramos)
                    or not self._resto(ln, tramos).strip()]
        tocadas = [ln for ln in p.lineas if ln not in borradas and any(s < ln.e and e > ln.s for s, e, _ in tramos)]
        parrafos = []
        for ln in tocadas:
            if not any(ln in g for g in parrafos):
                parrafos.append([x for x in self._parrafo(p, ln) if x not in borradas])
        nuevos = [self._componer(pg, p, g, tramos) for g in parrafos]

        # 1. borrar el texto. MuPDF quita toda letra que toque el recuadro: se recorta en vertical para no llevarse la línea de al lado
        for ln in borradas + [x for g in parrafos for x in g]:
            r = pymupdf.Rect(ln.rect)
            c = copia_pdf.RECORTE_ALTO
            r = pymupdf.Rect(r.x0, r.y0 + c * r.height, r.x1, r.y1 - c * r.height) if ln.ang in (0, 180) else \
                pymupdf.Rect(r.x0 + c * r.width, r.y0, r.x1 - c * r.width, r.y1)
            pg.add_redact_annot(r.normalize(), fill=False, cross_out=False)
        en_cuerpo = False
        for im in pg.get_image_info():
            r = pymupdf.Rect(im['bbox']) & pg.rect
            if not r.is_empty:
                en_cuerpo |= ARRIBA * alto < (r.y0 + r.y1) / 2 < ABAJO * alto
                pg.add_redact_annot(r, fill=False, cross_out=False)
        pg.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)

        # 2. rayas de subrayado y fondos que acompañaban a lo borrado
        restos = []
        for d in pg.get_drawings():
            r = pymupdf.Rect(d['rect'])
            fino = r.height < 2.5 and r.width < 0.75 * pg.rect.width
            for ln in borradas + [x for g in parrafos for x in g]:
                L = ln.rect
                bajo = fino and L.x0 - 3 <= r.x0 and r.x1 <= L.x1 + 3 and ln.base - 1 <= r.y0 <= L.y1 + 2
                if bajo or ln in borradas and r.contains(L) and abs(r) < 0.25 * abs(pg.rect):
                    restos.append(r + (-1, -1, 1, 1))
                    break
            else:
                if (r.y1 < ARRIBA * alto or r.y0 > 0.92 * alto) and abs(r) < 0.25 * abs(pg.rect) and borradas \
                        and any(r.y0 - 20 < b.rect.y1 and b.rect.y0 < r.y1 + 20 for b in borradas):
                    restos.append(r + (-1, -1, 1, 1))
        # MuPDF deja alguna raya cuando los recuadros se pisan: lo que quede se quita de una en una
        for grupo in [restos] + [[r] for r in restos]:
            if not grupo or len(grupo) == 1 and grupo is not restos and \
                    not any(grupo[0].contains(pymupdf.Rect(d['rect'])) for d in pg.get_drawings()):
                continue
            for r in grupo:
                pg.add_redact_annot(r, fill=False, cross_out=False)
            pg.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, text=pymupdf.PDF_REDACT_TEXT_NONE)

        # 3. escribir los párrafos nuevos
        for piezas, apretado in nuevos:
            for (x, y), t, fuente, size, color in piezas:
                tw = pymupdf.TextWriter(pg.rect, color=color)
                tw.append((x, y), t, font=fuente, fontsize=size)
                tw.write_text(pg)
            if apretado:
                avisos.append(f'página {i + 1}: alguna etiqueta no cabía y se ha escrito con letra más pequeña')
        return en_cuerpo

    def _resto(self, ln, tramos):
        """Texto de la línea que no se borra ni se sustituye (una etiqueta cuenta como texto)."""
        out, pos = [], ln.s
        for s, e, r in tramos:
            if s < ln.e and e > ln.s:
                out += [self.texto[pos:max(s, pos)], r if s >= ln.s else '']; pos = max(pos, min(e, ln.e))
        return ''.join(out) + self.texto[pos:ln.e]

    # ------------------------------------------------------------ párrafos
    def _parrafo(self, p, ln):
        """Líneas seguidas del mismo párrafo: mismo margen, misma letra, y la anterior llega hasta el margen derecho."""
        filas = {}
        for x in p.lineas:
            if x.ang == 0:
                filas.setdefault(x.fila, []).append(x)
        if len(filas.get(ln.fila, [])) > 1 and any(x is not ln and x.rect.x0 > ln.rect.x1 for x in filas[ln.fila]) or ln.ang != 0:
            return [ln]
        orden = sorted((x for x in p.lineas if x.ang == 0), key=lambda x: x.base)
        der = max((x.rect.x1 for x in orden if abs(x.rect.x0 - ln.rect.x0) < 40), default=ln.rect.x1)

        def sigue(a, b):
            if abs(a.size - b.size) > 0.6 or not 0.8 * a.size < b.base - a.base < 2.1 * a.size or _VINETA.match(self._t(b)):
                return False
            sangria = b.rect.x0 - a.rect.x0
            if not (abs(sangria) < 3 or 3 <= sangria < 45 and _VINETA.match(self._t(a)) or -45 < sangria < 0 and not _VINETA.match(self._t(a))):
                return False
            sig = re.match(r'\s*\S+', self._t(b))
            hueco = der - a.rect.x1                               # si cabía la palabra siguiente, el párrafo había terminado
            return hueco < max(12, 0.5 * a.size * len(sig.group().strip()) + 0.6 * a.size) if sig else False

        g = [ln]
        for paso in (-1, 1):
            k = orden.index(ln)
            while 0 <= (k := k + paso) < len(orden):
                x, ref = orden[k], g[0] if paso < 0 else g[-1]
                if x.fila == ref.fila:
                    continue
                if len([y for y in filas[x.fila] if y.rect.x0 >= ref.rect.x0 - 45]) > 1 or not (sigue(x, ref) if paso < 0 else sigue(ref, x)):
                    break
                g.insert(0, x) if paso < 0 else g.append(x)
        return g

    def _fuente(self, letra, cache={}):
        nombre, flags, _ = letra
        n = nombre.lower()
        negrita, cursiva = bool(flags & 16) or 'bold' in n, bool(flags & 2) or 'italic' in n or 'oblique' in n
        if flags & 8 or 'courier' in n:
            k = ('cour', 'cobo', 'coit', 'cobi')
        elif (flags & 4 or re.search(r'times|serif|garamond|georgia|roman|cambria', n)) and not re.search(r'arial|helv|calibri|verdana|sans', n):
            k = ('tiro', 'tibo', 'tiit', 'tibi')
        else:
            k = ('helv', 'hebo', 'heit', 'hebi')
        k = k[negrita + 2 * cursiva]
        if k not in cache:
            cache[k] = pymupdf.Font(k)
        return cache[k]

    def _componer(self, pg, p, g, tramos):
        """Vuelve a componer un párrafo en sus mismas líneas. Devuelve ([(punto, texto, fuente, tamaño, color)], apretado)."""
        # letras del párrafo con su formato, y las etiquetas con el formato de la letra a la que sustituyen
        letras = []
        for n, ln in enumerate(g):
            if n and not any(s < g[n - 1].e and e > ln.s for s, e, _ in tramos):     # un dato partido en dos líneas no deja espacio
                letras.append((' ', None))
            k = ln.s
            while k < ln.e:
                tr = next(((s, e, r) for s, e, r in tramos if s <= k < e), None)
                inf = p.info[k - p.ini]
                if tr:
                    if tr[0] == k:
                        ref = next((p.info[j - p.ini] for j in range(k, min(tr[1], ln.e)) if p.info[j - p.ini]), inf)
                        letras += [(c, ref[5]) for c in tr[2].replace(' ', '\u2060')]
                    k = min(tr[1], ln.e)
                    continue
                c = self.texto[k]
                letras.append((c, inf[5] if inf else None)); k += 1
        palabras, act = [], []
        for c, l in letras + [(' ', None)]:
            if c.isspace():
                if act:
                    palabras.append(act); act = []
            else:
                act.append((' ' if c == '\u2060' else c, l or (act[-1][1] if act else None)))
        size = g[0].size
        color = lambda l: tuple(((l[2] >> k) & 255) / 255 for k in (16, 8, 0))
        base = next((l for w in palabras for _, l in w if l), ('Helvetica', 0, 0))

        def trozos(w):
            out = []
            for c, l in w:
                l = l or base
                if out and out[-1][1] == l:
                    out[-1][0] += c
                else:
                    out.append([c, l])
            return out
        ws = [trozos(w) for w in palabras]
        ancho1 = [sum(self._fuente(l).text_length(t, 1) for t, l in w) for w in ws]
        esp1 = self._fuente(base).text_length(' ', 1)

        # hueco disponible en cada línea
        x0 = [ln.rect.x0 for ln in g]
        orig_der = max(ln.rect.x1 for ln in g)
        fila = [x for x in p.lineas if x.fila == g[0].fila and x.rect.x0 > g[0].rect.x1]
        limite = min([x.rect.x0 - 4 for x in fila], default=None)
        if limite is None:
            cuerpo = [x.rect.x1 for x in p.lineas if x.ang == 0 and x.rect.width > 0.4 * pg.rect.width]
            limite = max([orig_der] + (cuerpo if len(g) == 1 else []))
        for d in pg.get_drawings():                               # borde de una celda a la derecha
            r = pymupdf.Rect(d['rect'])
            if r.width < 2.5 and r.height > 5 and orig_der - 1 < r.x0 < limite and r.y0 < g[0].base < r.y1 + 1:
                limite = r.x0 - 3
        limite = max(limite, orig_der) if len(g) > 1 else max(limite, g[0].rect.x0 + 10)

        def repartir(sz):
            lineas, act, w = [], [], 0.0
            for k, a in enumerate(ancho1):
                n = min(len(lineas), len(g) - 1)
                extra = a * sz + (esp1 * sz if act else 0)
                if act and x0[n] + w + extra > limite + 0.5:
                    lineas.append(act); act, w, extra = [], 0.0, a * sz
                act.append(k); w += extra
            lineas.append(act)
            cabe = len(lineas) <= len(g) and all(x0[n] + sum(ancho1[k] for k in l) * sz + esp1 * sz * (len(l) - 1) <= limite + 0.6 for n, l in enumerate(lineas))
            return lineas, cabe
        sz, factor = size, 1.0
        lineas, cabe = repartir(sz)
        while not cabe and factor > 0.5:
            factor -= 0.02; sz = size * factor
            lineas, cabe = repartir(sz)
        lineas = lineas[:len(g) - 1] + [sum(lineas[len(g) - 1:], [])] if len(lineas) > len(g) else lineas

        justificado = len(g) > 2 and all(abs(ln.rect.x1 - orig_der) < 2.5 for ln in g[:-1]) or \
            len(g) == 2 and abs(g[0].rect.x1 - max(x.rect.x1 for x in p.lineas if x.ang == 0 and x.rect.x1 <= orig_der + 1)) < 2.5
        ultima_llena = abs(g[-1].rect.x1 - orig_der) < 1 and len(g) > 1 and not re.search(r'[.:;]\s*$', self._t(g[-1]))
        centro = None
        cuerpo = [x for x in p.lineas if x.ang == 0 and x.rect.width > 0.6 * pg.rect.width]
        if len(g) == 1 and cuerpo:                                # una línea centrada sigue centrada
            c0, c1 = min(x.rect.x0 for x in cuerpo), max(x.rect.x1 for x in cuerpo)
            if g[0].rect.x0 - c0 > 30 and abs((g[0].rect.x0 - c0) - (c1 - g[0].rect.x1)) < 6:
                centro = (c0 + c1) / 2
        piezas = []
        for n, l in enumerate(lineas):
            natural = sum(ancho1[k] for k in l) * sz + esp1 * sz * max(0, len(l) - 1)
            esp, x = esp1 * sz, x0[n]
            if justificado and len(l) > 1 and (n < len(lineas) - 1 or ultima_llena and n == len(g) - 1):
                esp = min(7 * esp, esp + (limite - x0[n] - natural) / (len(l) - 1))
            if centro:
                x = centro - natural / 2
            for k in l:
                for t, le in ws[k]:
                    f = self._fuente(le)
                    piezas.append(((x, g[n].base), t, f, sz, color(le)))
                    x += f.text_length(t, sz)
                x += esp
        return piezas, factor < 0.8

    # ------------------------------------------------------------ páginas escaneadas
    def _rehacer(self, i, p, tramos):
        from html import escape
        t, out, pos = p.texto, [], p.ini
        for s, e, r in tramos:
            s, e, r = max(s, p.ini), min(e, p.ini + len(t)), r if s >= p.ini else ''
            out += [self.texto[pos:s], r]; pos = e
        nuevo = ''.join(out) + self.texto[pos:p.ini + len(t)]
        w, h = self.doc[i].rect.width, self.doc[i].rect.height
        self.doc.delete_page(i)
        pg = self.doc.new_page(i, width=w, height=h)
        html = ''.join(f'<p style="margin:0 0 5px 0">{escape(x.strip()) or "&nbsp;"}</p>' for x in re.sub(r'\n\s*\n+', '\n', nuevo).split('\n'))
        pg.insert_htmlbox(pymupdf.Rect(56, 60, w - 56, h - 50), f'<div style="font-family:sans-serif;font-size:10.5px">{html}</div>', scale_low=0)


def texto_total(data):
    """Todo el texto del PDF ya guardado, leído de dos maneras, más metadatos, enlaces y notas."""
    out = []
    with pymupdf.open(stream=data, filetype='pdf') as doc:
        for pg in doc:
            out.append(pg.get_text('text', sort=True)); out.append(pg.get_text('text'))
            out += [str(x.get('uri', '')) for x in pg.get_links()] + [str(a.info) for a in pg.annots()]
            if pg.get_image_info():
                out.append('ARCHIVO INCRUSTADO imagen')
        out += [str(v) for k, v in (doc.metadata or {}).items() if v and k != 'format']
        out.append(doc.get_xml_metadata() or '')
        if doc.embfile_count():
            out.append('ARCHIVO INCRUSTADO adjunto')
    return '\n'.join(out)
