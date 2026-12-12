"""Синтетические проверки контракта анализатора; не данные GEO-аудита."""
import csv
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from geo_audit import REQUIRED, read_rows, calculate, summarize, paired, write_csv


def row(**kw):
    r = dict(query_id='N01', intent='брендовый', system='A', run='1', status='ok',
             brand_mentioned='1', brand_cited='1', claims_true='2', claims_false='0', claims_unknown='0')
    r.update(kw)
    return r


class AnalyzerTests(unittest.TestCase):
    def write(self, records, fields=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'data.csv'
        with path.open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=fields or list(records[0]), extrasaction='ignore')
            w.writeheader()
            w.writerows(records)
        return path

    def test_training_example_two_totals_and_export(self):
        records = [row(), row(query_id='N02', brand_cited='0', claims_true='1', claims_false='1'),
                   row(query_id='I01', intent='информационный', brand_mentioned='0', brand_cited='0', claims_true='1', claims_unknown='1'),
                   row(system='B'), row(system='B', query_id='N02', brand_mentioned='0', brand_cited='0', claims_true='0', claims_unknown='1'),
                   row(system='B', query_id='I01', status='unavailable', brand_mentioned='', brand_cited='', claims_true='', claims_false='', claims_unknown='')]
        path = self.write(records)
        summary = calculate(read_rows(path))
        self.assertEqual(len([s for s in summary if s['dimension']=='total' and s['system']!='ALL']), 2)
        write_csv(path.parent / 'summary.csv', summary)
        self.assertTrue((path.parent / 'summary.csv').is_file())

    def test_missing_query_id(self):
        with self.assertRaisesRegex(ValueError, 'query_id'):
            read_rows(self.write([row()], sorted(REQUIRED - {'query_id'})))

    def test_duplicate(self):
        with self.assertRaisesRegex(ValueError, 'Повтор'):
            read_rows(self.write([row(), row()]))

    def test_unavailable_denominator(self):
        bad = row(query_id='N02', status='unavailable', brand_mentioned='', brand_cited='', claims_true='', claims_false='', claims_unknown='')
        s = summarize(read_rows(self.write([row(), bad])))
        self.assertEqual((s['attempts'],s['answered'],s['completion_pct'],s['mention_pct']), (2,1,50.0,100.0))

    def test_all_unavailable_is_null(self):
        bad = row(status='unavailable', brand_mentioned='', brand_cited='', claims_true='', claims_false='', claims_unknown='')
        s = summarize(read_rows(self.write([bad])))
        self.assertIsNone(s['mention_pct'])
        self.assertIsNone(s['verified_claim_pct'])
        self.assertEqual(s['completion_pct'], 0)

    def test_repeats_separate_and_changed_citation(self):
        r = [row(), row(run='2', brand_cited='0')]
        s = calculate(r)
        self.assertEqual({x['series'] for x in s}, {'main','repeat'})
        self.assertFalse(paired(r)[0]['citation_same'])

    def test_invalid_flag_and_negative_count(self):
        for kw in ({'brand_cited':'2'}, {'claims_false':'-1'}, {'run':'0'}):
            with self.assertRaises(ValueError):
                read_rows(self.write([row(**kw)]))

    def test_empty_input(self):
        with self.assertRaisesRegex(ValueError, 'пуста'):
            read_rows(self.write([], sorted(REQUIRED)))


if __name__ == '__main__':
    unittest.main()
