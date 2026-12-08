import argparse
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from src.store.db import connect

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = """
CREATE TABLE IF NOT EXISTS research_metadata (
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    identity_json TEXT NOT NULL,
    status TEXT NOT NULL,
    lookup_id TEXT,
    fetched_at TEXT NOT NULL,
    evidence_json TEXT,
    PRIMARY KEY(article_id, provider)
);
"""


def now():
    return datetime.now(timezone.utc)


class LookupError(Exception):
    pass


class Client:
    def __init__(self, key=None):
        self.key = key
        self.disabled = set()
        self.calls = 0

    def get(self, provider, identifier):
        if provider in self.disabled:
            raise LookupError('provider_paused')
        if provider == 'openalex':
            url = 'https://api.openalex.org/works/' + quote(identifier, safe=':/')
            if self.key:
                url += '?' + urlencode({'api_key': self.key})
        else:
            url = 'https://icite.od.nih.gov/api/pubs/' + quote(identifier.split(':', 1)[1])
        self.calls += 1
        time.sleep(0.35)
        try:
            with urlopen(Request(url, headers={'User-Agent': 'TheDailySignal/0.3', 'Accept': 'application/json'}), timeout=15) as response:
                data = json.load(response)
                if not isinstance(data, dict):
                    raise LookupError('invalid_response')
                return data
        except HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (401, 403, 429):
                self.disabled.add(provider)
            raise LookupError(f'http_{exc.code}') from None
        except (URLError, OSError, ValueError):
            raise LookupError('network_or_json_error') from None


def normalized(kind, value):
    if value is None:
        return None
    value = str(value).strip().lower()
    if kind == 'doi':
        value = re.sub(r'^(https?://(?:dx\.)?doi\.org/|doi:\s*)', '', value)
    elif kind == 'pmid':
        value = value.rstrip('/').split('/')[-1]
        if not value.isdigit():
            return None
    else:
        value = re.sub(r'^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/', '', value)
        value = re.sub(r'\.pdf$', '', value)
        value = re.sub(r'v\d+$', '', value)
    return kind + ':' + value if value else None


def openalex_ids(data):
    ids = data.get('ids') or {}
    keys = {normalized('doi', data.get('doi')), normalized('doi', ids.get('doi')),
            normalized('pmid', ids.get('pmid'))}
    for location in data.get('locations') or []:
        doi = location.get('doi')
        keys.add(normalized('doi', doi))
        for field in ('landing_page_url', 'pdf_url'):
            url = location.get(field) or ''
            if urlsplit(url).hostname in ('arxiv.org', 'www.arxiv.org'):
                keys.add(normalized('arxiv', url))
    for key in list(keys):
        if key and key.startswith('doi:10.48550/arxiv.'):
            keys.add(normalized('arxiv', key.split('arxiv.', 1)[1]))
    return keys - {None}


def select_fields(data, provider):
    if provider == 'openalex':
        fields = ('id', 'doi', 'ids', 'display_name', 'publication_year', 'publication_date',
                  'type', 'cited_by_count', 'fwci', 'citation_normalized_percentile',
                  'is_retracted', 'is_pulled', 'pull_notice_works', 'is_paratext', 'primary_location', 'locations',
                  'authorships', 'primary_topic', 'referenced_works_count')
    else:
        fields = ('pmid', 'doi', 'title', 'year', 'journal', 'authors', 'is_research_article',
                  'relative_citation_ratio', 'nih_percentile', 'citation_count',
                  'citations_per_year', 'provisional')
    return {field: data.get(field) for field in fields}


def lookup(client, provider, identifiers):
    order = ('pmid', 'doi', 'arxiv') if provider == 'openalex' else ('pmid',)
    candidates = [key for kind in order for key in identifiers if key.startswith(kind + ':')]
    if not candidates:
        return 'not_applicable', None, None
    for key in candidates:
        try:
            data = client.get(provider, key)
        except LookupError as exc:
            return str(exc), key, None
        if data is None:
            continue
        if provider == 'icite' and 'data' in data:
            rows = data['data']
            if not isinstance(rows, list):
                return 'invalid_response', key, None
            if not rows:
                continue
            if len(rows) != 1 or not isinstance(rows[0], dict):
                return 'identity_unverified', key, None
            data = rows[0]
        if provider == 'openalex':
            remote = openalex_ids(data)
        else:
            remote = {normalized('pmid', data.get('pmid')), normalized('doi', data.get('doi'))} - {None}
        if key not in remote:
            return 'identity_unverified', key, None
        for kind in ('pmid', 'doi', 'arxiv'):
            local_kind = {k for k in identifiers if k.startswith(kind + ':')}
            remote_kind = {k for k in remote if k.startswith(kind + ':')}
            if local_kind and remote_kind and not local_kind <= remote_kind:
                return 'identity_conflict', key, None
        return 'matched', key, select_fields(data, provider)
    return 'not_found', candidates[-1], None


def run(db, client, limit=10, refresh=False, article_ids=None):
    db.executescript(SCHEMA)
    report = {'selected': 0, 'skipped_cached': 0, 'skipped_no_identifier': 0, 'skipped_provider_paused': 0, 'results': []}
    articles = db.execute('SELECT id, title FROM articles ORDER BY id').fetchall()
    for aid, title in articles:
        if article_ids and aid not in article_ids:
            continue
        ids = sorted(k for (k,) in db.execute('SELECT key FROM aliases WHERE article_id=?', (aid,))
                     if k.startswith(('doi:', 'pmid:', 'arxiv:')))
        if not ids:
            report['skipped_no_identifier'] += 1
            continue
        fingerprint = json.dumps(ids)
        pending = []
        for provider in ('openalex', 'icite'):
            if provider == 'icite' and not any(k.startswith('pmid:') for k in ids):
                continue
            row = db.execute('SELECT identity_json,status,fetched_at FROM research_metadata WHERE article_id=? AND provider=?',
                             (aid, provider)).fetchone()
            if row and not refresh and row[0] == fingerprint:
                ttl = 30 if row[1] == 'matched' else 1
                if now() - datetime.fromisoformat(row[2]) < timedelta(days=ttl):
                    continue
            if provider in client.disabled:
                report['skipped_provider_paused'] += 1
            else:
                pending.append(provider)
        if not pending:
            if not client.disabled:
                report['skipped_cached'] += 1
            continue
        if report['selected'] >= limit:
            break
        report['selected'] += 1
        for provider in pending:
            if provider in client.disabled:
                report['skipped_provider_paused'] += 1
                continue
            try:
                status, key, evidence = lookup(client, provider, ids)
            except (TypeError, AttributeError, ValueError, KeyError):
                status, key, evidence = 'invalid_response', None, None
            with db:
                db.execute('''INSERT INTO research_metadata VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(article_id,provider) DO UPDATE SET identity_json=excluded.identity_json,
                    status=excluded.status,lookup_id=excluded.lookup_id,fetched_at=excluded.fetched_at,
                    evidence_json=excluded.evidence_json''',
                    (aid, provider, fingerprint, status, key, now().isoformat(),
                     json.dumps(evidence, ensure_ascii=False) if evidence is not None else None))
            report['results'].append({'article_id': aid, 'title': title, 'provider': provider,
                                      'status': status, 'lookup_id': key, 'evidence': evidence})
    report['api_calls'] = client.calls
    report['providers_paused'] = sorted(client.disabled)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', type=Path, default=ROOT / 'data/signal.db')
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--article-id', type=int, action='append')
    args = parser.parse_args()
    if not 1 <= args.limit <= 20:
        parser.error('--limit must be 1-20')
    if not args.db.is_file():
        parser.error('Database not found; run Phase 2 first.')
    db = connect(args.db)
    try:
        report = run(db, Client(os.getenv('OPENALEX_API_KEY')), args.limit, args.refresh, args.article_id)
    finally:
        db.close()
    path = args.db.with_suffix('.metadata_report.json')
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    counts = {}
    for item in report['results']:
        key = item['provider'] + ':' + item['status']
        counts[key] = counts.get(key, 0) + 1
    print(json.dumps({**{k: v for k, v in report.items() if k != 'results'}, 'statuses': counts}, indent=2))
    print(f'Report: {path}')


if __name__ == '__main__':
    main()
