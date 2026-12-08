import tempfile
import unittest
from pathlib import Path
from src.store.db import ingest, connect
from src.process.dedupe import identity_keys


def record(**updates):
    return dict({'title': 'A sufficiently long research article title', 'url': 'https://example.org/a', 'source': 'Journal', 'topic': 'ai_ml', 'collected_at': '2026-11-30T00:00:00+00:00', 'stream': 'archive', 'identifiers': {'doi': '10.1/example'}, 'discovered_via': 'first'}, **updates)


class StorageTests(unittest.TestCase):
    def test_repeat_and_merge(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'test.db'
            a = record()
            b = record(url='https://doi.org/10.1/example', discovered_via='second', stream='daily', description='Abstract')
            self.assertEqual(ingest(p, [a, b])['inserted'], 1)
            self.assertEqual(ingest(p, [a, b])['inserted'], 0)
            db = connect(p)
            import json
            saved = json.loads(db.execute('SELECT article_json FROM articles').fetchone()[0])
            self.assertEqual(saved['streams'], ['daily', 'foundational_candidate'])
            self.assertEqual(saved['discovery_routes'], ['first', 'second'])
            self.assertEqual(db.execute('SELECT classification, foundational_score FROM assessments').fetchone(), (None, None))
            db.close()

    def test_arxiv_versions(self):
        self.assertIn('arxiv:1234.5678', identity_keys(record(url='https://arxiv.org/abs/1234.5678v2', identifiers={})))

    def test_conflicting_identifiers(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'test.db'
            self.assertEqual(ingest(p, [record(), record(identifiers={'doi': '10.1/other'})])['conflict'], 1)

    def test_different_dois_same_title(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'test.db'
            self.assertEqual(ingest(p, [record(), record(url='https://example.org/b', identifiers={'doi': '10.1/other'})])['inserted'], 2)

    def test_title_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'test.db'
            self.assertEqual(ingest(p, [record(identifiers={}), record(url='https://example.org/b', identifiers={})])['inserted'], 1)
