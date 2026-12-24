"""Uso por línea de comandos:

    anonimizador CARPETA_O_ARCHIVOS... --salida CARPETA
    anonimizador --restaurar respuesta.txt --tabla privado/tabla_etiquetas.json
"""
import argparse, os, sys

from .extract import SUPPORTED, ext


def _collect(inputs):
    out = []
    for x in inputs:
        if os.path.isdir(x):
            for d, _, fs in os.walk(x):
                out += [os.path.join(d, f) for f in sorted(fs) if ext(f) in SUPPORTED]
        else:
            out.append(x)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog='anonimizador', description='Anonimiza documentos de un caso sin salir del ordenador.')
    ap.add_argument('entradas', nargs='*', help='archivos o carpetas')
    ap.add_argument('--salida', '-o', help='carpeta de salida')
    ap.add_argument('--ocr', default='qwen3.5:9b', help='modelo de Ollama para leer escaneos (rápido: glm-ocr)')
    ap.add_argument('--llm', default='qwen3.5:4b', help='modelo de Ollama para encontrar nombres')
    ap.add_argument('--sin-gliner', action='store_true')
    ap.add_argument('--sin-llm', action='store_true', help='solo reglas (+GLiNER): mucho más rápido, menos completo')
    ap.add_argument('--restaurar', help='texto con etiquetas a devolver a datos reales')
    ap.add_argument('--tabla', help='privado/tabla_etiquetas.json del caso')
    a = ap.parse_args(argv)

    if a.restaurar:
        from .restore import restore_file
        if not a.tabla:
            ap.error('--restaurar necesita --tabla')
        with open(a.restaurar, encoding='utf-8') as f:
            sys.stdout.write(restore_file(f.read(), a.tabla))
        return 0

    files = _collect(a.entradas)
    if not files or not a.salida:
        ap.error('indica archivos/carpetas y --salida')
    from .pipeline import anonimizar, Settings
    s = Settings(ocr_model=a.ocr, llm_model=a.llm, use_gliner=not a.sin_gliner, use_llm=not a.sin_llm)

    def prog(frac, msg):
        bar = '#' * int(frac * 30)
        print(f'\r[{bar:<30}] {frac * 100:5.1f}%  {msg[:60]:<60}', end='', file=sys.stderr, flush=True)

    r = anonimizar(files, a.salida, s, prog)
    print(file=sys.stderr)
    print(f'{len(r.docs)} documentos en {r.seconds:.0f} s -> {os.path.join(a.salida, "salida")}')
    print('Etiquetas:', ', '.join(f'{k}: {v}' for k, v in sorted(r.placeholders.items())))
    for w in r.warnings:
        print('AVISO:', w)
    return 0


if __name__ == '__main__':
    sys.exit(main())
