import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from src.process.preselect import evaluate, choose, run, load_policy, ROOT
from src.store.db import connect, store_one
from src.discover.historical import SCHEMA


class PreselectionTests(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy(ROOT / 'config/preselection_policy.yaml')
        self.now = datetime(2026, 12, 9, tzinfo=timezone.utc)

    def snapshot(self, evidence, provider='openalex', days=0):
        return dict(provider=provider, origin='metadata', valid=True,
                    fetched_at=(self.now - timedelta(days=days)).isoformat(), evidence=evidence)

    def evaluate(self, *snapshots):
        return evaluate({}, snapshots, self.policy, self.now)

    def test_missing_zero_and_percentile(self):
        self.assertEqual(self.evaluate()['priority'], 'unknown')
        self.assertEqual(self.evaluate(self.snapshot({'fwci': 0}))['priority'], 'standard')
        self.assertEqual(self.evaluate(self.snapshot({'citation_normalized_percentile': {'value': .95}}))['priority'], 'high')
        self.assertEqual(self.evaluate(self.snapshot({'cited_by_count': 99999}))['priority'], 'unknown')

    def test_old_and_latest(self):
        self.assertEqual(self.evaluate(self.snapshot({'fwci': 5}, days=31))['priority'], 'unknown')
        self.assertEqual(self.evaluate(self.snapshot({'fwci': 5}, days=2), self.snapshot({'fwci': 0}))['priority'], 'standard')

    def test_integrity_and_conflict(self):
        self.assertEqual(self.evaluate(self.snapshot({'is_retracted': True}, days=99),
                                       self.snapshot({'fwci': 5}))['priority'], 'excluded')
        self.assertEqual(self.evaluate(self.snapshot({'id': 'W1'}), self.snapshot({'id': 'W2'}))['priority'], 'review')

    def test_icite(self):
        self.assertEqual(self.evaluate(self.snapshot({'relative_citation_ratio': 5, 'provisional': True}, 'icite'))['priority'], 'unknown')
        self.assertEqual(self.evaluate(self.snapshot({'relative_citation_ratio': 5, 'provisional': False, 'is_research_article': True}, 'icite'))['priority'], 'high')

    def test_selection(self):
        rows = [dict(article_id=i, priority='high' if i < 9 else 'unknown',
                     topics=[self.policy['topics'][i % 4]], selected_rank=None) for i in range(1, 13)]
        selected = choose(rows, self.policy, 8)
        self.assertEqual(len(selected), 8)
        self.assertEqual(len({r['article_id'] for r in selected}), 8)
        self.assertEqual(len({r['selection_topic'] for r in selected}), 4)
        self.assertEqual(sum(r['priority'] == 'unknown' for r in selected), 2)

    def test_storage_repeat_and_blog(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = connect(Path(tmp) / 'signal.db')
            db.executescript(SCHEMA)
            for i, kind in enumerate(('research_paper', 'article')):
                store_one(db, dict(title=f'Example article {i}', source='test', url=f'https://example.org/{i}',
                                  collected_at=self.now.isoformat(), content_type=kind,
                                  topic='neurotechnology', stream='foundational_candidate'))
            for route in ('citations', 'relevance'):
                db.execute('INSERT INTO historical_discoveries VALUES(?,?,?,?,?,?,?,?)',
                           (1, 'adaptive_dbs', route, 'W1', '{"topic":"neurotechnology"}', 1,
                            self.now.isoformat(), '{"id":"W1","fwci":3}'))
            db.execute("UPDATE assessments SET relevance_score=8 WHERE article_id=1")
            before = db.execute('SELECT * FROM assessments').fetchall()
            db.commit()
            a = run(db, self.policy, now=self.now)
            b = run(db, self.policy, now=self.now)
            self.assertEqual(a, b)
            self.assertEqual(a['shortlist'], [1])
            self.assertEqual(len(a['items'][0]['snapshots']), 2)
            self.assertEqual(db.execute('SELECT * FROM assessments').fetchall(), before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM preselection').fetchone()[0], 1)
            db.close()
