import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

try:
    from src.ingest import rss
except ModuleNotFoundError as exc:
    if exc.name != 'feedparser':
        raise
    rss = None


@unittest.skipIf(rss is None, 'feedparser not installed')
class FoundationalTests(unittest.TestCase):
    def test_old_and_recent(self):
        entries = [dict(title='Old', link='https://example.org/old', published_parsed=(1960, 1, 1, 0, 0, 0)),
                   dict(title='New', link='https://example.org/new', published_parsed=datetime.now(timezone.utc).utctimetuple())]
        source = dict(id='test', name='Test', topic='ai_ml', feed_url='https://example.org/feed', archive=True, foundational_only=True)
        with patch.object(rss.feedparser, 'parse', return_value=SimpleNamespace(version='rss20', entries=entries)):
            records = rss.collect(SimpleNamespace(get=lambda url: b''), source, archive_limit=5)
        self.assertEqual([r.stream for r in records], ['foundational_candidate', 'foundational_candidate'])
        self.assertTrue(records[1].published_at.startswith('1960-01-01'))
