"""Aplicación local: arrastrar documentos, ver el progreso, revisar y copiar el resultado.

Solo escucha en 127.0.0.1: nada sale del ordenador.
"""
import io, json, os, shutil, subprocess, sys, tempfile, threading, time, webbrowser, zipfile

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from .extract import SUPPORTED, ext, ollama_models, has_model
from .pipeline import Settings, anonimizar, TABLA_XLSX
from .restore import restore
from .casos import CASES, new_case_dir, list_cases

HOST, PORT = '127.0.0.1', int(os.environ.get('ANONIMIZADOR_PORT', '8765'))
STATIC = os.path.join(os.path.dirname(__file__), 'static')
MODELS = {'ocr': 'qwen3.5:9b', 'ocr_rapido': 'glm-ocr', 'llm': 'qwen3.5:4b'}

app = Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 ** 3
JOBS = {}
RUN_LOCK = threading.Lock()   # un caso cada vez: los modelos ocupan mucha memoria


def _case_dir(cid):
    if not cid or '/' in cid or '\\' in cid or cid.startswith('.'):
        abort(404)
    d = os.path.join(CASES, cid)
    if not os.path.isdir(d):
        abort(404)
    return d


def _case_info(cid):
    d = os.path.join(CASES, cid)
    info = {'id': cid}
    try:
        with open(os.path.join(d, 'privado', 'archivos.json'), encoding='utf-8') as f:
            info['archivos'] = json.load(f)
    except Exception:
        info['archivos'] = {}
    return info


@app.get('/')
def index():
    return send_from_directory(STATIC, 'index.html')


@app.get('/api/estado')
def estado():
    inst = ollama_models()
    try:
        import gliner2  # noqa: F401
        gl = True
    except Exception:
        gl = False
    return jsonify({'ollama': inst is not None, 'gliner': gl,
                    'modelos': {m: has_model(inst, m) for m in set(MODELS.values())},
                    'casos': CASES})


@app.get('/api/casos')
def listar():
    return jsonify([_case_info(c) for c in list_cases()[:50]])


@app.post('/api/casos')
def crear():
    files = [f for f in request.files.getlist('archivos') if f.filename]
    if not files:
        return jsonify({'error': 'No has añadido ningún archivo.'}), 400
    bad = [f.filename for f in files if ext(f.filename) not in SUPPORTED]
    if bad:
        return jsonify({'error': 'Formato no soportado: ' + ', '.join(bad)}), 400
    cid, out = new_case_dir()
    tmp = tempfile.mkdtemp(prefix='anon_')
    paths, names = [], []
    for i, f in enumerate(files):
        p = os.path.join(tmp, f'{i:03d}{ext(f.filename)}')
        f.save(p)
        paths.append(p); names.append(os.path.basename(f.filename))
    rapido = request.form.get('ocr_rapido') == '1'
    s = Settings(ocr_model=MODELS['ocr_rapido' if rapido else 'ocr'], llm_model=MODELS['llm'],
                 modo='empresa' if request.form.get('modo') == 'empresa' else 'informes',
                 use_gliner=True, use_llm=request.form.get('sin_ia') != '1')
    job = {'state': 'queued', 'progress': 0.0, 'message': 'En cola', 'start': None, 'eta': None}
    JOBS[cid] = job

    def run():
        with RUN_LOCK:
            job.update(state='running', start=time.time(), message='Empezando')

            def cb(frac, msg):
                el = time.time() - job['start']
                job.update(progress=frac, message=msg,
                           eta=round(el / frac * (1 - frac)) if frac > 0.03 else None)
            try:
                r = anonimizar(paths, out, s, cb, names=names)
                job.update(state='done', progress=1.0, message='Terminado', eta=0, result=r.to_dict())
            except Exception as e:
                job.update(state='error', message=str(e))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    threading.Thread(target=run, daemon=True).start()
    return jsonify({'id': cid})


@app.get('/api/casos/<cid>')
def ver(cid):
    job = JOBS.get(cid)
    if job is None:
        d = _case_dir(cid)
        job = {'state': 'done', 'progress': 1.0, 'message': 'Terminado'}
        info = _case_info(cid)
        hay = set(os.listdir(os.path.join(d, 'salida'))) if os.path.isdir(os.path.join(d, 'salida')) else set()
        job['result'] = {'docs': [{'name': k, 'original': v,
                                   'copia': next((k[:-4] + e for e in ('.pdf', '.docx') if k[:-4] + e in hay), None)}
                                  for k, v in info['archivos'].items() if k in hay or k[:-4] + '.pdf' in hay or k[:-4] + '.docx' in hay], 'warnings': []}
    out = {k: v for k, v in job.items() if k != 'start'}
    if job.get('state') == 'done':
        out['tabla'] = os.path.isfile(os.path.join(CASES, cid, 'privado', TABLA_XLSX))
        try:
            with open(os.path.join(CASES, cid, 'salida', 'REVISAR.txt'), encoding='utf-8') as f:
                out['revisar'] = f.read()
        except Exception:
            pass
    return jsonify(out)


@app.get('/api/casos/<cid>/texto/<name>')
def texto(cid, name):
    d = os.path.join(_case_dir(cid), 'salida')
    if name not in os.listdir(d):
        abort(404)
    with open(os.path.join(d, name), encoding='utf-8') as f:
        return f.read(), 200, {'Content-Type': 'text/plain; charset=utf-8'}


@app.get('/api/casos/<cid>/archivo/<name>')
def archivo(cid, name):
    """Copias anonimizadas en PDF o Word (solo de la carpeta salida)."""
    d = os.path.join(_case_dir(cid), 'salida')
    if not name.endswith(('.pdf', '.docx')) or name not in os.listdir(d):
        abort(404)
    if name.endswith('.docx'):
        return send_from_directory(d, name, as_attachment=True)
    return send_from_directory(d, name, mimetype='application/pdf')


@app.get('/api/casos/<cid>/tabla')
def tabla_excel(cid):
    """Tabla de equivalencias: datos REALES. Va aparte del ZIP a propósito."""
    d = os.path.join(_case_dir(cid), 'privado')
    if not os.path.isfile(os.path.join(d, TABLA_XLSX)):
        abort(404)
    return send_from_directory(d, TABLA_XLSX, as_attachment=True)


@app.get('/api/casos/<cid>/zip')
def descargar(cid):
    d = os.path.join(_case_dir(cid), 'salida')   # solo la salida anonimizada, nunca la carpeta privada
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in sorted(os.listdir(d)):
            z.write(os.path.join(d, f), f)
    buf.seek(0)
    return send_file(buf, mimetype='application/zip', as_attachment=True, download_name=f'anonimizado_{cid}.zip')


@app.post('/api/casos/<cid>/restaurar')
def restaurar(cid):
    with open(os.path.join(_case_dir(cid), 'privado', 'tabla_etiquetas.json'), encoding='utf-8') as f:
        mapping = json.load(f)
    return jsonify({'texto': restore((request.get_json(silent=True) or {}).get('texto', ''), mapping)})


@app.post('/api/casos/<cid>/abrir')
def abrir(cid):
    d = _case_dir(cid)
    if sys.platform.startswith('win'):
        os.startfile(d)  # noqa
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', d])
    else:
        subprocess.Popen(['xdg-open', d])
    return jsonify({'ok': True})


def main():
    os.environ.setdefault('HF_HUB_OFFLINE', '1')   # nada de descargas mientras se usa: todo queda en local
    os.makedirs(CASES, exist_ok=True)
    url = f'http://{HOST}:{PORT}/'
    import socket
    with socket.socket() as sck:
        if sck.connect_ex((HOST, PORT)) == 0:    # ya está abierta: solo abrir el navegador
            webbrowser.open(url)
            return
    if not os.environ.get('ANONIMIZADOR_SIN_NAVEGADOR'):
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f'Anonimizador abierto en {url}  (cierra esta ventana para salir)')
    app.run(host=HOST, port=PORT, threaded=True)


if __name__ == '__main__':
    main()
