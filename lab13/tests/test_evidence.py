"""Согласованность опубликованного корпуса, разметки и рассчитанных файлов."""
import csv
import json
import unittest
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def read(name):
    with (ROOT/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


class EvidenceTests(unittest.TestCase):
    def test_answers_and_claim_counts(self):
        rows=read('data/responses.csv');claims=read('data/claims.csv')
        seen=set()
        for r in rows:
            key=r['query_id'],r['system'],r['run']
            self.assertNotIn(key,seen);seen.add(key)
            raw=json.loads((ROOT/r['evidence_file']).read_text('utf-8'))
            self.assertEqual(raw['answer'],(ROOT/r['answer_file']).read_text('utf-8'))
            self.assertEqual(str(raw['run']),r['run'])
            self.assertEqual(raw['query_id'],r['query_id'])
            self.assertEqual(raw['status'],r['status'])
            if r['status']=='ok':
                c=Counter(x['verdict'] for x in claims if (x['query_id'],x['system'],x['run'])==key)
                for v in ('true','false','unknown'):self.assertEqual(int(r['claims_'+v]),c[v])
                if r['brand_cited']=='1':
                    self.assertIn(r['owned_url'],json.loads(r['source_urls']))
                    self.assertTrue(r['owned_url'].startswith('https://www.effective.dev/ru/'))
            else:self.assertEqual(r['claims_true'],'')

    def test_plan_and_attempts_are_distinct(self):
        coverage=read('results/coverage.csv');responses=read('data/responses.csv')
        self.assertEqual(len(coverage),50)
        self.assertEqual(sum(int(c['attempt_recorded']) for c in coverage),len(responses))
        self.assertEqual(sum(c['state']=='ok' for c in coverage),sum(r['status']=='ok' for r in responses))
        self.assertTrue(all(c['attempt_recorded']=='0' for c in coverage if c['state']=='not_run_quota'))

    def test_twenty_queries_five_intents(self):
        q=read('data/queries.csv')
        self.assertEqual(len(q),20)
        self.assertEqual(sorted(Counter(r['intent'] for r in q).values()),[4]*5)
        for r in read('data/responses.csv'):
            self.assertEqual(r['query'],next(x['query'] for x in q if x['query_id']==r['query_id']))

    def test_facts_and_checks_link_to_public_sources(self):
        sources={s['source_id']:s for s in read('data/sources.csv')}
        facts={f['fact_id']:f for f in read('data/facts.csv')}
        self.assertGreaterEqual(len(facts),10)
        for f in facts.values():
            self.assertIn(f['source_id'],sources)
            self.assertEqual(f['url'],sources[f['source_id']]['url'])
        for c in read('data/claims.csv'):
            for id in c['fact_ids'].split(';'):self.assertIn(id,facts)
            self.assertIn(c['verdict'],{'true','false','unknown'})
            self.assertTrue(c['reason'])


if __name__=='__main__':unittest.main()
