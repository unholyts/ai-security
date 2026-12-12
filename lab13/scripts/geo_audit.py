"""GEO-аудит: расчёт из проверенной разметки, без обращений к сервисам."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

REQUIRED = {'query_id', 'intent', 'system', 'run', 'status', 'brand_mentioned',
            'brand_cited', 'claims_true', 'claims_false', 'claims_unknown'}
COUNTS = ('claims_true', 'claims_false', 'claims_unknown')


def read_rows(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise ValueError('Нет столбцов: ' + ', '.join(sorted(missing)))
        rows = list(reader)
    if not rows:
        raise ValueError('Таблица пуста')
    seen = set()
    for line, r in enumerate(rows, 2):
        if not r['query_id'] or not r['system'] or not r['intent']:
            raise ValueError(f'Строка {line}: пустой идентификатор')
        if not r['run'].isdigit() or int(r['run']) < 1:
            raise ValueError(f'Строка {line}: неверный run')
        key = (r['query_id'], r['system'], int(r['run']))
        if key in seen:
            raise ValueError(f'Повтор уникального измерения: {key}')
        seen.add(key)
        if r['status'] not in {'ok', 'error', 'unavailable'}:
            raise ValueError(f'Строка {line}: неверный status')
        if r['status'] == 'ok':
            for flag in ('brand_mentioned', 'brand_cited'):
                if r[flag] not in {'0', '1'}:
                    raise ValueError(f'Строка {line}: {flag} должен быть 0 или 1')
            if any(not r[c].isdigit() for c in COUNTS):
                raise ValueError(f'Строка {line}: число утверждений должно быть целым >= 0')
            if r['brand_cited'] == '1' and r['brand_mentioned'] != '1':
                raise ValueError(f'Строка {line}: ссылка без упоминания требует проверки')
        elif any(r[c] for c in (*COUNTS, 'brand_mentioned', 'brand_cited')):
            raise ValueError(f'Строка {line}: неуспешная попытка не должна иметь оценок')
    return rows


def pct(n, d):
    return round(100 * n / d, 1) if d else None


def summarize(block):
    ok = [r for r in block if r['status'] == 'ok']
    counts = {c: sum(int(r[c]) for r in ok) for c in COUNTS}
    inspected = sum(counts.values())
    mentions = sum(int(r['brand_mentioned']) for r in ok)
    citations = sum(int(r['brand_cited']) for r in ok)
    return dict(attempts=len(block), answered=len(ok), unsuccessful=len(block)-len(ok),
                mentions=mentions, own_citations=citations, checked_claims=inspected, **counts,
                completion_pct=pct(len(ok), len(block)), mention_pct=pct(mentions, len(ok)),
                own_citation_pct=pct(citations, len(ok)),
                verified_claim_pct=pct(counts['claims_true'], inspected),
                false_claim_pct=pct(counts['claims_false'], inspected))


def calculate(rows):
    groups = defaultdict(list)
    seen = set()
    for r in rows:
        key = r['query_id'], r['system'], int(r['run'])
        if key in seen:
            raise ValueError(f'Повтор уникального измерения: {key}')
        seen.add(key)
        series = 'main' if int(r['run']) == 1 else 'repeat'
        segment = 'брендовый' if r['query_id'].startswith('N') else 'небрендовый'
        for system in (r['system'], 'ALL'):
            for dimension, name in (('total', 'ИТОГО'), ('intent', r['intent']), ('segment', segment)):
                groups[(series, system, dimension, name)].append(r)
    return [dict(series=k[0], system=k[1], dimension=k[2], group=k[3], **summarize(v))
            for k, v in sorted(groups.items())]


def paired(rows):
    """Сопоставление повторов; недоступный первый ответ не образует пару."""
    index = {(r['query_id'], r['system'], int(r['run'])): r for r in rows}
    pairs = []
    for (qid, system, run), repeat in index.items():
        if run == 1:
            continue
        first = index.get((qid, system, 1))
        comparable = bool(first and first['status'] == repeat['status'] == 'ok')
        pairs.append(dict(query_id=qid, system=system, run=run, comparable=comparable,
                          mention_same=(first['brand_mentioned'] == repeat['brand_mentioned']) if comparable else None,
                          citation_same=(first['brand_cited'] == repeat['brand_cited']) if comparable else None))
    return pairs


def write_csv(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        raise ValueError('Нет результатов для записи')
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows({k: 'н/д' if v is None else v for k, v in r.items()} for r in rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', nargs='?', default='data/responses.csv')
    p.add_argument('output', nargs='?', default='results/summary.csv')
    args = p.parse_args()
    rows = read_rows(args.input)
    result = calculate(rows)
    write_csv(args.output, result)
    out = Path(args.output).parent
    (out / 'summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (out / 'repeats.json').write_text(json.dumps(paired(rows), ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{len(rows)} попыток; {sum(r["status"] == "ok" for r in rows)} успешных ответов')
    print(args.output)


if __name__ == '__main__':
    main()
