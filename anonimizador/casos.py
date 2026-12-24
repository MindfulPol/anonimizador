"""Dónde se guardan los casos (compartido por la app y la línea de comandos)."""
import os, secrets
from datetime import datetime

CASES = os.environ.get('ANONIMIZADOR_CASOS', os.path.join(os.path.expanduser('~'), 'Anonimizador', 'casos'))


def new_case_dir():
    cid = datetime.now().strftime('%Y-%m-%d_%H%M%S_') + secrets.token_hex(2)
    d = os.path.join(CASES, cid)
    os.makedirs(d)
    return cid, d


def list_cases():
    if not os.path.isdir(CASES):
        return []
    return sorted((c for c in os.listdir(CASES)
                   if os.path.isfile(os.path.join(CASES, c, 'privado', 'tabla_etiquetas.json'))), reverse=True)
