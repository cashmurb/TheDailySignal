import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, unquote


def normalize_title(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def normalize_url(value):
    p = urlsplit(value.strip())
    if p.scheme.lower() not in {'http', 'https'} or not p.netloc:
        raise ValueError(f'Invalid article URL: {value}')
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith('utm_') and k.lower() not in {'fbclid', 'gclid'}]
    return urlunsplit(('https', p.netloc.lower(), p.path.rstrip('/') or '/', urlencode(query), ''))


def identity_keys(article):
    url = normalize_url(article['url'])
    ids = dict(article.get('identifiers') or {})
    p = urlsplit(url)
    if p.hostname in {'doi.org', 'dx.doi.org'}:
        ids.setdefault('doi', unquote(p.path.lstrip('/')))
    if p.hostname == 'pubmed.ncbi.nlm.nih.gov' and p.path.strip('/').isdigit():
        ids.setdefault('pmid', p.path.strip('/'))
    if p.hostname in {'arxiv.org', 'www.arxiv.org'} and p.path.startswith(('/abs/', '/pdf/')):
        ids.setdefault('arxiv', p.path.split('/', 2)[-1].removesuffix('.pdf'))
    keys = {'url:' + url}
    for kind in ('doi', 'pmid', 'arxiv'):
        value = str(ids.get(kind) or '').strip().lower()
        if kind == 'doi':
            value = re.sub(r'^(https?://(?:dx\.)?doi\.org/|doi:\s*)', '', value)
        if kind == 'arxiv':
            value = re.sub(r'v\d+$', '', value)
        if value:
            keys.add(kind + ':' + value)
    return keys


def compatible(keys):
    return all(sum(k.startswith(kind + ':') for k in keys) <= 1
               for kind in ('doi', 'pmid', 'arxiv'))
