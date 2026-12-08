import json
import tempfile
import unittest
from pathlib import Path
from src.enrich.metadata import run, lookup, LookupError
from src.store.db import connect, ingest


class FakeClient:
    def __init__(self, responses):
        self.responses = responses
        self.calls = 0
        self.disabled = set()

    def get(self, provider, key):
        self.calls += 1
        value = self.responses.get((provider, key))
        if isinstance(value, Exception):
            raise value
        return value


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'test.db'
        ingest(self.path, [dict(title='Example paper', source='PubMed',
                                url='https://pubmed.ncbi.nlm.nih.gov/123/',
                                collected_at='2026-12-08', identifiers={'pmid': '123', 'doi': '10.1234/test'}),
                           dict(title='Example blog', source='Blog',
                                url='https://example.org/blog', collected_at='2026-12-08')])
        self.db = connect(self.path)
        self.addCleanup(self.db.close)
        self.client = FakeClient({
            ('openalex', 'pmid:123'): {'id': 'https://openalex.org/W1', 'ids': {'pmid': 'https://pubmed.ncbi.nlm.nih.gov/123'}, 'doi': 'https://doi.org/10.1234/test', 'cited_by_count': 0, 'is_retracted': False},
            ('icite', 'pmid:123'): {'pmid': 123, 'doi': '10.1234/test', 'relative_citation_ratio': None}
        })

    def test_cache_and_assessment_unchanged(self):
        result = run(self.db, self.client)
        self.assertEqual(result['selected'], 1)
        self.assertEqual(result['skipped_no_identifier'], 1)
        self.assertEqual([r['status'] for r in result['results']], ['matched', 'matched'])
        self.assertEqual(self.client.calls, 2)
        run(self.db, self.client)
        self.assertEqual(self.client.calls, 2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM articles').fetchone()[0], 2)
        self.assertEqual(self.db.execute('SELECT foundational_score FROM assessments WHERE article_id=1').fetchone(), (None,))
        evidence = json.loads(self.db.execute("SELECT evidence_json FROM research_metadata WHERE provider='openalex'").fetchone()[0])
        self.assertEqual(evidence['cited_by_count'], 0)
        self.assertIsNone(evidence['fwci'])
        self.assertIs(evidence['is_retracted'], False)

    def test_icite_envelope(self):
        self.client.responses[("icite", "pmid:123")] = {"data": [{"pmid": 123}]}
        self.assertEqual(lookup(self.client, "icite", ["pmid:123"])[0], "matched")

    def test_conflict(self):
        self.client.responses[('icite', 'pmid:123')]['doi'] = '10.1234/other'
        self.assertEqual(lookup(self.client, 'icite', ['pmid:123', 'doi:10.1234/test'])[0], 'identity_conflict')

    def test_unverified(self):
        self.client.responses[('icite', 'pmid:123')] = {'pmid': 999}
        self.assertEqual(lookup(self.client, 'icite', ['pmid:123'])[0], 'identity_unverified')

    def test_arxiv_location(self):
        self.client.responses[('openalex', 'arxiv:1234.5678')] = {
            'locations': [{'landing_page_url': 'https://arxiv.org/abs/1234.5678v2'}]}
        self.assertEqual(lookup(self.client, 'openalex', ['arxiv:1234.5678'])[0], 'matched')

    def test_fallback(self):
        self.client.responses[('openalex', 'pmid:123')] = None
        self.client.responses[('openalex', 'doi:10.1234/test')] = {'doi': '10.1234/test'}
        self.assertEqual(lookup(self.client, 'openalex', ['pmid:123', 'doi:10.1234/test'])[:2], ('matched', 'doi:10.1234/test'))

    def test_provider_error_isolated(self):
        self.client.responses[('openalex', 'pmid:123')] = LookupError('http_503')
        result = run(self.db, self.client)
        self.assertEqual([r['status'] for r in result['results']], ['http_503', 'matched'])

    def test_refresh(self):
        run(self.db, self.client)
        run(self.db, self.client, refresh=True)
        self.assertEqual(self.client.calls, 4)

    def test_limit(self):
        ingest(self.path, [dict(title='Another paper', source='PubMed', url='https://pubmed.ncbi.nlm.nih.gov/456/', collected_at='2026-12-08')])
        self.assertEqual(run(self.db, self.client, limit=1)['selected'], 1)
        self.assertEqual(run(self.db, self.client, limit=1)['results'][0]['article_id'], 3)
