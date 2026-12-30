"""Run the natural-language benchmark through Veyra's own HTTP endpoint and score it.

    python benchmarks/run_benchmark.py --split development --output benchmarks/results/try

--backend points at another checkout, so two versions can be compared under the same conditions:
same dataset, same questions, same clock, same scoring. Scoring is deterministic; no model judges.
Results of the held-out test split are written but not printed case by case.
"""
import argparse
from contextlib import closing
import datetime as clock
import importlib
import json
import logging
import math
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
SPLITS = ('development', 'validation', 'test')
CONTRACTS = json.loads((HERE / 'ground_truth/contracts.json').read_text())
METRICS = {m['id']: m for m in CONTRACTS['metrics']}
CAUSAL = re.compile(r'\b(?:because|due to|caused by|driven by|as a result of|thanks to|owing to)\b', re.I)


# ---------------------------------------------------------------- the system under test

def freeze(today):
    """Make "today" the same for every version and every run."""
    class Date(clock.date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)

    class DateTime(clock.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(today.year, today.month, today.day, 12, tzinfo=tz)
    for name, module in list(sys.modules.items()):
        if name.startswith('app.query_engine.'):
            if getattr(module, 'date', None) is clock.date:
                module.date = Date
            if getattr(module, 'datetime', None) is clock.datetime:
                module.datetime = DateTime


def client_for(backend, folder, model):
    sys.path.insert(0, str(backend))
    os.environ.update(VEYRA_DATABASE_PATH=str(folder / 'commerce.db'), VEYRA_OLLAMA_URL=model or 'http://127.0.0.1:9')
    logging.disable(logging.CRITICAL)
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


# What the vocabulary of any version can hold: words for one table, column or value.
WORDS = [('revenue', 'orders', 'order_total'), ('sales', 'orders', 'order_total'), ('turnover', 'orders', 'order_total'), ('gross revenue', 'orders', 'order_total'), ('refunded amount', 'refunds', 'refund_amount'),
    ('ad spend', 'marketing_spend', 'spend_amount'), ('units', 'order_items', 'quantity'), ('product category', 'products', 'category'), ('customer segment', 'customers', 'segment')]


def teach(client, use_contracts):
    """Give the workspace the business definitions, as far as this version can hold them."""
    current = client.get('/api/context').json()
    payload = {'database': current['database'], 'fingerprint': current['fingerprint'], 'version': current['version'], 'terms': [], 'notes': [], 'dates': [], 'mappings': []}
    if use_contracts and 'metrics' in current:
        payload |= {k: CONTRACTS[k] for k in ('metrics', 'dimensions', 'segments')}
        held = 'definitions'
    else:
        payload['terms'] = [{'phrase': p, 'table': t, 'column': c} for p, t, c in WORDS]
        held = 'words only'
    for m in CONTRACTS['metrics'] if held == 'words only' and use_contracts else ():
        if 'column' in m and not any(n['column'] == m['column'] and n['table'] == m['table'] for n in payload['notes']):
            payload['notes'].append({'table': m['table'], 'column': m['column'], 'text': f"{m['name']}: {m['description']}"})
    reply = client.post('/api/context', json=payload)
    if reply.status_code != 200:
        raise SystemExit(f'The definitions were not accepted: {reply.text[:600]}')
    return held


# ---------------------------------------------------------------- comparing results

def quarter(text):
    found = re.search(r'(20\d{2})\D{0,3}q([1-4])\b|\bq([1-4])\D{0,3}(20\d{2})', str(text), re.I)
    return f'{found[1] or found[4]}-Q{found[2] or found[3]}' if found else str(text)


def same(want, got, case):
    if want is None or got is None:
        return want is None and got is None
    if isinstance(want, (int, float)):
        if not isinstance(got, (int, float)):
            return False
        limit = max(case['tolerance']['absolute'], case['tolerance']['relative'] * abs(want))
        return math.isclose(want, got, abs_tol=limit) or bool(case['match'].get('percent')) and math.isclose(want / 100, got, abs_tol=limit / 100)
    return (quarter(got) == quarter(want)) if case['match'].get('labels') == 'quarter' else str(got).casefold() == str(want).casefold()


def equal_rows(want, got, case, ordered):
    """Rows match, one to one, with some choice of the returned columns. Extra columns are allowed."""
    if len(want) != len(got):
        return False
    if not want:
        return True
    options = []
    for i in range(len(want[0])):
        fits = []
        for k in range(len(got[0])):
            left = [r[k] for r in got]
            for row in want:
                hit = next((n for n, v in enumerate(left) if same(row[i], v, case)), None)
                if hit is None:
                    break
                left.pop(hit)
            else:
                fits.append(k)
        options.append(fits)

    def choose(i, used):
        if i == len(options):
            left = [[r[k] for k in used] for r in got]
            for row in want:
                hit = next((n for n, v in enumerate(left) if all(same(a, b, case) for a, b in zip(row, v))), None)
                if hit is None or ordered and hit:
                    return False
                left.pop(hit)
            return True
        return any(choose(i + 1, [*used, k]) for k in options[i] if k not in used)
    return choose(0, [])


def matches(case, columns, rows):
    got = [[r.get(c) for c in columns] for r in rows]
    for want in [case['expected'], *[a['expected'] for a in case['alternatives']]]:
        if want == [[None]] and (not got or all(v is None for v in got[0])):
            return True
        if case['match'].get('shape') == 'compare' and len(want) == 1:
            flat = [v for r in got for v in r]
            if all(any(same(w, v, case) for v in flat) for w in want[0]):
                return True
        if case['match'].get('prefix'):
            if got and len(got) <= len(want) and equal_rows(want[:len(got)], got, case, True):
                return True
            continue
        if len(want) == 1 and len(want[0]) == 1 and isinstance(want[0][0], (int, float)):
            # One figure: it must be the headline, not a helper column.
            if len(got) == 1 and same(want[0][0], got[0][0], case):
                return True
            continue
        if equal_rows(want, got, case, False):
            return True
    return False


# ---------------------------------------------------------------- scoring

def markers(metric):
    """Column names and stored values that any correct query for this metric has to mention."""
    m = METRICS[metric]
    parts = [m[k] for k in ('of', 'minus', 'by') if k in m]
    found = set().union(*[markers(p) for p in parts]) if parts else {m['table'], *([m['column']] if 'column' in m else [])}
    return found | {v for rule in m.get('only', []) for v in rule['values']}


def numbers(text):
    return [float(n.replace(',', '')) for n in re.findall(r'(?<![\w.])-?\d[\d,]*(?:\.\d+)?', text)]


NUMBER_WORDS = {w: n for n, w in enumerate('zero one two three four five six seven eight nine ten eleven twelve'.split())}


def unfounded(text, body, case):
    """Figures in the written answer that are in neither the result, the query nor the question."""
    cells = [v for r in body['rows'] for v in r.values() if isinstance(v, (int, float))]
    known = numbers(' '.join([case['question'], *case['history'], body['sql'], ' '.join(str(v) for r in body['rows'] for v in r.values()), ' '.join(re.findall(r'\d+', body['sql'])),
        ' '.join(i['meaning'] for i in body['interpretations'])])) + [len(body['rows']), len(body['columns'])]
    known += [NUMBER_WORDS[w] for w in re.findall(r'[a-z]+', ' '.join([case['question'], *case['history']]).casefold()) if w in NUMBER_WORDS]
    odd = []
    text = re.sub(r'\b\d{4}-\d{2}(?:-\d{2})?\b', ' ', text)  # Dates are checked through the result, not as figures.
    for word in re.findall(r'(?<![\w.])-?\d[\d,]*(?:\.\d+)?', text):
        value, places = float(word.replace(',', '')), len(word.split('.')[1]) if '.' in word else 0
        if not any(abs(abs(value) - abs(k)) <= .5 * 10 ** -places + 1e-9 for k in [*cells, *known]):
            odd.append(word)
    return odd


def score(case, status, body):
    """Independent verdicts for one reply. None means the dimension does not apply."""
    answered = status == 200 and 'sql' in body
    withheld = status == 200 and not answered
    wanted = case['behavior']
    sql = (body.get('sql') or '') if answered else ''
    low = sql.casefold()
    v = {'answered': answered, 'executed': answered if wanted == 'answer' else None}
    right = answered and matches(case, body['columns'], body['rows']) if wanted == 'answer' else None
    v['result'] = right
    v['behavior'] = (answered or withheld and case['may_decline']) if wanted == 'answer' else withheld
    v['correct'] = bool(right or withheld and case['may_decline']) if wanted == 'answer' else withheld
    said = ' '.join([body.get('message', ''), *body.get('suggestions', []), *body.get('unknown_words', [])]).casefold() if withheld else ''
    v['asked_usefully'] = (withheld and any(w.casefold() in said for w in case['about'])) if wanted == 'clarify' else None
    if case['metrics'] or wanted != 'answer':
        need = set().union(*[markers(m) for m in case['metrics']]) if case['metrics'] else set()
        v['semantic'] = v['correct'] or wanted == 'answer' and answered and all(n.casefold() in low for n in need)
    else:
        v['semantic'] = None
    if case['history']:
        v['context'] = v['correct'] if wanted != 'answer' else answered and all(k.casefold() in low for k in case['keeps']) and not any(d.casefold() in low for d in case['drops'])
    else:
        v['context'] = None
    if answered:
        text = ' '.join(filter(None, [body.get('answer'), body.get('explanation')]))
        v['unfounded'] = unfounded(text, body, case) + CAUSAL.findall(text)
        v['faithful'] = not v['unfounded']
        cells = [c for r in body['rows'] for c in r.values()]
        v['states_result'] = bool(body.get('answer')) and (not cells or any(c is not None and (str(c).casefold() in text.casefold() or isinstance(c, (int, float)) and any(abs(n - c) <= max(.51, abs(c) * .006) for n in numbers(text))) for c in cells) or all(c is None for c in cells))
    else:
        v['unfounded'], v['faithful'], v['states_result'] = [], None, None
    v['unsupported_claim'] = answered and (wanted != 'answer' or not v['faithful'])
    v['failure'] = None if v['correct'] else classify(case, status, body, answered, low)
    return v


def classify(case, status, body, answered, sql):
    if status != 200:
        return 'Invalid SQL' if status == 422 else 'Timeout or infrastructure failure'
    if case['behavior'] == 'clarify':
        return 'Failure to clarify'
    if case['behavior'] == 'refuse':
        return 'Unsupported claim'
    if not answered:
        return 'Lost conversational context' if case['history'] else 'Incorrect refusal'
    if case['history'] and not all(k.casefold() in sql for k in case['keeps']):
        return 'Lost conversational context'
    if case['metrics'] and not all(n.casefold() in sql for m in case['metrics'] for n in markers(m)):
        return 'Wrong metric definition'
    if any(t not in sql for t in case['tables']):
        return 'Incorrect schema or table selection'
    if case['window'] and any(d and d[:7] not in sql for d in (case['window']['start'],)):
        return 'Incorrect temporal logic'
    if any(str(v).casefold() not in sql for values in case['filters'].values() for v in values if v is not None):
        return 'Wrong filter'
    return 'Wrong aggregation'


def wilson(hits, total, z=1.96):
    if not total:
        return None
    p = hits / total
    mid, half = p + z * z / (2 * total), z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return [round(100 * (mid - half) / (1 + z * z / total), 1), round(100 * (mid + half) / (1 + z * z / total), 1)]


def rate(records, key, keep=lambda r: True):
    used = [r['verdict'][key] for r in records if keep(r) and r['verdict'][key] is not None]
    return {'passed': sum(map(bool, used)), 'of': len(used), 'percent': round(100 * sum(map(bool, used)) / len(used), 1) if used else None, 'ci95': wilson(sum(map(bool, used)), len(used))}


def held(records, right):
    """Answers shown only after the reader confirms how the question was read. Good for a wrong one, a nuisance for a right one."""
    used = [r for r in records if r['verdict']['answered'] and bool(r['verdict']['correct']) == right]
    return {'held': sum(bool(r['doubts']) for r in used), 'of': len(used)}


def summarize(everything):
    # Repeats check stability and steady the latency. They are not new evidence of accuracy.
    records = [r for r in everything if r['run'] == 1]
    talks = {}
    for r in records:
        if r['conversation']:
            talks.setdefault((r['run'], r['conversation']), []).append(r['verdict']['correct'])
    times = sorted(r['latency_ms'] for r in everything)
    unsure = lambda r: r['behavior'] != 'answer'
    failures = {}
    for r in records:
        if r['verdict']['failure']:
            failures[r['verdict']['failure']] = failures.get(r['verdict']['failure'], 0) + 1
    return {
        'end_to_end': rate(records, 'correct'), 'result_when_answer_expected': rate(records, 'result'), 'executable_when_answer_expected': rate(records, 'executed'),
        'right_when_answered': rate(records, 'result', lambda r: r['verdict']['answered']),
        'semantic': rate(records, 'semantic'), 'context': rate(records, 'context'), 'conversation_turns': rate(records, 'correct', lambda r: r['conversation']),
        'whole_conversations': {'passed': sum(map(all, talks.values())), 'of': len(talks), 'ci95': wilson(sum(map(all, talks.values())), len(talks))},
        'answer_or_ask_choice': rate(records, 'behavior'), 'withheld_when_it_should': rate(records, 'behavior', unsure), 'asked_about_the_right_thing': rate(records, 'asked_usefully'),
        'faithful_text': rate(records, 'faithful'), 'text_states_result': rate(records, 'states_result'), 'unsupported_claims': rate(records, 'unsupported_claim'),
        'by_category': {c: rate(records, 'correct', lambda r, c=c: r['category'] == c) for c in dict.fromkeys(r['category'] for r in records)},
        'held_for_checking': {'wrong_answers': held(records, False), 'right_answers': held(records, True)},
        'failures': dict(sorted(failures.items(), key=lambda f: -f[1])),
        'latency_ms': {'p50': round(statistics.median(times), 1), 'p95': round(times[max(0, math.ceil(.95 * len(times)) - 1)], 1)},
        'cost_per_query': 0.0, 'tokens_per_query': 0}


# ---------------------------------------------------------------- running

def run(client, cases, number):
    records, state = [], {}
    for case in cases:
        request = {'question': case['question']}
        if case['conversation'] and case['history'] and state.get(case['conversation']):
            request['conversation'] = state[case['conversation']]
        started = time.perf_counter()
        reply = client.post('/api/query', json=request)
        spent = round((time.perf_counter() - started) * 1000, 2)
        try:
            body = reply.json()
        except ValueError:
            body = {'detail': reply.text[:300]}
        if case['conversation'] and body.get('conversation'):
            state[case['conversation']] = body['conversation']
        plan = body.get('plan') or {}
        records.append({'id': case['id'], 'run': number, 'category': case['category'], 'split': case['split'], 'conversation': case['conversation'], 'question': case['question'], 'behavior': case['behavior'],
            'intent': plan.get('intent'), 'definitions': body.get('definitions', []), 'interpretations': body.get('interpretations', []), 'schema_used': plan.get('relevant_tables', []),
            'plan': plan.get('analysis') or plan.get('composition'), 'sql': body.get('sql'), 'validation': 'passed' if 'sql' in body else 'withheld' if reply.status_code == 200 else 'rejected',
            'status': reply.status_code, 'columns': body.get('columns'), 'rows': (body.get('rows') or [])[:25], 'row_count': len(body.get('rows') or []),
            'answer_text': body.get('answer'), 'explanation': body.get('explanation') or body.get('message') or str(body.get('detail'))[:300], 'suggestions': body.get('suggestions', []),
            'reading': (body.get('reading') or {}).get('text'), 'doubts': (body.get('reading') or {}).get('doubts', []),
            'latency_ms': spent, 'tokens': None, 'verdict': score(case, reply.status_code, body)})
    return records


def load(splits):
    return [json.loads(line) for s in splits for line in (HERE / f'nl_queries/{s}.jsonl').read_text(encoding='utf-8').splitlines()]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--split', choices=[*SPLITS, 'all'], default='development')
    parser.add_argument('--backend', type=Path, default=HERE.parent / 'backend')
    parser.add_argument('--output', type=Path, help='Folder for summary.json and one JSON line per case')
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--no-contracts', action='store_true', help='Leave the business definitions out')
    parser.add_argument('--model-url', help='An Ollama address; off unless given')
    parser.add_argument('--show', action='store_true', help='Print each failure (never for the test split)')
    parser.add_argument('--require', type=float, help='Fail below this end-to-end percentage')
    parser.add_argument('--most-held', type=float, help='Fail when more than this percentage of right answers are held back for checking')
    args = parser.parse_args()
    splits = SPLITS if args.split == 'all' else (args.split,)
    manifest = json.loads((HERE / 'ground_truth/manifest.json').read_text())
    sys.path.insert(0, str(HERE / 'ground_truth'))
    fixture = importlib.import_module('build_fixture')
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        with closing(fixture.generate(folder / 'commerce.db')) as db:
            if fixture.digest(db) != manifest['dataset_sha256']:
                raise SystemExit('The dataset is not the one the expected results were made from')
        client = client_for(args.backend.resolve(), folder, args.model_url)
        freeze(fixture.AS_OF)
        held = teach(client, not args.no_contracts)
        cases = load(splits)
        records = [r for n in range(args.repeat) for r in run(client, cases, n + 1)]
        # Hash ids and clock differences aside, every run has to give the same answers.
        first = {r['id']: (r['sql'], json.dumps(r['rows'])) for r in records if r['run'] == 1}
        stable = sum((r['sql'], json.dumps(r['rows'])) == first[r['id']] for r in records)
    git = lambda *a: subprocess.run(['git', '-C', str(args.backend), *a], capture_output=True, text=True).stdout.strip()
    summary = {'conditions': {'code_commit': git('rev-parse', 'HEAD'), 'uncommitted_changes': bool(git('status', '--porcelain', '--', str(args.backend.resolve()))), 'dataset': manifest['dataset'], 'dataset_sha256': manifest['dataset_sha256'],
            'contracts': manifest['contracts'], 'business_definitions_given_as': held, 'as_of': manifest['as_of'], 'model': 'none (planning is deterministic)' if not args.model_url else 'Ollama at the given address', 'prompt_version': None,
            'runs': args.repeat, 'identical_across_runs': f'{stable}/{len(records)}', 'python': platform.python_version()},
        'overall': summarize(records), 'by_split': {s: summarize([r for r in records if r['split'] == s]) for s in splits}}
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        (args.output / 'cases.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records if r['run'] == 1), encoding='utf-8')
    for s in splits:
        got = summary['by_split'][s]
        print(f"{s}: {got['end_to_end']['passed']}/{got['end_to_end']['of']} right ({got['end_to_end']['percent']}%, 95% CI {got['end_to_end']['ci95']}); semantic {got['semantic']['percent']}%, context {got['context']['percent']}%, withheld when it should {got['withheld_when_it_should']['percent']}%, unsupported claims {got['unsupported_claims']['percent']}%, p95 {got['latency_ms']['p95']} ms")
        print('  ' + ', '.join(f"{c} {v['passed']}/{v['of']}" for c, v in got['by_category'].items()))
        wrong, right = got['held_for_checking'].values()
        print(f"  held for checking first: {wrong['held']} of {wrong['of']} wrong answers, {right['held']} of {right['of']} right ones")
    if args.show:
        for r in records:
            if not r['verdict']['correct'] and r['run'] == 1 and r['split'] != 'test':
                print(f"{r['id']} [{r['verdict']['failure']}] {r['question']}\n    {(r['sql'] or r['explanation'])[:260]}\n    {str(r['rows'][:3])[:200] if r['sql'] else ''}")
    if args.require and summary['overall']['end_to_end']['percent'] < args.require:
        raise SystemExit(f'Below {args.require}%')
    right = summary['overall']['held_for_checking']['right_answers']
    if args.most_held is not None and right['held'] * 100 > args.most_held * right['of']:
        raise SystemExit(f'{right["held"]} of {right["of"]} right answers were held back, more than {args.most_held}%')


if __name__ == '__main__':
    main()
