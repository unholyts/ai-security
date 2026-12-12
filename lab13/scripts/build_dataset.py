"""Свести сохранённые ответы и отдельную содержательную разметку в CSV."""
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse
from geo_audit import calculate, summarize, write_csv

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((ROOT/name).read_text(encoding='utf-8-sig'))


def csv_read(name):
    with (ROOT/name).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def main():
    queries={q['query_id']:q for q in load('data/queries.json')}
    annotations=load('data/annotations.json')
    facts={f['fact_id']:f for f in csv_read('data/facts.csv')}
    sources={s['source_id']:s for s in csv_read('data/sources.csv')}
    responses, claims, citation_audit, manifest = [], [], [], []
    used_annotations=set()
    paths=sorted((ROOT/'evidence').glob('*_chatgpt_*.json'))+sorted((ROOT/'evidence').glob('*_perplexity_*.json'))
    for path in paths:
        raw=json.loads(path.read_text(encoding='utf-8'))
        id=raw['id']; q=queries[raw['query_id']]
        a=annotations.get(id)
        if a:
            used_annotations.add(id)
        answer=raw.get('answer','')
        if raw['status']=='ok' and bool(re.search(r'effective|красавчик',answer,re.I)) != bool(a):
            raise ValueError(f'Требуется содержательная проверка упоминания: {id}')
        text_path=ROOT/'evidence'/f'{id}.txt'
        text_path.write_text(answer,encoding='utf-8')
        url_list=list(dict.fromkeys(x['url'] for x in raw.get('sources',[]) if x.get('url')))
        r=dict(query_id=q['query_id'],intent=q['intent'],system=raw['system'],run=raw['run'],
               status=raw['status'],brand_mentioned='',brand_cited='',claims_true='',claims_false='',claims_unknown='',
               checked_at=raw['checked_at'],language='ru',region='Омск в запросах; геолокация сервиса не установлена',
               authenticated=raw.get('authenticated',raw['system']=='perplexity'),
               search_mode=raw.get('search_mode','Поиск'),model_version=raw.get('model_version','не показана'),
               query=q['query'],answer_file=f'evidence/{id}.txt',evidence_file=f'evidence/{id}.json',
               conversation_url=raw.get('url',''),source_urls=json.dumps(url_list,ensure_ascii=False),
               owned_url=a.get('owned_url','') if a else '',
               annotation_note=a['citation_note'] if a else ('Компания не упомянута; общие советы и факты о других компаниях не оценивались.' if raw['status']=='ok' else raw.get('reason','')))
        if raw['status']=='ok':
            counts=Counter(c['verdict'] for c in a['claims']) if a else Counter()
            r.update(brand_mentioned=a['brand_mentioned'] if a else 0,brand_cited=a['brand_cited'] if a else 0,
                     claims_true=counts['true'],claims_false=counts['false'],claims_unknown=counts['unknown'])
            if a:
                for n,c in enumerate(a['claims'],1):
                    ids=c['fact_ids'].split(';')
                    if any(f not in facts for f in ids):
                        raise ValueError(f'Неизвестный факт: {id} {ids}')
                    comparison=list(dict.fromkeys(facts[f]['url'] for f in ids))
                    # Отдельная страница контактов уточняет географию другой компании.
                    if id=='N02_perplexity_1' and n==2:
                        comparison.append(sources['S08']['url'])
                    claims.append(dict(claim_id=f'{id}_c{n:02d}',query_id=q['query_id'],system=raw['system'],run=raw['run'],
                                       claim=c['claim'],verdict=c['verdict'],fact_ids=c['fact_ids'],
                                       comparison_urls=json.dumps(comparison,ensure_ascii=False),reason=c['reason'],
                                       checked_date='2026-12-12',answer_file=r['answer_file']))
                citation_audit.append(dict(observation_id=id,brand_cited=a['brand_cited'],
                                           candidate_urls=json.dumps([u for u in url_list if (urlparse(u).hostname or '').endswith('effective.dev')],ensure_ascii=False),
                                           accepted_url=a.get('owned_url',''),reason=a['citation_note']))
        responses.append(r)
        manifest.append(dict(file=f'evidence/{id}.json',sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                             answer_sha256=hashlib.sha256(text_path.read_bytes()).hexdigest()))
    if used_annotations!=set(annotations):
        raise ValueError('Разметка без ответа: '+str(set(annotations)-used_annotations))
    write_csv(ROOT/'data/responses.csv',responses)
    write_csv(ROOT/'data/claims.csv',claims)
    write_csv(ROOT/'data/citation_audit.csv',citation_audit)
    write_csv(ROOT/'results/evidence_manifest.csv',manifest)
    existing={(r['query_id'],r['system'],int(r['run'])):r for r in responses}
    coverage=[]
    for system in ('chatgpt','perplexity'):
        for run,ids in ((1,list(queries)),(2,load('configs/plan.json')['repeats'])):
            for qid in ids:
                record=existing.get((qid,system,run))
                coverage.append(dict(query_id=qid,system=system,run=run,
                                     state=record['status'] if record else 'not_run_quota',
                                     attempt_recorded=int(record is not None),
                                     note=record['annotation_note'] if record and record['status']!='ok' else
                                     ('' if record else 'Не отправлялся после сообщения о лимите Perplexity; не входит в число попыток.')))
    write_csv(ROOT/'results/coverage.csv',coverage)
    main_rows=[r for r in responses if int(r['run'])==1 and r['status']=='ok']
    common=set.intersection(*[{r['query_id'] for r in main_rows if r['system']==system} for system in ('chatgpt','perplexity')])
    common_summary=[dict(system=system,query_ids=','.join(sorted(common)),**summarize([r for r in main_rows if r['system']==system and r['query_id'] in common])) for system in ('chatgpt','perplexity')]
    write_csv(ROOT/'results/common_queries.csv',common_summary)
    sensitivity=[]
    for system in ('chatgpt','perplexity'):
        candidates=[r for r in main_rows if r['system']==system]
        direct=[r for r in candidates if json.loads(r['source_urls'])]
        sensitivity.append(dict(system=system,rule='Только ответы с извлечённым явным URL',**summarize(direct)))
    write_csv(ROOT/'results/url_sensitivity.csv',sensitivity)
    summary=calculate(responses)
    (ROOT/'results/summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    write_csv(ROOT/'results/summary.csv',summary)
    print(f'{len(responses)} попыток; {sum(r["status"]=="ok" for r in responses)} успешных ответов; {len(claims)} тезисов')
    print('План:',Counter(r['state'] for r in coverage))
    for r in summary:
        if r['system']=='ALL' and r['dimension']=='total':print(r)


if __name__=='__main__':
    main()
