"""Lectura de documentos: capa de texto del PDF, celdas de Excel, Word, y OCR para escaneos y fotos."""
import base64, json, os, re, urllib.request
from dataclasses import dataclass

from .core import OLLAMA_URL

PDF = {'.pdf'}
EXCEL = {'.xlsx', '.xlsm'}
WORD = {'.docx', '.doc'}
TEXT = {'.txt', '.csv', '.md'}
IMAGE = {'.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp'}
SUPPORTED = PDF | EXCEL | WORD | TEXT | IMAGE

MIN_TEXT_CHARS = 50       # una página PDF con menos texto se trata como escaneo
OCR_DPI = 200
MAX_IMAGE_SIDE = 2200     # las fotos del móvil se reducen a este tamaño antes del OCR


@dataclass
class Page:
    text: str | None = None      # texto ya disponible
    image: bytes | None = None   # PNG pendiente de OCR
    label: str = ''


def ext(path):
    return os.path.splitext(path)[1].lower()


_ENTRE_RAYAS = re.compile(r'_*(?:[^\s_]{1,2}_+){2,}[^\s_]{0,2}_*')


def quitar_rayas(text):
    """Valores escritos encima de la raya de un formulario: el PDF los da mezclados con la raya
    ("____1__._3_5_3_,__6_0_"). Se quita la raya para que quede "1.353,60" y se pueda leer y buscar."""
    return _ENTRE_RAYAS.sub(lambda m: m.group().replace('_', ''), text)


def _png_from_pixmap_source(page, dpi=None):
    import pymupdf
    if dpi:
        pix = page.get_pixmap(dpi=dpi)
    else:
        r = page.rect
        zoom = min(1.0, MAX_IMAGE_SIDE / max(r.width, r.height)) if max(r.width, r.height) else 1.0
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
    return pix.tobytes('png')


def load_pages(path):
    """Devuelve la lista de páginas de un archivo. Las que necesitan OCR llevan `image`."""
    e = ext(path)
    if e in PDF:
        import pymupdf
        pages = []
        with pymupdf.open(path) as doc:
            for i, pg in enumerate(doc):
                t = quitar_rayas(pg.get_text(sort=True))
                if len(t.strip()) >= MIN_TEXT_CHARS:
                    pages.append(Page(text=t, label=f'página {i + 1}'))
                else:
                    pages.append(Page(image=_png_from_pixmap_source(pg, OCR_DPI), label=f'página {i + 1}'))
        return pages
    if e in EXCEL:
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        pages = []
        for ws in wb.worksheets:
            rows = []
            for r in ws.iter_rows(values_only=True):
                if any(c is not None for c in r):
                    rows.append('\t'.join('' if c is None else str(c) for c in r))
            pages.append(Page(text='\n'.join(rows), label=f'hoja {ws.title}'))
        wb.close()
        return pages
    if e in WORD:
        import docx
        if e == '.doc':
            from .word import a_docx
            path, _ = a_docx(path)
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs]
        for tb in d.tables:
            for row in tb.rows:
                parts.append('\t'.join(c.text for c in row.cells))
        return [Page(text='\n'.join(parts), label='documento')]
    if e in TEXT:
        with open(path, encoding='utf-8', errors='replace') as f:
            return [Page(text=f.read(), label='texto')]
    if e in IMAGE:
        import pymupdf
        with pymupdf.open(path) as doc:
            return [Page(image=_png_from_pixmap_source(doc[0]), label='imagen')]
    raise ValueError(f'Formato no soportado: {e}')


# ---------------------------------------------------------------- OCR con un modelo de visión en Ollama
PROMPT_GENERIC = ("Transcribe ALL the text in this scanned document image, exactly as written, in its original "
                  "language (Spanish). Include printed text, form field values, table contents (as Markdown tables) "
                  "and any handwritten notes. Do not summarize, translate or add comments. Output only the transcription.")


def ocr_image(png, model, timeout=900):
    """Transcribe una imagen. Devuelve '' si el modelo no devuelve nada (hay que avisar para revisar)."""
    prompt = "Text Recognition:" if model.startswith("glm-ocr") else PROMPT_GENERIC
    body = {"model": model, "stream": False, "think": False,
            "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(png).decode()]}],
            "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 4096}}
    req = urllib.request.Request(OLLAMA_URL + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    r = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    return (r.get("message") or {}).get("content", "").strip()


# ---------------------------------------------------------------- estado de Ollama
def ollama_models(timeout=3):
    """Lista de modelos instalados, o None si Ollama no está en marcha."""
    try:
        r = json.loads(urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=timeout).read())
    except Exception:
        return None
    return [m["name"] for m in r.get("models", [])]


def has_model(installed, name):
    if installed is None:
        return False
    full = name if ':' in name else name + ':latest'
    return full in installed or name in installed
