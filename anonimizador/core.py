"""Detección de datos personales y sustitución por etiquetas consistentes.

Tres detectores que se complementan:
  * reglas fijas (DNI, NIE, CIF, NAF, CCC, IBAN, teléfonos, CP, calles...)
  * GLiNER2-PII (modelo pequeño especializado en datos personales)
  * un LLM local vía Ollama (por defecto qwen3.5:4b) que entiende el contexto

El Registry asigna a cada entidad una etiqueta ([PERSONA_7], [DNI_3]...) que es la
misma en todos los documentos del caso, y la sustituye en el texto.
"""
import json, logging, os, re, time, unicodedata, urllib.request
from collections import Counter, defaultdict

log = logging.getLogger(__name__)
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
if not OLLAMA_URL.startswith("http"):
    OLLAMA_URL = "http://" + OLLAMA_URL

# ---------------------------------------------------------------- utils
def fold(s):
    """Uppercase + strip accents, length-preserving (1 char -> 1 char)."""
    out = []
    for c in s:
        b = unicodedata.normalize('NFD', c)[0]; u = b.upper()
        out.append(u if len(u) == 1 else b)
    return ''.join(out)

def alnum(s):
    return re.sub(r'[^A-Z0-9]', '', fold(s))

def slug(p, n):
    return re.sub(r'[^A-Za-z0-9]+', '_', p)[:n]

# ---------------------------------------------------------------- regex detector
DNI_LET = "TRWAGMYFPDXBNJZSQVHLCKE"
RULES = [  # (type, pattern, group)  order = priority
    ('CUENTA',  r'\bES\d{2}(?:[ -]?\d{4}){5}\b', 0),
    ('CUENTA',  r'\b\d{4}[ -]\d{4}[ -]\d{2}[ -]\d{10}\b', 0),
    ('EMAIL',   r'[\w.+-]+@[\w-]+\.[\w.]+', 0),
    ('FECHA_NAC', r'(?i)(?:F\.?\s?Nacim\.?|nacimiento)\s*:?\s*(\d{1,2}[ /.-]\d{1,2}[ /.-]\d{2,4})', 1),
    ('NIE',     r'(?<![A-Z0-9])0?[XYZ][ .-]?\d{7}[ .-]{0,2}[A-Z](?![A-Z0-9])', 0),
    ('DNI',     r'(?<![A-Z0-9,.])0?\d{2}\.?\d{3}\.?\d{3}[ -]{0,2}[A-Z](?![A-Z0-9])', 0),
    ('CIF',     r'(?<![A-Z])[ABCDEFGHJNPQRSUVW]-?\d{7}[0-9A-J](?![A-Z0-9])', 0),
    ('ID',      r'(?<![A-Z0-9])[A-Z]{1,3}\d{6,8}(?![A-Z0-9])', 0),               # passports etc.
    ('ID',      r'(?<![A-Z0-9])(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{8,24}(?![A-Z0-9])', 0),  # CSV, refs
    ('ID',      r'\b[A-Z]/\d{2}-\d{6}/\d{2}\b', 0),
    ('ID',      r'(?<![\d.,/])\d{2}[ /]\d{7,10}(?:[ /]\d{2})?(?![\d.,/])', 0),     # NAF / CCC / expediente
    ('ID',      r'(?<![\d.,/])\d{9,22}(?![\d.,])', 0),                           # long numbers
    ('ID',      r'(?<![\d.,/:])\d{5,8} \d{1,3}(?![\d.,/:])', 0),                 # OCR-split numbers (e.g. handwritten NIE)
    ('TEL',     r'(?<![\d.,])(?:\+34 ?|0034 ?)?[6789]\d{1,2}(?: ?\d{2,3}){2,3}(?![\d.,])', 0),
    ('CP',      r'(?<![\d.,/-])(?:0[1-9]|[1-4]\d|5[0-2])\d{3}(?![\d.,/-])', 0),
    ('DIRECCION', r'(?i)(?<![A-Za-z])(?:C/|CL\.?|CALLE|AVDA\.?|AVENIDA|AV\.|PASEO|PLAZA|PZA\.?|CTRA\.?|CT|CARRETERA|URB/|URB\.|URBANIZACI[OÓ]N|PG\\IND\.?|POL[IÍ]GONO|PORTALES|CAMINO|TRAVES[IÍ]A|RONDA)[ .][^\n|]{2,45}?(?=\s{2,}|\(|\||\n|$|\s+CNAE|\s+Tel)', 0),
]
RULES = [(t, re.compile(p), g) for t, p, g in RULES]

def detect_regex(text):
    out = []
    for typ, rx, g in RULES:
        for m in rx.finditer(text):
            s = m.group(g).strip()
            if typ == 'ID' and ' ' in s and re.fullmatch(r'\d+ \d+', s) and not 7 <= len(s) - 1 <= 9:
                continue
            if typ == 'TEL' and len(re.sub(r'\D', '', s)) not in (9, 11):
                continue
            out.append((s, typ))
    return out

# ---------------------------------------------------------------- GLiNER detector
_GL = None
GLINER_MODEL = 'fastino/gliner2-privacy-filter-PII-multi'   # se ejecuta en local (gliner2[local])
GL_LABELS = {'person': 'PERSONA', 'company name': 'EMPRESA', 'street_address': 'DIRECCION',
             'national_id_number': 'ID', 'tax_id': 'ID', 'phone_number': 'TEL',
             'bank_account': 'CUENTA', 'passport_number': 'ID', 'email': 'EMAIL'}

def chunks(text, size, overlap=200):
    i = 0
    while i < len(text):
        j = min(len(text), i + size)
        if j < len(text):
            k = text.rfind('\n', i + size // 2, j)
            j = k if k > 0 else j
        yield text[i:j]
        if j >= len(text): break
        i = max(j - overlap, i + 1)

def llm_view(text):
    """Only lines with letters, deduplicated: the model just needs to SEE each name once."""
    seen, keep = set(), []
    for ln in text.splitlines():
        k = re.sub(r'\s+', ' ', ln).strip()
        if not re.search(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{3}', k) or k in seen:
            continue
        seen.add(k); keep.append(k)
    return "\n".join(keep)

def detect_gliner(text, on_chunk=None):
    global _GL
    if _GL is None:
        from gliner2 import GLiNER2
        _GL = GLiNER2.from_pretrained(GLINER_MODEL)
    out = []
    parts = list(chunks(llm_view(text), 1200, 150))
    for i, ch in enumerate(parts):
        if on_chunk: on_chunk(i, len(parts))
        r = _GL.extract_entities(ch, list(GL_LABELS), threshold=0.4)
        for lab, ents in r.get('entities', {}).items():
            for e in ents:
                s = e['text'] if isinstance(e, dict) else e
                out.append((s.strip(), GL_LABELS.get(lab, 'ID')))
    return out

# ---------------------------------------------------------------- LLM detector (Ollama)
LLM_PROMPT = """Eres un detector de datos personales para anonimizar documentos de la Inspección de Trabajo antes de enviarlos a un servicio externo.
Extrae TODAS las menciones del texto de estos tipos:
- PERSONA: nombre y/o apellidos de cualquier persona física, en cualquier orden o formato ("APELLIDO1 APELLIDO2, NOMBRE", "NOMBRE APELLIDOS"), incluidos trabajadores, administradores, firmantes, notarios, registradores y funcionarios.
- EMPRESA: razón social o nombre comercial de empresas, sociedades, asociaciones o autónomos. NO incluyas organismos públicos (Agencia Tributaria, Seguridad Social, Inspección de Trabajo, Ministerios, Registros, Juzgados, Subdelegación).
- DIRECCION: domicilios, calles con número/piso, urbanizaciones, polígonos, carreteras con km.
- ID: cualquier número o código que identifique a una persona, empresa o expediente: DNI, NIE, NIF, CIF, nº afiliación/NAF/NSS, CCC, pasaporte, IBAN/cuenta, teléfono, email, CSV, nº justificante, referencias y nº de trámite.
Copia cada mención EXACTAMENTE como aparece en el texto (mismas mayúsculas, puntuación y espacios). No incluyas importes, fechas, porcentajes, categorías profesionales, conceptos salariales ni nombres de municipios o provincias sueltos.
Responde SOLO con JSON válido, sin texto adicional, con este formato:
{{"entidades": [{{"texto": "...", "tipo": "PERSONA|EMPRESA|DIRECCION|ID"}}]}}
Si no hay ninguna, devuelve {{"entidades": []}}.

TEXTO:
<<<
{chunk}
>>>"""
LLM_SCHEMA = {"type": "object", "properties": {"entidades": {"type": "array", "items": {"type": "object",
              "properties": {"texto": {"type": "string"}, "tipo": {"type": "string", "enum": ["PERSONA", "EMPRESA", "DIRECCION", "ID"]}},
              "required": ["texto", "tipo"]}}}, "required": ["entidades"]}
LLM_STATS = defaultdict(float)

def parse_json_list(txt):
    txt = re.sub(r'^```(?:json)?|```$', '', txt.strip(), flags=re.M)
    try:
        return json.loads(txt).get("entidades", [])
    except Exception:
        # truncated / slightly broken JSON: salvage objects one by one
        return [{"texto": m.group(1), "tipo": m.group(2)} for m in
                re.finditer(r'"texto"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"tipo"\s*:\s*"(\w+)"', txt)]

def detect_llm(text, model, on_chunk=None):
    out = []
    parts = list(chunks(llm_view(text), 2500, 250))
    for i, ch in enumerate(parts):
        if on_chunk: on_chunk(i, len(parts))
        body = {"model": model, "stream": False, "think": False,
                "messages": [{"role": "user", "content": LLM_PROMPT.format(chunk=ch)}],
                "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 2048}}
        t = time.time()
        try:
            req = urllib.request.Request(OLLAMA_URL + "/api/chat", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            r = json.loads(urllib.request.urlopen(req, timeout=600).read())
            ents = parse_json_list(r["message"]["content"])
            LLM_STATS['in_tok'] += r.get('prompt_eval_count', 0); LLM_STATS['out_tok'] += r.get('eval_count', 0)
        except Exception as e:
            log.warning("LLM error: %s", e); ents = []; LLM_STATS['errors'] += 1
        LLM_STATS['sec'] += time.time() - t; LLM_STATS['calls'] += 1
        fch = fold(ch)
        for e in ents:
            s = str(e.get('texto', '')).strip()
            if len(s) >= 3 and fold(s) in fch:          # drop hallucinations
                out.append((s, e.get('tipo', 'ID')))
    return out

# ---------------------------------------------------------------- registry + replacement
PUBLIC = ['AGENCIA TRIBUTARIA', 'SEGURIDAD SOCIAL', 'INSPECCION', 'MINISTERIO', 'TESORERIA', 'SUBDELEGACION',
          'AYUNTAMIENTO', 'REGISTRO', 'JUZGADO', 'AXESOR', 'EXPERIAN', 'GOBIERNO', 'HACIENDA', 'ORGANISMO']
HONOR = {'DON', 'DONA', 'D', 'DNA', 'DA', 'SR', 'SRA', 'DOÑA', 'NOMBRE', 'TRABAJADOR', 'EMPRESA'}
LEGAL = r'(?:,?\s*(?:S\.?\s?L\.?\s?U?\.?|S\.?\s?A\.?|S\.?\s?C\.?|SOCIEDAD LIMITADA|SOCIEDAD ANONIMA|UNIPERSONAL|SLU|SL|SA|SC))+\s*$'
ID_TYPES = {'DNI', 'NIE', 'CIF', 'ID', 'TEL', 'CUENTA', 'EMAIL', 'CP', 'FECHA_NAC'}
SEP = r'[\s,.\-/]{0,3}'
MESES = {m: i + 1 for i, m in enumerate(['ENERO', 'FEBRERO', 'MARZO', 'ABRIL', 'MAYO', 'JUNIO', 'JULIO', 'AGOSTO',
                                         'SEPTIEMBRE', 'OCTUBRE', 'NOVIEMBRE', 'DICIEMBRE'])}
ROTULOS_DIRECCION = {'DOMICILIO', 'DIRECCION', 'POBLACION', 'LOCALIDAD', 'PROVINCIA', 'MUNICIPIO', 'CODIGO', 'POSTAL', 'CP',
                     'DOMICILIO', 'SOCIAL', 'FISCAL', 'DEL', 'DE', 'TRABAJADOR', 'EMPRESA', 'CENTRO', 'TRABAJO'}
_PALABRAS_PERIODO = {'DE', 'DEL', 'AL', 'A', 'Y', 'HASTA', 'DESDE', 'PERIODO', 'FECHA', 'F', 'ALTA', 'BAJA'}


def es_fecha(surface):
    """True si el texto es solo una fecha o un periodo ("01-03-21", "Del 01 de 03 al 31 de 03 de 2024").

    Una fecha suelta no identifica a nadie y hace falta para revisar el documento (la antigüedad o el
    periodo de una nómina). Las fechas de nacimiento van por su propio tipo, FECHA_NAC, y no pasan por aquí."""
    toks = re.findall(r'[A-Z]+|\d+', fold(surface))
    nums = []
    for t in toks:
        if t.isdigit(): nums.append(t)
        elif t in MESES: nums.append(str(MESES[t]))
        elif t not in _PALABRAS_PERIODO: return False
    if not nums: return False
    # Agrupar en fechas día-mes-año; el año puede faltar en la primera de un periodo ("del 01 de 03 al 31 de 03 de 2024").
    i, fechas = 0, 0
    while i < len(nums):
        if i + 1 >= len(nums): return False
        d, m = nums[i], nums[i + 1]
        if not (len(d) <= 2 and 1 <= int(d) <= 31 and len(m) <= 2 and 1 <= int(m) <= 12): return False
        i += 2
        if i < len(nums) and len(nums[i]) in (2, 4) and (len(nums[i]) == 4 or i + 1 >= len(nums) or int(nums[i]) > 31):
            i += 1
        fechas += 1
    return fechas >= 1 and len(nums) >= 2

class Registry:
    def __init__(self):
        self.ph = {}             # key -> placeholder
        self.cnt = Counter()
        self.surfaces = defaultdict(set)
        self.patterns = []       # (regex-src, placeholder, priority)

    def _new(self, typ, key):
        if key not in self.ph:
            self.cnt[typ] += 1
            self.ph[key] = f"[{typ}_{self.cnt[typ]}]"
        return self.ph[key]

    def add(self, surface, typ):
        f = fold(surface).strip()
        if typ in ID_TYPES or typ not in ('PERSONA', 'EMPRESA', 'DIRECCION'):
            a = alnum(surface)
            if len(a) < 5 or (typ != 'EMAIL' and not re.search(r'\d', a)):   # IDs must contain digits (emails needn't)
                return
            if typ != 'FECHA_NAC' and es_fecha(surface):  # una fecha o un periodo no es un identificador
                return
            if typ in ('DNI',) and len(a) == 10 and a[0] == '0': a = a[1:]
            if typ in ('NIE',) and a[0] == '0': a = a[1:]
            t = {'ID': 'ID', 'TEL': 'TEL', 'CP': 'CP'}.get(typ, typ)
            ph = self._new(t if t in ID_TYPES else 'ID', 'ID:' + a)
            self.surfaces[ph].add(surface)
            if typ == 'EMAIL':                           # '@' no es un separador: buscar el email tal cual
                src = r'(?<![\w.+-])' + re.escape(fold(surface).strip()) + r'(?![\w-])'
            else:
                src = r'(?<![A-Z0-9])0?' + SEP.join(re.escape(c) for c in a) + r'(?![A-Z0-9])'
            self.patterns.append((src, ph, len(a)))
            return
        if typ == 'PERSONA':
            toks = [t for t in re.findall(r'[A-Z]+', f) if t not in HONOR]
            if sum(len(t) >= 3 for t in toks) < 2 or any(p in f for p in PUBLIC):
                return
            ph = self._new('PERSONA', 'P:' + ' '.join(sorted(toks)))
            self.surfaces[ph].add(surface)
            for r in range(len(toks)):                  # all rotations: "APELLIDOS, NOMBRE" <-> "NOMBRE APELLIDOS"
                rot = toks[r:] + toks[:r]
                self.patterns.append((r'\b' + r'[\s,.]+'.join(rot) + r'\b', ph, 100 + len(rot)))
            for i in range(len(toks) - 1):              # residual pairs (e.g. surnames alone)
                pair = toks[i:i + 2]
                if all(len(x) >= 3 for x in pair):
                    self.patterns.append((r'\b' + r'[\s,.]+'.join(pair) + r'\b', ph, 50))
            return
        if typ == 'EMPRESA':
            if any(p in f for p in PUBLIC) or re.match(r'\s*\d', surface): return
            an = alnum(surface)
            if sum(c.isdigit() for c in an) > 0.5 * len(an): return   # mayoría de cifras: una cuenta o un número, no una empresa
            has_legal = bool(re.search(LEGAL, f))
            words = surface.split(); lower = sum(c.islower() for c in surface); letters = sum(c.isalpha() for c in surface)
            if not has_legal and len(words) >= 2 and lower > 0.5 * letters: return   # sentence-case text = activity/description, not a firm
            core = re.sub(LEGAL, '', f).strip(' ,.')
            core = re.sub(r'^(EMPRESA|RAZON SOCIAL)\s+', '', core)
            if len(re.sub(r'\W', '', core)) < (3 if has_legal else 5): return
            ph = self._new('EMPRESA', 'E:' + re.sub(r'\W+', ' ', core))
            self.surfaces[ph].add(surface)
            toks = re.findall(r'[A-Z0-9]+', core)
            self.patterns.append((r'\b' + r'[\s,.\-]+'.join(toks) + r'\b', ph, 90 + len(toks)))
            return
        if typ == 'DIRECCION':
            toks = re.findall(r'[A-Z0-9]+', f)
            if len(''.join(toks)) < 6 or all(t in ROTULOS_DIRECCION for t in toks): return   # un rótulo de casilla, no una dirección
            ph = self._new('DIRECCION', 'D:' + ' '.join(toks))
            self.surfaces[ph].add(surface)
            self.patterns.append((r'(?<![A-Z0-9])' + r'[^A-Z0-9\n]{1,4}'.join(toks) + r'(?![A-Z0-9])', ph, 80 + len(toks)))

    def compile(self):
        seen = {}
        for src, ph, pri in self.patterns:
            if src not in seen or seen[src][1] < pri: seen[src] = (ph, pri)
        self.compiled = [(re.compile(src), ph, pri) for src, (ph, pri) in seen.items()]

    def spans(self, text):
        """Tramos a sustituir: [(inicio, fin, etiqueta)], sin solapes.

        fold() conserva la longitud, así que las posiciones valen para el texto original: es lo que
        permite llevar cada sustitución a su sitio en el PDF (copia_pdf.py)."""
        f = fold(text); found = []
        for rx, ph, pri in self.compiled:
            for m in rx.finditer(f):
                if m.end() > m.start():
                    found.append((m.start(), m.end(), ph, pri))
        found.sort(key=lambda x: (x[0], -(x[1] - x[0]), -x[3]))
        out, pos = [], 0
        for s, e, ph, _ in found:
            if s < pos: continue
            out.append((s, e, ph)); pos = e
        return out

    def apply(self, text):
        out, pos = [], 0
        for s, e, ph in self.spans(text):
            out.append(text[pos:s]); out.append(ph); pos = e
        out.append(text[pos:])
        return ''.join(out)

