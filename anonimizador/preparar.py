"""Preparación (solo la primera vez, con internet): descarga GLiNER y comprueba los modelos de Ollama.

Después la app se ejecuta con HF_HUB_OFFLINE=1, así que no vuelve a conectarse a nada.
"""
import subprocess, sys

from .core import GLINER_MODEL
from .extract import ollama_models, has_model

MODELOS_OLLAMA = ['qwen3.5:9b', 'qwen3.5:4b', 'glm-ocr']


def main():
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
    print('Todo listo.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
