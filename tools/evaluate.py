"""Mide cuántos datos personales se escapan en un caso ya anonimizado.

    uv run python tools/evaluate.py --caso ~/Anonimizador/casos/XXXX --gold /ruta/privada/gold.json

gold.json (¡fuera del repositorio!): {"nombre_original.pdf": [{"s": "texto real", "t": "P|O|A|ID"}, ...]}
  P = persona, O = organización, A = dirección/lugar, ID = cualquier identificador.
"""
import argparse, json, os, re, sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from anonimizador.core import fold, alnum, HONOR  # noqa: E402

COMMON_FIRST = set('MARIA JOSE JESUS LUIS JUAN CARLOS ANTONIO MANUEL FRANCISCO JAVIER ANA ISABEL CARMEN DEL DE LA LOS'.split())
AMOUNT = re.compile(r'(?<![\d.,])\d{1,3}(?:\.\d{3})*,\d{2}(?![\d,])')


def leaked(item, out_fold, out_alnum, fuzzy):
    s, t = item['s'], item['t']
    if t == 'ID':
        a = alnum(s)
        if a in out_alnum: return True
        if fuzzy and len(a) >= 7:
            from rapidfuzz.fuzz import partial_ratio
            return partial_ratio(a, out_alnum) >= 100 * (1 - 1.0 / len(a)) - 0.01
        return False
    toks = [x for x in re.findall(r'[A-Z0-9]+', fold(s)) if x not in HONOR]
    if t == 'P':
        for r in range(len(toks)):
            rot = toks[r:] + toks[:r]
            if re.search(r'\b' + r'[\s,.|]+'.join(rot) + r'\b', out_fold): return 'full'
        for i in range(len(toks) - 1):
            pair = toks[i:i + 2]
            if set(pair) <= COMMON_FIRST: continue
            if re.search(r'\b' + r'[\s,.|]+'.join(pair) + r'\b', out_fold): return 'partial'
        if fuzzy:
            from rapidfuzz.fuzz import partial_ratio
            if partial_ratio(' '.join(toks), re.sub(r'[^A-Z ]+', ' ', out_fold)) >= 90: return 'fuzzy'
        return False
    return bool(re.search(r'[\s,.\-/|]+'.join(map(re.escape, toks)), out_fold))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--caso', required=True); ap.add_argument('--gold', required=True)
    ap.add_argument('--fuzzy', action='store_true', help='contar también coincidencias aproximadas (útil con OCR)')
    ap.add_argument('--detalle', action='store_true', help='mostrar qué se escapó (¡datos reales en pantalla!)')
    a = ap.parse_args()
    gold = json.load(open(a.gold, encoding='utf-8'))
    files = json.load(open(os.path.join(a.caso, 'privado', 'archivos.json'), encoding='utf-8'))
    tot, leak = Counter(), Counter()
    for name, original in files.items():
        items = gold.get(original)
        if items is None:
            print(f'(sin verdad para {original})'); continue
        out = open(os.path.join(a.caso, 'salida', name), encoding='utf-8').read()
        of, oa = fold(out), alnum(out)
        lost = []
        for it in items:
            tot[it['t']] += 1
            if leaked(it, of, oa, a.fuzzy):
                leak[it['t']] += 1; lost.append(f"{it['t']}:{it['s']}")
        line = f'{name}: {len(items) - len(lost)}/{len(items)} quitados, importes en salida: {len(AMOUNT.findall(out))}'
        print(line + (f'  ESCAPADOS: {lost}' if a.detalle and lost else (f'  escapados: {len(lost)}' if lost else '')))
    print()
    for t in sorted(tot):
        print(f'{t:3} {tot[t] - leak[t]:5}/{tot[t]:<5} recall {1 - leak[t] / tot[t]:.4f}')
    T, L = sum(tot.values()), sum(leak.values())
    if T:
        print(f'ALL {T - L:5}/{T:<5} recall {1 - L / T:.4f}')


if __name__ == '__main__':
    main()
