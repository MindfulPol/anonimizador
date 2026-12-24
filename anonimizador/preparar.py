"""Preparación (solo la primera vez, con internet).

- descarga los modelos de Ollama que falten y el detector GLiNER
- crea ~/Anonimizador/originales (carpeta para los documentos originales)
- en Windows, crea un acceso directo "Anonimizador" en el escritorio

Después la app se ejecuta con HF_HUB_OFFLINE=1, así que no vuelve a conectarse a nada.
"""
import os, struct, subprocess, sys

from .core import GLINER_MODEL
from .extract import ollama_models, has_model

MODELOS_OLLAMA = ['qwen3.5:9b', 'qwen3.5:4b', 'glm-ocr']
HOME_APP = os.path.join(os.path.expanduser('~'), 'Anonimizador')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_icon(path):
    """Genera un icono .ico (PNG dentro de un ICO) sin necesitar archivos binarios en el repositorio."""
    import pymupdf
    doc = pymupdf.open()
    pg = doc.new_page(width=256, height=256)
    pg.draw_rect(pymupdf.Rect(8, 8, 248, 248), color=None, fill=(0.18, 0.44, 0.37), radius=0.18)
    pg.draw_rect(pymupdf.Rect(62, 112, 194, 140), color=None, fill=(1, 1, 1))   # "tachón" sobre el texto
    pg.draw_rect(pymupdf.Rect(62, 72, 160, 92), color=None, fill=(0.85, 0.92, 0.89))
    pg.draw_rect(pymupdf.Rect(62, 160, 176, 180), color=None, fill=(0.85, 0.92, 0.89))
    png = pg.get_pixmap(alpha=True).tobytes('png')
    with open(path, 'wb') as f:
        f.write(struct.pack('<HHH', 0, 1, 1) + struct.pack('<BBBBHHII', 0, 0, 0, 0, 1, 32, len(png), 22) + png)


def windows_shortcut():
    desktop = subprocess.run(['powershell', '-NoProfile', '-Command', '[Environment]::GetFolderPath("Desktop")'],
                             capture_output=True, text=True).stdout.strip() or os.path.join(os.path.expanduser('~'), 'Desktop')
    ico = os.path.join(HOME_APP, 'anonimizador.ico')
    make_icon(ico)
    lnk = os.path.join(desktop, 'Anonimizador.lnk')
    bat = os.path.join(REPO, 'iniciar.bat')
    ps = (f'$s=(New-Object -ComObject WScript.Shell).CreateShortcut("{lnk}");'
          f'$s.TargetPath="{bat}";$s.WorkingDirectory="{REPO}";$s.IconLocation="{ico}";'
          f'$s.WindowStyle=7;$s.Description="Anonimizar documentos sin internet";$s.Save()')
    subprocess.run(['powershell', '-NoProfile', '-Command', ps], check=False)
    print(f'Acceso directo creado en el escritorio: {lnk}')


def main():
    os.makedirs(os.path.join(HOME_APP, 'originales'), exist_ok=True)
    os.makedirs(os.path.join(HOME_APP, 'casos'), exist_ok=True)
    inst = ollama_models(timeout=10)
    if inst is None:
        print('ERROR: Ollama no está en marcha. Ábrelo y vuelve a intentarlo.')
        return 1
    for m in MODELOS_OLLAMA:
        if not has_model(inst, m):
            print(f'Descargando {m} (solo la primera vez, puede tardar)...', flush=True)
            subprocess.run(['ollama', 'pull', m], check=False)
    print('Preparando GLiNER (detector de nombres)...', flush=True)
    from gliner2 import GLiNER2
    GLiNER2.from_pretrained(GLINER_MODEL)
    if sys.platform.startswith('win'):
        windows_shortcut()
    print('Todo listo.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
