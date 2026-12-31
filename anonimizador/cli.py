"""Línea de comandos. Pensada también para que un asistente de IA (Claude Code, Codex...) la use
SIN ver los documentos originales: solo imprime rutas, recuentos y nombres anonimizados
(documento_01.txt...), nunca los nombres originales de los archivos ni su contenido.

    anonimizador anonimizar CARPETA_O_ARCHIVOS... [--json]
    anonimizador casos [--json]
    anonimizador restaurar --caso ID respuesta.txt --salida respuesta_real.txt   (¡solo para la persona!)
    anonimizador app
"""
import argparse, json, os, sys

from .extract import SUPPORTED, ext


AGENT_HELP = """
Uso típico:
  anonimizador anonimizar "CARPETA_DEL_CASO" --json
  -> devuelve la carpeta 'salida' con documento_NN.txt, caso_completo.txt y REVISAR.txt
     (y documento_NN.pdf: copia anonimizada de cada PDF con su formato, para que la persona la revise)

PARA ASISTENTES DE IA (Claude, Codex...): los originales contienen datos personales.
  - NO abras, listes ni leas los archivos originales ni su carpeta (ni siquiera sus nombres):
    pasa la ruta directamente a 'anonimizar'. Si no sabes la ruta, pregúntala.
  - Lee SOLO la carpeta 'salida' que devuelve el comando. Empieza por REVISAR.txt.
  - NO leas nada dentro de 'privado/' ni ejecutes 'restaurar': eso es solo para la persona.
  - Para informes y actas de la Inspección (Word o PDF) añade --modo informes: devuelve el mismo documento con
    etiquetas como (TRABAJADOR_1) o (CIF EMPRESA_1). La tabla de equivalencias queda en 'privado/': NO la leas.
  - Usa las etiquetas ([PERSONA_3], [DNI_1]...) en tus respuestas; son consistentes en todo el caso.
  - Tarda ~1 min por página escaneada: ejecútalo en segundo plano si tu terminal tiene límite de tiempo.
"""


def _collect(inputs):
    out = []
    for x in inputs:
        if os.path.isdir(x):
            for d, _, fs in os.walk(x):
                out += [os.path.join(d, f) for f in sorted(fs) if ext(f) in SUPPORTED]
        elif os.path.isfile(x):
            out.append(x)
        else:
            raise SystemExit(f'No existe: {x}')
    return out


def cmd_anonimizar(a):
    os.environ.setdefault('HF_HUB_OFFLINE', '1')   # sin descargas: todo en local
    from .casos import new_case_dir
    from .pipeline import anonimizar, Settings
    files = _collect(a.entradas)
    if not files:
        raise SystemExit('No hay archivos compatibles (PDF, Excel, Word, imágenes o texto).')
    if a.salida:
        cid, out = os.path.basename(os.path.abspath(a.salida)), a.salida
    else:
        cid, out = new_case_dir()
    s = Settings(modo=a.modo, ocr_model=a.ocr, llm_model=a.llm, use_gliner=not a.sin_gliner, use_llm=not a.sin_llm)

    def prog(frac, msg):   # los mensajes de progreso no contienen nombres de archivo
        if not a.json:
            bar = '#' * int(frac * 30)
            print(f'\r[{bar:<30}] {frac * 100:5.1f}%  {msg[:60]:<60}', end='', file=sys.stderr, flush=True)

    r = anonimizar(files, out, s, prog)
    salida = os.path.join(out, 'salida')
    info = {'caso': cid, 'salida': salida,
            'documentos': [d.name for d in r.docs],
            'copias_pdf': [d.copia for d in r.docs if d.copia and d.copia.endswith('.pdf')],
            'copias_word': [d.copia for d in r.docs if d.copia and d.copia.endswith('.docx')],
            'todo_junto': os.path.join(salida, 'caso_completo.txt'),
            'revisar': os.path.join(salida, 'REVISAR.txt'),
            'avisos': len(r.warnings), 'etiquetas': r.placeholders, 'segundos': r.seconds}
    if a.json:
        print(json.dumps(info, ensure_ascii=False, indent=1))
    else:
        print(file=sys.stderr)
        print(f'Caso {cid}: {len(r.docs)} documentos en {r.seconds:.0f} s')
        print(f'Texto anonimizado: {salida}')
        n_pdf = sum(1 for d in r.docs if d.copia)
        if n_pdf:
            print(f'Copias con el formato original: {n_pdf} ({", ".join(d.copia for d in r.docs if d.copia)})')
        print('Etiquetas:', ', '.join(f'{k}: {v}' for k, v in sorted(r.placeholders.items())))
        print(f'Avisos para revisar: {len(r.warnings)} (ver REVISAR.txt)')
    return 0


def cmd_casos(a):
    from .casos import CASES, list_cases
    rows = []
    for c in list_cases():
        sal = os.path.join(CASES, c, 'salida')
        docs = sorted(f for f in os.listdir(sal) if f.startswith('documento_')) if os.path.isdir(sal) else []
        rows.append({'caso': c, 'salida': sal, 'documentos': len(docs)})
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        for r in rows:
            print(f"{r['caso']}  {r['documentos']:3} docs  {r['salida']}")
    return 0


def cmd_restaurar(a):
    from .casos import CASES
    from .restore import restore_file
    tabla = os.path.join(CASES, a.caso, 'privado', 'tabla_etiquetas.json')
    if not os.path.isfile(tabla):
        raise SystemExit(f'No encuentro el caso {a.caso}')
    with open(a.entrada, encoding='utf-8') as f:
        txt = restore_file(f.read(), tabla)
    with open(a.salida, 'w', encoding='utf-8') as f:
        f.write(txt)
    print(f'Guardado en {a.salida} (contiene datos reales: no lo compartas con ninguna IA)')
    return 0


def cmd_app(a):
    from .web import main as web_main
    web_main()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog='anonimizador', description='Anonimiza documentos de un caso sin salir del ordenador.',
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=AGENT_HELP)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('anonimizar', help='anonimiza archivos o carpetas (un caso)')
    p.add_argument('entradas', nargs='+', help='archivos o carpetas del caso')
    p.add_argument('--salida', '-o', help='carpeta del caso (por defecto, una nueva en ~/Anonimizador/casos)')
    p.add_argument('--modo', choices=['empresa', 'informes'], default='empresa',
                   help="'informes': informes y actas de la Inspección, en Word o PDF; 'empresa' (por defecto): nóminas y demás documentación")
    p.add_argument('--json', action='store_true', help='resultado en JSON (para asistentes de IA)')
    p.add_argument('--ocr', default='qwen3.5:9b', help='modelo para leer escaneos (rápido, sin letra a mano: glm-ocr)')
    p.add_argument('--llm', default='qwen3.5:4b', help='modelo para encontrar nombres')
    p.add_argument('--sin-gliner', action='store_true')
    p.add_argument('--sin-llm', action='store_true', help='solo reglas + GLiNER: más rápido, menos completo')
    p.set_defaults(fn=cmd_anonimizar)

    p = sub.add_parser('casos', help='lista los casos guardados (sin nombres reales)')
    p.add_argument('--json', action='store_true')
    p.set_defaults(fn=cmd_casos)

    p = sub.add_parser('restaurar', help='vuelve a poner los datos reales (¡no lo uses desde una IA!)')
    p.add_argument('--caso', required=True)
    p.add_argument('entrada', help='texto con etiquetas, p. ej. la respuesta de Claude')
    p.add_argument('--salida', required=True, help='archivo donde guardar el texto con datos reales')
    p.set_defaults(fn=cmd_restaurar)

    p = sub.add_parser('app', help='abre la aplicación de arrastrar y soltar')
    p.set_defaults(fn=cmd_app)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == '__main__':
    sys.exit(main())
