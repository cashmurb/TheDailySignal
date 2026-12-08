import argparse
import json
from dataclasses import asdict
from pathlib import Path
import yaml
from src.http import Client
from src.store.db import ingest
from src.ingest import rss, pubmed, arxiv

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--archive', action='store_true')
    parser.add_argument('--limit', type=int, default=20)
    args = parser.parse_args()
    if not 1 <= args.limit <= 100:
        parser.error('--limit must be between 1 and 100')
    sources = yaml.safe_load((ROOT / 'config/sources.yaml').read_text(encoding='utf-8'))['sources']
    queries = yaml.safe_load((ROOT / 'config/queries.yaml').read_text(encoding='utf-8'))
    client, articles, report = Client(), [], []
    days = queries['lookback_days']
    limit = min(args.limit, 5) if args.smoke else args.limit

    def run(name, collector):
        try:
            items, total = collector()
            articles.extend(items)
            result = {'name': name, 'status': 'ok', 'collected': len(items), 'available': total}
        except Exception as error:
            result = {'name': name, 'status': 'failed', 'error': str(error)}
        report.append(result)
        print(json.dumps(result, ensure_ascii=True), flush=True)

    enabled = {s['id'] for s in sources if s['enabled']}
    for source in sources:
        if not source['enabled'] or (args.smoke and source['id'] != 's16'):
            continue
        if source.get('feed_url') and (source['method'] == 'rss' or source.get('archive')):
            def fetch_feed():
                items = rss.collect(client, source, days, limit, (limit if args.archive else min(limit, 5)) if source.get('archive') and not args.smoke else 0)
                return items, None
            run(source['name'], fetch_feed)
        elif source['method'] == 'pubmed_journal' and 's33' in enabled:
            run(source['name'], lambda: pubmed.collect(client, source['query'], source['topic'], source['id'], days, limit))
    for name, query in queries['pubmed'].items():
        if 's33' not in enabled or (args.smoke and name != 'adaptive_dbs'):
            continue
        topic = 'biotech' if name in {'biomedical_sensors', 'biotech'} else 'neurotechnology'
        run('pubmed:' + name, lambda: pubmed.collect(client, query, topic, name, days, limit))
    for name, query in queries['arxiv'].items():
        if 's34' not in enabled or (args.smoke and name != 'mlops'):
            continue
        topic = {'neural_computation': 'neurotechnology', 'mlops': 'devops_mlops'}.get(name, 'ai_ml')
        run('arxiv:' + name, lambda: arxiv.collect(client, query, topic, name, days, limit))
    folder = ROOT / 'data'
    folder.mkdir(exist_ok=True)
    prefix = 'smoke_' if args.smoke else ''
    for filename, data in [('articles.json', [asdict(a) for a in articles]), ('collection_report.json', report)]:
        path = folder / (prefix + filename)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
        tmp.replace(path)
    print(f'Collected {len(articles)} records (before deduplication). Output: {folder}')
    if not report or all(r['status'] == 'failed' for r in report):
        raise SystemExit(1)
    if not args.smoke:
        stored = ingest(folder / 'signal.db', [asdict(a) for a in articles])
        (folder / 'storage_report.json').write_text(json.dumps(stored, indent=2, ensure_ascii=False), encoding='utf-8')
        print(json.dumps({k: v for k, v in stored.items() if k != 'unresolved'}, ensure_ascii=True))


if __name__ == '__main__':
    main()
