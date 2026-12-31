"""Proceso completo de un caso: leer -> OCR -> detectar -> etiquetar -> guardar -> revisar."""
import json, os, re, shutil, threading, time
from dataclasses import dataclass, field, asdict

from . import core, copia_pdf, informes
from .extract import load_pages, ocr_image, ext, SUPPORTED

# Pesos aproximados (segundos en un portátil normal) para que la barra de progreso avance a ritmo real.
W_OCR_PAGE = 35.0
W_LLM_CHUNK = 6.0
W_GLINER_CHUNK = 0.4
W_DOC = 0.2


@dataclass
class Settings:
    ocr_model: str = 'qwen3.5:9b'
    llm_model: str = 'qwen3.5:4b'
    use_gliner: bool = True
    use_llm: bool = True
    modo: str = 'empresa'       # 'empresa': documentación de la empresa; 'informes': informes y actas de la Inspección
    copia_pdf: bool = True      # además del .txt, una copia del PDF con el mismo aspecto (copia_pdf.py)


@dataclass
class DocResult:
    original: str           # nombre original (privado, puede contener datos personales)
    name: str               # nombre anonimizado: documento_01.txt
    pages: int
    ocr_pages: int
    chars: int
    copia: str | None = None   # documento_NN.pdf / .docx si se ha creado la copia con el formato original


@dataclass
class Result:
    out_dir: str
    docs: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    placeholders: dict = field(default_factory=dict)
    seconds: float = 0.0

    def to_dict(self):
        d = asdict(self)
        return d


class Progress:
    """Barra de progreso ponderada por segundos esperados.

    Cada paso (página de OCR, trozo para la IA...) tiene un peso en segundos. Mientras un paso está en
    marcha, la barra avanza sola hasta el 90 % de su peso, para que nunca parezca colgada.
    """

    def __init__(self, cb):
        self.cb, self.total, self.done, self.last, self.msg, self.unit = cb, 1.0, 0.0, 0.0, '', None
        self._stop = threading.Event()
        if cb:
            threading.Thread(target=self._tick, daemon=True).start()

    def step(self, weight, msg):
        """Empieza un paso nuevo (y da por terminado el anterior)."""
        self.finish()
        self.unit, self.msg = (time.time(), weight), msg
        self._emit()

    def note(self, msg):
        self.msg = msg
        self._emit()

    def finish(self):
        if self.unit:
            self.done += self.unit[1]
            self.unit = None

    def fraction(self):
        cur = self.done + (min(0.9 * self.unit[1], time.time() - self.unit[0]) if self.unit else 0.0)
        return min(0.99, cur / self.total) if self.total else 0.0

    def _emit(self):
        if self.cb:
            self.last = max(self.last, self.fraction())
            self.cb(self.last, self.msg)

    def _tick(self):
        while not self._stop.wait(1.0):
            self._emit()

    def close(self):
        self.finish()
        self._stop.set()


_SPACES = str.maketrans({'\xa0': ' ', '\u2007': ' ', '\u202f': ' ', '\u2009': ' ', '\t': '\t'})


def normalize(text):
    """PyMuPDF rellena las tablas con espacios de no separación: las reglas esperan espacios normales."""
    return (text or '').translate(_SPACES)


def _n_chunks(text, size, overlap):
    return len(list(core.chunks(core.llm_view(text), size, overlap))) if text.strip() else 0


def anonimizar(paths, out_dir, settings=None, progress=None, names=None):
    """Anonimiza una lista de archivos de un mismo caso.

    Escribe en out_dir:
      salida/documento_NN.txt     texto anonimizado de cada archivo
      salida/documento_NN.pdf     copia de cada PDF con el mismo aspecto, ya anonimizada y comprobada
      salida/caso_completo.txt    todos juntos, para pegar en Claude
      salida/REVISAR.txt          avisos para revisar antes de enviar
      privado/tabla_etiquetas.json  [PERSONA_7] -> nombres reales (¡no compartir!)
      privado/archivos.json       documento_NN -> nombre original
    """
    p = Progress(progress)
    try:
        correr = _run_informes if settings and settings.modo == 'informes' else _run
        return correr(paths, out_dir, settings or Settings(), progress, names, p)
    finally:
        p.close()


def _run(paths, out_dir, s, progress, names, p):
    t0 = time.time()
    names = dict(zip(paths, names)) if names else {}
    paths = [x for x in paths if ext(x) in SUPPORTED]
    if not paths:
        raise ValueError('No hay archivos compatibles (PDF, Excel, Word, imágenes o texto).')
    salida, privado = os.path.join(out_dir, 'salida'), os.path.join(out_dir, 'privado')
    os.makedirs(salida, exist_ok=True); os.makedirs(privado, exist_ok=True)
    res = Result(out_dir=out_dir)

    # 1. leer todo
    loaded = []
    for i, path in enumerate(paths):
        p.note(f'Leyendo {i + 1} de {len(paths)}')
        try:
            loaded.append((path, load_pages(path)))
        except Exception as e:
            res.warnings.append(f'documento_{i + 1:02d}: no se pudo leer ({type(e).__name__}). Revísalo a mano.')
            loaded.append((path, []))

    n_ocr = sum(1 for _, pages in loaded for pg in pages if pg.image is not None)
    est_text = sum(_n_chunks(pg.text, 2500, 250) for _, pages in loaded for pg in pages if pg.text)
    p.total = (n_ocr * W_OCR_PAGE + len(paths) * W_DOC
               + (est_text + n_ocr) * (W_LLM_CHUNK * s.use_llm + W_GLINER_CHUNK * s.use_gliner)) or 1.0

    # 2. OCR de las páginas escaneadas
    texts, k = [], 0
    for di, (path, pages) in enumerate(loaded):
        parts = []
        for pg in pages:
            if pg.image is not None:
                k += 1
                p.step(W_OCR_PAGE, f'Leyendo escaneos y fotos: página {k} de {n_ocr}')
                try:
                    t = ocr_image(pg.image, s.ocr_model)
                except Exception as e:
                    t = ''
                    res.warnings.append(f'documento_{di + 1:02d}, {pg.label}: error al leer la imagen ({type(e).__name__}).')
                if not t:
                    res.warnings.append(f'documento_{di + 1:02d}, {pg.label}: la lectura salió vacía. '
                                        'Ese contenido NO está en el resultado; revísalo a mano.')
                    t = '[PÁGINA SIN LEER]'
                pg.text = t
            parts.append(f'--- {pg.label} ---\n{normalize(pg.text)}')
        texts.append('\n'.join(parts))
    p.finish()
    # re-estimar ahora que conocemos el texto real de los escaneos
    real = sum(_n_chunks(t, 2500, 250) for t in texts)
    p.total = p.done + len(paths) * W_DOC + real * (W_LLM_CHUNK * s.use_llm + W_GLINER_CHUNK * s.use_gliner) or 1.0

    # 3. detectar datos personales en todo el caso (registro común = mismas etiquetas en todos los documentos)
    reg = core.Registry()
    for di, text in enumerate(texts):
        tag = f'documento {di + 1} de {len(texts)}'
        p.step(W_DOC, f'Buscando datos personales: {tag}')
        ents = core.detect_regex(text)
        if s.use_gliner:
            def gl_cb(i, n, tag=tag):
                p.step(W_GLINER_CHUNK, f'Buscando nombres (GLiNER): {tag}')
            ents += core.detect_gliner(text, on_chunk=gl_cb)
        if s.use_llm:
            def llm_cb(i, n, tag=tag):
                p.step(W_LLM_CHUNK, f'Buscando nombres con IA: {tag}, parte {i + 1} de {n}')
            errs = core.LLM_STATS['errors']
            ents += core.detect_llm(text, s.llm_model, on_chunk=llm_cb)
            if core.LLM_STATS['errors'] > errs:
                res.warnings.append(f'documento_{di + 1:02d}: el modelo de IA falló en alguna parte; '
                                    'puede haber nombres sin quitar. Revísalo.')
        for surface, typ in ents:
            reg.add(surface, typ)
    reg.compile()

    # 4. sustituir y guardar
    p.step(0.0, 'Guardando resultado')
    combined, files_map = [], {}
    for di, ((path, pages), text) in enumerate(zip(loaded, texts)):
        name = f'documento_{di + 1:02d}.txt'
        out = reg.apply(text)
        with open(os.path.join(salida, name), 'w', encoding='utf-8') as f:
            f.write(out)
        combined.append(f'===== {name} =====\n{out}')
        original = names.get(path, os.path.basename(path))
        files_map[name] = original
        res.docs.append(DocResult(original=original, name=name, pages=len(pages),
                                  ocr_pages=sum(1 for pg in pages if pg.image is not None), chars=len(out)))
        res.warnings += [f'{name}: {w}' for w in check_output(out, reg)]
        if s.copia_pdf and ext(path) == '.pdf' and pages:
            res.docs[-1].copia = _copia_pdf(path, pages, reg, name, salida, res.warnings)
    with open(os.path.join(salida, 'caso_completo.txt'), 'w', encoding='utf-8') as f:
        f.write('\n\n'.join(combined))
    mapping = {ph: sorted(v) for ph, v in reg.surfaces.items()}
    with open(os.path.join(privado, 'tabla_etiquetas.json'), 'w', encoding='utf-8') as f:
        json.dump(mapping, f, ensure_ascii=False, indent=1)
    with open(os.path.join(privado, 'archivos.json'), 'w', encoding='utf-8') as f:
        json.dump(files_map, f, ensure_ascii=False, indent=1)
    with open(os.path.join(salida, 'REVISAR.txt'), 'w', encoding='utf-8') as f:
        f.write(REVIEW_HEADER + ('\n'.join(f'- {w}' for w in res.warnings) or '- Sin avisos automáticos.') + '\n')
    res.placeholders = dict(reg.cnt)
    res.seconds = round(time.time() - t0, 1)
    if progress:
        progress(1.0, 'Terminado')
    return res


def _copia_pdf(path, pages, reg, name, salida, warnings):
    """Crea documento_NN.pdf. Solo se guarda en salida/ si pasa la comprobación final."""
    pdf = name[:-4] + '.pdf'
    try:
        c = copia_pdf.crear_copia(path, reg, name, {i for i, pg in enumerate(pages) if pg.image is not None})
    except Exception as e:
        c = copia_pdf.Copia(motivo=f'error al crearla ({type(e).__name__})')
    if c.data is None:
        warnings.append(f'{pdf}: NO se ha creado la copia en PDF ({c.motivo}). El texto anonimizado sí está en {name}.')
        return None
    with open(os.path.join(salida, pdf), 'wb') as f:
        f.write(c.data)
    warnings.extend(f'{pdf}: {w}' for w in c.avisos)
    return pdf


REVIEW_HEADER = """Revisa el texto antes de enviarlo a cualquier IA externa.
La herramienta quita nombres, DNI/NIE, NAF, CCC, CIF, cuentas, teléfonos, calles y códigos postales,
pero NO siempre los pueblos, nacionalidades ni datos sensibles que no son nombres
(violencia de género, asilo, salud...). Junto con un pueblo pequeño y unas fechas pueden identificar a alguien.

Los PDF tienen además una copia (documento_NN.pdf) con el mismo aspecto que el original: lo que se ha quitado
sale sobre fondo amarillo con su etiqueta. Compárala con el original: lo que no esté en amarillo sigue ahí.

Avisos automáticos:
"""

_LEFT = re.compile(r'\[(?:PERSONA|EMPRESA|DIRECCION|DNI|NIE|CIF|ID|TEL|CUENTA|EMAIL|CP|FECHA_NAC)_\d+\]')


def check_output(out, reg):
    """Comprobación final: ¿queda algo con pinta de identificador que no se haya sustituido?"""
    warns = []
    plain = _LEFT.sub(' ', out)
    seen = set()
    for s, typ in core.detect_regex(plain):
        if typ in ('DNI', 'NIE', 'CIF', 'CUENTA', 'EMAIL') and s not in seen:
            seen.add(s)
            masked = s[:2] + '*' * max(0, len(s) - 2)
            warns.append(f'posible {typ} sin quitar (empieza por "{masked}"); búscalo y bórralo a mano')
    return warns[:30]


# ================================================================ informes y actas de la Inspección
AVISO_NO_INFORME = ('no parece un informe ni un acta de la Inspección, así que NO se ha anonimizado con estas reglas. '
                    'Si es documentación de la empresa (nóminas, Hacienda, informes mercantiles...), usa la otra opción')


def _abrir_informe(path, s, p, avisar):
    """Devuelve el documento abierto (Word o InformePDF), con .texto, .borrados y .aplicar()."""
    from .informe_pdf import InformePDF
    from .word import Word, a_docx
    if ext(path) == '.doc':
        nuevo, aviso = a_docx(path)
        if aviso:
            avisar(aviso)
        try:
            return Word(nuevo)
        finally:
            shutil.rmtree(os.path.dirname(nuevo), ignore_errors=True)
    if ext(path) == '.docx':
        return Word(path)
    ocr = {}
    paginas = load_pages(path)
    escaneadas = [i for i, pg in enumerate(paginas) if pg.image is not None]
    for k, i in enumerate(escaneadas):
        # una página casi vacía (solo la firma) no es un escaneo: solo se lee con OCR si tiene una imagen grande
        if not _tiene_escaneo(path, i):
            continue
        p.step(W_OCR_PAGE, f'Leyendo escaneos: página {k + 1} de {len(escaneadas)}')
        try:
            t = ocr_image(paginas[i].image, s.ocr_model)
        except Exception:
            t = ''
        if not t:
            avisar(f'página {i + 1}: no se ha podido leer el escaneo. NO TERMINADO: ese contenido falta en el resultado', True)
        ocr[i] = normalize(t) or '[PÁGINA SIN LEER]'
    return InformePDF(path, ocr)


def _tiene_escaneo(path, i):
    import pymupdf
    with pymupdf.open(path) as d:
        pg = d[i]
        return any(abs(pymupdf.Rect(im['bbox']) & pg.rect) > 0.4 * abs(pg.rect) for im in pg.get_image_info())


def _run_informes(paths, out_dir, s, progress, names, p):
    from . import tabla
    from .informe_pdf import InformePDF, texto_total as total_pdf
    from .word import texto_total as total_word
    t0 = time.time()
    names = dict(zip(paths, names)) if names else {}
    paths = [x for x in paths if ext(x) in SUPPORTED]
    if not paths:
        raise ValueError('No hay archivos compatibles (Word o PDF).')
    salida, privado = os.path.join(out_dir, 'salida'), os.path.join(out_dir, 'privado')
    os.makedirs(salida, exist_ok=True); os.makedirs(privado, exist_ok=True)
    res, abiertos, files_map, pendiente = Result(out_dir=out_dir), [], {}, False

    p.total = len(paths) * 20.0
    for i, path in enumerate(paths):
        base = f'documento_{i + 1:02d}'
        files_map[base + '.txt'] = names.get(path, os.path.basename(path))
        p.note(f'Leyendo {i + 1} de {len(paths)}')
        graves = []

        def avisar(t, grave=False, base=base, graves=graves):
            res.warnings.append(f'{base}: {t}'); graves.append(grave)
        if ext(path) not in ('.pdf', '.doc', '.docx'):
            avisar('las reglas de informes y actas solo se aplican a Word y PDF; este archivo NO se ha anonimizado')
            continue
        try:
            doc = _abrir_informe(path, s, p, avisar)
        except Exception as e:
            motivo = str(e) if isinstance(e, (RuntimeError, ValueError)) else type(e).__name__
            avisar(f'NO se ha podido leer ({motivo})')
            continue
        pendiente |= any(graves)
        if not informes.es_informe(doc.texto):
            avisar(AVISO_NO_INFORME)
            continue
        abiertos.append((base, path, doc))
    p.finish()
    if abiertos:
        caso = informes.Caso([d.texto for _, _, d in abiertos], [getattr(d, 'borrados', []) for _, _, d in abiertos])
        n = sum(_n_chunks(t, 2500, 250) for t in caso.vistos)
        p.total = p.done + n * (W_LLM_CHUNK * s.use_llm + W_GLINER_CHUNK * s.use_gliner) + 10.0

        def prog(paso, di, i, n):
            p.step(W_LLM_CHUNK if paso == 'llm' else W_GLINER_CHUNK,
                   f'Buscando nombres: documento {di + 1} de {len(abiertos)}, parte {i + 1} de {n}')
        modelo = s.llm_model if s.use_llm else None
        caso.detectar(llm=modelo, gliner=s.use_gliner, progreso=prog)
        p.step(10.0, 'Asignando etiquetas')
        caso.resolver(modelo)
        pendiente |= bool(caso.sin_quitar)
        combinado = []
        for (base, path, doc), texto, tramos in zip(abiertos, caso.textos, caso.tramos):
            r = DocResult(original=files_map[base + '.txt'], name=base + '.txt', pages=len(getattr(doc, 'paginas', [1])),
                          ocr_pages=sum(1 for x in getattr(doc, 'paginas', []) if x.reconstruir), chars=0)
            limpio = re.sub(r'\n[ \t]*(?:\n[ \t]*)+', '\n\n', informes.aplicar(texto, tramos)).strip() + '\n'
            try:
                if isinstance(doc, InformePDF):
                    data, avisos = doc.aplicar(tramos); fin, total = '.pdf', total_pdf
                else:
                    doc.aplicar(tramos); data, fin, total = doc.guardar(), '.docx', total_word
                    avisos = ['se han quitado imágenes del cuerpo del documento: pueden llevar datos que la herramienta no lee'] if doc.imagenes else []
                seguros, dudas = caso.restos(total(data))
            except Exception as e:
                data, avisos, seguros, dudas = None, [], [f'error al crearlo ({type(e).__name__})'], []
            seguros_txt, dudas_txt = caso.restos(limpio)
            res.warnings += [f'{base}: {a}' for a in avisos]
            for d in dict.fromkeys(dudas + dudas_txt):
                res.warnings.append(f'{base}: NO TERMINADO, {d}. Búscalo y quítalo a mano'); pendiente = True
            if seguros:
                res.warnings.append(f'{base}{fin if data else ""}: NO se entrega el documento con formato ({"; ".join(seguros[:5])})'); pendiente = True
            else:
                r.copia = base + fin
                with open(os.path.join(salida, r.copia), 'wb') as f:
                    f.write(data)
            if seguros_txt:
                res.warnings.append(f'{base}.txt: NO se entrega el texto ({"; ".join(seguros_txt[:5])})'); pendiente = True
            else:
                r.chars = len(limpio)
                with open(os.path.join(salida, r.name), 'w', encoding='utf-8') as f:
                    f.write(limpio)
                combinado.append(f'===== {r.name} =====\n{limpio}')
            res.docs.append(r)
        res.warnings += [f'{e + ": " if e else ""}{a}' + (f' [{w}]' if w else '') for e, a, w in caso.avisos]
        with open(os.path.join(salida, 'caso_completo.txt'), 'w', encoding='utf-8') as f:
            f.write('\n\n'.join(combinado))
        tabla.guardar(os.path.join(privado, TABLA_XLSX), caso)
        mapping = {f.etiqueta: [f.equivalencia] for f in caso.filas}
        res.placeholders = {}
        for f in caso.filas:
            res.placeholders[f.tipo] = res.placeholders.get(f.tipo, 0) + 1
    else:
        mapping = {}
    for nombre, d in (('tabla_etiquetas.json', mapping), ('archivos.json', files_map)):
        with open(os.path.join(privado, nombre), 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    cab = CABECERA_INFORMES + ('ATENCIÓN: hay algo que no se ha podido quitar o leer. El trabajo NO está terminado.\n\n' if pendiente else '')
    with open(os.path.join(salida, 'REVISAR.txt'), 'w', encoding='utf-8') as f:
        f.write(cab + 'Avisos:\n' + ('\n'.join(f'- {w}' for w in res.warnings) or '- Sin avisos automáticos.') + '\n')
    res.seconds = round(time.time() - t0, 1)
    if progress:
        progress(1.0, 'Terminado')
    return res


TABLA_XLSX = 'TABLA_EQUIVALENCIAS.xlsx'
CABECERA_INFORMES = """Revisa el documento antes de compartirlo. La tabla de equivalencias contiene los datos reales: guárdala aparte.
Busca "COMPROBAR" y "DATO SIN TITULAR" en el documento: son dudas que tiene que resolver una persona.

"""
