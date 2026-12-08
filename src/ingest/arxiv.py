from datetime import datetime, timezone, timedelta
import xml.etree.ElementTree as ET
from src.models import Article

NS = {'a': 'http://www.w3.org/2005/Atom', 'o': 'http://a9.com/-/spec/opensearch/1.1/'}


def parse_articles(data, topic, query_name):
    root = ET.fromstring(data)
    if root.tag != '{http://www.w3.org/2005/Atom}feed':
        raise ValueError('Invalid arXiv feed')
    articles = []
    for entry in root.findall('a:entry', NS):
        url = entry.findtext('a:id', '', NS)
        if 'api/errors' in url:
            raise ValueError(entry.findtext('a:summary', 'arXiv error', NS))
        title = ' '.join(entry.findtext('a:title', '', NS).split())
        if not title or not url:
            continue
        identifier = url.split('/abs/')[-1]
        articles.append(Article(title, url.replace('http://', 'https://', 1), 'arXiv', topic,
                                'preprint', entry.findtext('a:published', None, NS),
                                ' '.join(entry.findtext('a:summary', '', NS).split()),
                                {'arxiv': identifier}, query_name))
    return articles, int(root.findtext('o:totalResults', str(len(articles)), NS))


def collect(client, query, topic, query_name, days=7, limit=20):
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    query = f'({query}) AND submittedDate:[{start:%Y%m%d%H%M} TO {now:%Y%m%d%H%M}]'
    data = client.get('https://export.arxiv.org/api/query', {'search_query': query,
                      'max_results': limit, 'sortBy': 'submittedDate', 'sortOrder': 'descending'}, 'arxiv', 3.1)
    return parse_articles(data, topic, query_name)
