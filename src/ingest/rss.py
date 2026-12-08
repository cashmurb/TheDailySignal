from datetime import datetime, timezone, timedelta
import feedparser
from src.models import Article, plain_text


def collect(client, source, days=7, limit=20, archive_limit=0):
    feed = feedparser.parse(client.get(source['feed_url']))
    if not feed.version:
        raise ValueError('Not a recognized feed')
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    daily, archive = [], []
    for entry in feed.entries:
        title = plain_text(entry.get('title'))
        url = entry.get('link', '')
        if not title or not url.startswith(('https://', 'http://')):
            continue
        parsed = entry.get('published_parsed') or entry.get('updated_parsed')
        try:
            date = datetime(*parsed[:6], tzinfo=timezone.utc) if parsed else None
        except (ValueError, TypeError, OverflowError):
            date = None
        recent = date is not None and cutoff <= date <= now and not source.get('foundational_only', False)
        stream = 'daily' if recent else 'foundational_candidate'
        if not recent and not source.get('archive'):
            continue
        article = Article(title, url, source['name'], source['topic'],
                          'research_paper' if source['id'] in {'s09', 's12', 's29'} else 'article',
                          date.isoformat() if date else None,
                          plain_text(entry.get('summary', '')), discovered_via=source['id'], stream=stream)
        (daily if recent else archive).append(article)
    daily.sort(key=lambda a: a.published_at or '', reverse=True)
    archive.sort(key=lambda a: a.published_at or '', reverse=True)
    return daily[:limit] + archive[:archive_limit]
