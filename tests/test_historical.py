import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from src.discover.historical import (candidate, discover, cutoff_date, load_config, DiscoveryError)
from src.store.db import connect, store_one

QUERY = {'id': 'bci', 'topic': 'neurotechnology', 'search': 'brain computer interface'}
CUTOFF = date(2023, 12, 9)


def work(**updates):
    return dict({'id': 'https://openalex.org/W123', 'display_name': 'A foundational research candidate',
                 'doi': 'https://doi.org/10.1234/example', 'publication_date': '2010-01-01',
                 'type': 'article', 'is_retracted': False, 'is_pulled': False,
                 'cited_by_count': 200, 'fwci': 3.2,
                 'abstract_inverted_index': {'Brain': [0], 'interface': [1]}}, **updates)


class FakeClient:
    paused = False

    def __init__(self, results):
        self.results = results
        self.calls = 0

    def search(self, params):
        self.calls += 1
        if isinstance(self.results, Exception):
            raise self.results
        return self.results


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.db = connect(Path(self.folder.name) / 'signal.db')
        self.addCleanup(self.db.close)

    def test_discovery_and_repeat(self):
        client = FakeClient([work()])
        result = discover(self.db, client, [QUERY], CUTOFF, 5)
        self.assertEqual((result['inserted'], result['existing'], result['unique_discovered']), (1, 1, 1))
        self.assertEqual(result['api_calls'], 2)
        r2 = discover(self.db, FakeClient([work()]), [QUERY], CUTOFF, 5)
        self.assertEqual(r2['inserted'], 0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM historical_discoveries').fetchone()[0], 2)
        self.assertEqual(self.db.execute('SELECT foundational_score FROM assessments').fetchone(), (None,))

    def test_existing_daily_record(self):
        record = candidate(work(), QUERY, CUTOFF)
        record.update(url='https://doi.org/10.1234/example', stream='daily', discovered_via='pubmed')
        with self.db:
            store_one(self.db, record)
            self.db.execute('UPDATE assessments SET relevance_score=8')
        result = discover(self.db, FakeClient([work()]), [QUERY], CUTOFF, 5)
        self.assertEqual(result['inserted'], 0)
        saved = json.loads(self.db.execute('SELECT article_json FROM articles').fetchone()[0])
        self.assertEqual(saved['streams'], ['daily', 'foundational_candidate'])
        self.assertEqual(self.db.execute('SELECT relevance_score FROM assessments').fetchone()[0], 8)

    def test_rejection(self):
        records = [work(is_retracted=True), work(is_pulled=True),
                   work(publication_date='2026-12-01'), work(type='editorial'),
                   work(publication_date=None)]
        result = discover(self.db, FakeClient(records), [QUERY], CUTOFF, 5)
        self.assertEqual(result['rejected'], 10)
        self.assertEqual(result['database_total'], 0)

    def test_missing_metadata_retained(self):
        record = candidate(work(doi=None, fwci=None, is_retracted=None), QUERY, CUTOFF)
        self.assertEqual(record['identifiers']['openalex'], 'https://openalex.org/W123')
        self.assertEqual(record['description'], 'Brain interface')
        result = discover(self.db, FakeClient([work(doi=None, fwci=None, is_retracted=None)]), [QUERY], CUTOFF, 5)
        self.assertEqual(result['inserted'], 1)
        evidence = json.loads(self.db.execute('SELECT evidence_json FROM historical_discoveries').fetchone()[0])
        self.assertIsNone(evidence['fwci'])
        self.assertIsNone(evidence['is_retracted'])

    def test_conflict_no_evidence(self):
        record = candidate(work(), QUERY, CUTOFF)
        record['identifiers']['doi'] = '10.1234/other'
        with self.db:
            store_one(self.db, record)
        result = discover(self.db, FakeClient([work()]), [QUERY], CUTOFF, 5)
        self.assertEqual(result['conflict'], 2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM historical_discoveries').fetchone()[0], 0)

    def test_provider_error(self):
        result = discover(self.db, FakeClient(DiscoveryError('http_503')), [QUERY], CUTOFF, 5)
        self.assertEqual([r['status'] for r in result['routes']], ['http_503', 'http_503'])

    def test_provider_pause(self):
        class PausedClient(FakeClient):
            def search(self, params):
                self.calls += 1
                self.paused = True
                raise DiscoveryError('http_429')
        r = discover(self.db, PausedClient([]), [QUERY], CUTOFF, 5)
        self.assertEqual(r['api_calls'], 1)
        self.assertEqual([x['status'] for x in r['routes']], ['http_429', 'provider_paused'])

    def test_budget_and_config(self):
        with self.assertRaises(ValueError):
            discover(self.db, FakeClient([]), [QUERY] * 13, CUTOFF, 5)
        self.assertEqual(cutoff_date(3, date(2024, 2, 29)), date(2021, 2, 28))
        config = load_config(Path(__file__).resolve().parents[1] / 'config/historical_queries.yaml')
        self.assertEqual(len(config['queries']), 12)

    def test_result_limit(self):
        result = discover(self.db, FakeClient([work()] * 10), [QUERY], CUTOFF, 2)
        self.assertEqual(sum(len(r['items']) for r in result['routes']), 4)
