import argparse
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import yaml

from src.enrich.metadata import now, normalized, openalex_ids, select_fields
from src.process.dedupe import identity_keys
from src.store.db import connect, store_one

ROOT = Path(__file__).resolve().parents[2]
MAX_REQUESTS = 24
ROUTES = {'citations': 'cited_by_count:desc', 'relevance': 'relevance_score:desc'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS historical_discoveries (
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    query_id TEXT NOT NULL,
    route TEXT NOT NULL,
    openalex_id TEXT NOT NULL,
    query_json TEXT NOT NULL,
    result_rank INTEGER NOT NULL,
    fetched_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY(article_id, query_id, route, openalex_id)
);
"""


class DiscoveryError(Exception):
    pass


class SearchClient:
    def __init__(self, key=None):
        self.key = key
        self.calls = 0
        self.paused = False

    def search(self, params):
        if self.paused or self.calls >= MAX_REQUESTS:
            raise DiscoveryError('request_budget_or_provider_paused')
        query = dict(params)
        if self.key:
            query['api_key'] = self.key
        self.calls += 1
        time.sleep(0.4)
        try:
            request = Request('https://api.openalex.org/works?' + urlencode(query),
                              headers={'User-Agent': 'TheDailySignal/0.4', 'Accept': 'application/json'})
            with urlopen(request, timeout=15) as response:
                data = json.load(response)
        except HTTPError as exc:
            if exc.code in (401, 402, 403, 429):
                self.paused = True
            raise DiscoveryError(f'http_{exc.code}') from None
        except (URLError, OSError, ValueError):
            raise DiscoveryError('network_or_json_error') from None
        if not isinstance(data, dict) or not isinstance(data.get('results'), list):
            raise DiscoveryError('invalid_response')
        return data['results']


def load_config(path):
    config = yaml.safe_load(path.read_text(encoding='utf-8'))
    queries = config['queries']
    age = config['minimum_age_years']
    limit = config['results_per_route']
    if type(age) is not int or not 1 <= age <= 100:
        raise ValueError('minimum_age_years must be 1-100')
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('results_per_route must be 1-20')
    if not isinstance(queries, list) or not 1 <= len(queries) <= MAX_REQUESTS // len(ROUTES):
        raise ValueError('Configure 1-12 queries')
    seen = set()
    for q in queries:
        if not all(isinstance(q.get(k), str) and q[k].strip() for k in ('id', 'topic', 'search')):
            raise ValueError('Each query requires id, topic and search')
        if q['id'] in seen:
            raise ValueError('Duplicate query id')
        seen.add(q['id'])
    return config


def cutoff_date(age, today=None):
    today = today or date.today()
    try:
        return today.replace(year=today.year - age)
    except ValueError:
        return today.replace(year=today.year - age, day=28)


def parameters(query, route, cutoff, limit):
    return {
        'search.title_abstract_keywords': query['search'],
        'filter': f'to_publication_date:{cutoff.isoformat()},type:article|review|preprint|book-chapter|conference-paper,is_retracted:false,is_pulled:false',
        'sort': ROUTES[route],
        'per_page': limit,
        'page': 1,
    }


def abstract_text(index):
    if not isinstance(index, dict):
        return ''
    words = {}
    for word, positions in index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            continue
        for position in positions:
            if type(position) is int and 0 <= position < 20000:
                words[position] = word
    return ' '.join(words[p] for p in sorted(words))


def candidate(work, query, cutoff):
    if not isinstance(work, dict):
        raise ValueError('invalid_work')
    oid = work.get('id') or ''
    title = work.get('display_name') or work.get('title')
    if not isinstance(oid, str) or not re.fullmatch(r'https://openalex.org/W[0-9]+', oid):
        raise ValueError('invalid_openalex_id')
    if not isinstance(title, str) or not title.strip():
        raise ValueError('missing_title')
    if work.get('is_retracted') is True or work.get('is_pulled') is True:
        raise ValueError('integrity_flag')
    if work.get('is_paratext') is True or work.get('type') not in {
        'article', 'review', 'preprint', 'book-chapter', 'conference-paper'
    }:
        raise ValueError('unsupported_work_type')
    try:
        published = date.fromisoformat(work.get('publication_date') or '')
    except (TypeError, ValueError):
        raise ValueError('missing_or_invalid_date') from None
    if published > cutoff:
        raise ValueError('too_recent')
    ids = {}
    doi = normalized('doi', work.get('doi'))
    if doi and re.fullmatch(r'doi:10\.\d{4,9}/\S+', doi):
        ids['doi'] = doi.split(':', 1)[1]
    pmid = normalized('pmid', (work.get('ids') or {}).get('pmid'))
    if pmid:
        ids['pmid'] = pmid.split(':', 1)[1]
    arxiv = {key.split(':', 1)[1] for key in openalex_ids(work) if key.startswith('arxiv:')}
    if len(arxiv) == 1:
        ids['arxiv'] = arxiv.pop()
    ids['openalex'] = oid
    location = work.get('primary_location') or {}
    source = (location.get('source') or {}).get('display_name') or 'OpenAlex'
    return {
        'title': title.strip(), 'url': oid, 'source': source, 'topic': query['topic'],
        'content_type': 'research_paper', 'published_at': published.isoformat(),
        'description': abstract_text(work.get('abstract_inverted_index')),
        'identifiers': ids, 'discovered_via': 'openalex:historical:' + query['id'],
        'stream': 'foundational_candidate', 'collected_at': now().isoformat(),
    }


def store_candidate(db, record, work, query, route, params, rank):
    status = store_one(db, record)
    if status not in ('inserted', 'existing'):
        return status, None
    key = next(k for k in identity_keys(record) if k.startswith('url:'))
    aid = db.execute('SELECT article_id FROM aliases WHERE key=?', (key,)).fetchone()[0]
    evidence = select_fields(work, 'openalex')
    db.execute('''INSERT INTO historical_discoveries VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(article_id,query_id,route,openalex_id) DO UPDATE SET
        query_json=excluded.query_json,result_rank=excluded.result_rank,
        fetched_at=excluded.fetched_at,evidence_json=excluded.evidence_json''',
        (aid, query['id'], route, work['id'],
         json.dumps({'topic': query['topic'], **params}), rank, now().isoformat(),
         json.dumps(evidence, ensure_ascii=False)))
    return status, aid


def discover(db, client, queries, cutoff, limit):
    if len(queries) * len(ROUTES) > MAX_REQUESTS or not 1 <= limit <= 20:
        raise ValueError('Request or result budget exceeded')
    db.executescript(SCHEMA)
    report = {'cutoff': cutoff.isoformat(), 'routes': [], 'api_calls': 0,
              'inserted': 0, 'existing': 0, 'conflict': 0, 'rejected': 0}
    for query in queries:
        for route in ROUTES:
            params = parameters(query, route, cutoff, limit)
            result = {'query_id': query['id'], 'topic': query['topic'], 'route': route,
                      'parameters': params, 'status': 'ok', 'items': []}
            report['routes'].append(result)
            if client.paused:
                result['status'] = 'provider_paused'
                continue
            try:
                works = client.search(params)
            except DiscoveryError as exc:
                result['status'] = str(exc)
                continue
            for rank, work in enumerate(works[:limit], 1):
                item = {'rank': rank, 'openalex_id': work.get('id') if isinstance(work, dict) else None}
                try:
                    record = candidate(work, query, cutoff)
                    with db:
                        status, aid = store_candidate(db, record, work, query, route, params, rank)
                    item.update(status=status, article_id=aid, title=record['title'],
                                published_at=record['published_at'], citations=work.get('cited_by_count'),
                                fwci=work.get('fwci'), percentile=work.get('citation_normalized_percentile'))
                    report[status] += 1
                except (ValueError, TypeError, KeyError, AttributeError) as exc:
                    item.update(status='rejected', reason=str(exc))
                    report['rejected'] += 1
                result['items'].append(item)
    report['api_calls'] = client.calls
    report['database_total'] = db.execute('SELECT COUNT(*) FROM articles').fetchone()[0]
    report['unique_discovered'] = len({i['article_id'] for r in report['routes'] for i in r['items'] if i.get('article_id') is not None})
    return report


def main():
    parser = argparse.ArgumentParser(description='Discover historical research candidates (not foundational scores).')
    parser.add_argument('--db', type=Path, default=ROOT / 'data/signal.db')
    parser.add_argument('--config', type=Path, default=ROOT / 'config/historical_queries.yaml')
    parser.add_argument('--query', action='append', help='Select one or more configured query IDs')
    parser.add_argument('--limit', type=int, help='Results per route, 1-20')
    parser.add_argument('--smoke', action='store_true', help='One query, two results per route')
    args = parser.parse_args()
    try:
        config = load_config(args.config)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        parser.error(str(exc))
    queries = config['queries']
    if args.query:
        if set(args.query) - {q['id'] for q in queries}:
            parser.error('Unknown query ID')
        queries = [q for q in queries if q['id'] in args.query]
    limit = config['results_per_route'] if args.limit is None else args.limit
    if not 1 <= limit <= 20:
        parser.error('--limit must be 1-20')
    if args.smoke:
        queries, limit = queries[:1], min(limit, 2)
    if not args.db.is_file():
        parser.error('Database not found; run Phase 2 first.')
    db = connect(args.db)
    try:
        report = discover(db, SearchClient(os.getenv('OPENALEX_API_KEY')), queries,
                          cutoff_date(config['minimum_age_years']), limit)
    finally:
        db.close()
    path = args.db.with_suffix('.historical_report.json')
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    temp.replace(path)
    print(json.dumps({**{k: v for k, v in report.items() if k != 'routes'},
                      'routes': [{k: v for k, v in r.items() if k not in ('items', 'parameters')} for r in report['routes']]}, indent=2))
    print(f'Report: {path}')
    if not any(r['status'] == 'ok' for r in report['routes']):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
