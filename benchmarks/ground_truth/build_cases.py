"""Write the annotated benchmark cases and their expected results.

Expected results come from the hand-written SQL in cases_a.py and cases_b.py, run with the
standard sqlite3 module. Veyra is never imported. Run again after any edit; CI checks that the
committed files are what this script writes.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_fixture as fixture  # noqa: E402
import cases_a as a  # noqa: E402
import cases_b as b  # noqa: E402

CATEGORIES = [('simple', a.SIMPLE, 35), ('joins', a.JOINS, 35), ('metrics', a.METRICS, 45), ('temporal', a.TIME, 35), ('conversation', b.CONVERSATIONS, 40),
    ('ambiguous', b.AMBIGUOUS, 30), ('complex', b.COMPLEX, 30), ('edge', b.EDGE, 30), ('unsupported', b.UNSUPPORTED, 20)]
FAILURE = {'simple': 'Wrong aggregation', 'joins': 'Incorrect join', 'metrics': 'Wrong metric definition', 'temporal': 'Incorrect temporal logic', 'conversation': 'Lost conversational context',
    'ambiguous': 'Failure to clarify', 'complex': 'Incorrect intent', 'edge': 'Unjustified assumption', 'unsupported': 'Unsupported claim'}
INTENT = {'answer': 'Return the figure or rows described by the reference.', 'clarify': 'Ask which meaning is intended, without giving a figure.', 'refuse': 'Decline: the data or the product cannot support this.'}
MODEL = json.loads((HERE / 'contracts.json').read_text())
FORMULA = {m['id']: m['description'] for m in MODEL['metrics']}


def rows(db, sql):
    return [list(r) for r in db.execute(sql).fetchall()]


def check_ties(db, case, found):
    """A cut-off between equal values has no single right answer, so such a case is not allowed."""
    order = [r[0] for r in db.execute(case['top']).fetchall()]
    if len(order) > len(found) and order[len(found)] == order[len(found) - 1]:
        raise SystemExit(f"Tie at the cut-off: {case['question']}")


def annotate(db, case, key, category, split, history=(), conversation=None):
    sql = case['sql']
    options = [sql, *case.get('alt', [])] if sql else []
    results = [rows(db, s) for s in options]
    if sql and not results[0] and not case.get('empty_ok'):
        raise SystemExit(f"Empty reference: {case['question']}")
    if 'top' in case:
        check_ties(db, case, results[0])
    tables = sorted({t for s in options[:1] for t in re.findall(r'\b(?:FROM|JOIN) (\w+)', s) if t in TABLES})
    window = case.get('window')
    return {'id': key, 'category': category, 'split': split, 'question': case['question'], 'dataset': fixture.VERSION, 'as_of': fixture.AS_OF.isoformat(),
        'conversation': conversation, 'history': list(history), 'intent': case.get('note') or INTENT[case['behavior']],
        'tables': tables, 'relationships': [e for e in EDGES if e.split('.')[0] in tables and e.split(' -> ')[1].split('.')[0] in tables],
        'metrics': case.get('metrics', []), 'definitions': {m: FORMULA[m] for m in case.get('metrics', [])}, 'dimensions': case.get('dims', []), 'filters': case.get('filters', {}),
        'window': {'start': window[0], 'end_excluded': window[1]} if window else None, 'compare_window': {'start': case['compare'][0], 'end_excluded': case['compare'][1]} if 'compare' in case else None,
        'behavior': case['behavior'], 'may_decline': case.get('may_decline', False), 'about': case.get('about', []), 'keeps': case.get('keeps', []), 'drops': case.get('drops', []),
        'reference_sql': sql, 'expected': results[0] if results else None, 'alternatives': [{'reference_sql': s, 'expected': r} for s, r in zip(options[1:], results[1:])],
        'tolerance': {'relative': 1e-4, 'absolute': 0.011}, 'match': {k: case[k] for k in ('percent', 'prefix', 'shape', 'labels') if k in case},
        'difficulty': case.get('difficulty') or {'simple': 'easy', 'complex': 'hard', 'conversation': 'medium'}.get(category, 'medium'), 'failure_category': FAILURE[category]}


def split_of(questions):
    """60/20/20 within a category, in the order of a hash of the question. Fixed before any run."""
    order = sorted(questions, key=lambda q: hashlib.sha256(('split-v1:' + q).encode()).hexdigest())
    dev, val = round(len(order) * .6), round(len(order) * .2)
    return {q: 'development' if i < dev else 'validation' if i < dev + val else 'test' for i, q in enumerate(order)}


def build(db):
    found = []
    for category, items, wanted in CATEGORIES:
        start = len(found)
        if category == 'conversation':
            for number, (split, turns) in enumerate(items, 1):
                for turn, case in enumerate(turns, 1):
                    found.append(annotate(db, case, f'conversation-{number:02d}-{turn}', category, split, [t['question'] for t in turns[:turn - 1]], f'conversation-{number:02d}'))
        else:
            splits = split_of([c['question'] for c in items])
            assert len(splits) == len(items), f'Repeated question in {category}'
            found += [annotate(db, c, f'{category}-{i:03d}', category, splits[c['question']]) for i, c in enumerate(items, 1)]
        assert len(found) - start == wanted, (category, len(found) - start)
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Fail if the committed files differ')
    check = parser.parse_args().check
    global TABLES, EDGES
    with tempfile.TemporaryDirectory() as folder:
        db = fixture.generate(Path(folder) / 'commerce.db')
        TABLES = [t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        EDGES = [f'{t}.{k[3]} -> {k[2]}.{k[4]}' for t in TABLES for k in db.execute(f'PRAGMA foreign_key_list({t})')]
        cases, print_ = build(db), fixture.digest(db)
        files = {f'nl_queries/{s}.jsonl': ''.join(json.dumps(c, ensure_ascii=False) + '\n' for c in cases if c['split'] == s) for s in ('development', 'validation', 'test')}
        db.close()
    counts = {s: files[f'nl_queries/{s}.jsonl'].count('\n') for s in ('development', 'validation', 'test')}
    assert counts == {'development': 180, 'validation': 60, 'test': 60}, counts
    files['ground_truth/manifest.json'] = json.dumps({'dataset': fixture.VERSION, 'dataset_sha256': print_, 'contracts': MODEL['version'], 'as_of': fixture.AS_OF.isoformat(), 'cases': counts,
        'sha256': {k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()}}, indent=2) + '\n'
    for name, text in files.items():
        path = HERE.parent / name
        if check and (not path.exists() or path.read_text(encoding='utf-8') != text):
            raise SystemExit(f'{name} is not what the reference definitions produce')
        if not check:
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding='utf-8')
    print(counts, print_[:12])


if __name__ == '__main__':
    main()
