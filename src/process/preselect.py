import argparse
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

import yaml
from src.store.db import connect
from src.enrich.metadata import SCHEMA as METADATA_SCHEMA
from src.discover.historical import SCHEMA as DISCOVERY_SCHEMA

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = """
CREATE TABLE IF NOT EXISTS preselection (
    article_id INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    priority TEXT NOT NULL,
    selected_rank INTEGER,
    policy_version TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL
);
"""


def number(value, maximum=math.inf):
    return (value if type(value) in (int, float) and math.isfinite(value)
            and 0 <= value <= maximum else None)


def load_policy(path):
    p = yaml.safe_load(Path(path).read_text(encoding='utf-8'))
    if not isinstance(p, dict) or not isinstance(p.get('version'), str):
        raise ValueError('Invalid policy version')
    for key in ('limit', 'max_evidence_age_days'):
        if type(p.get(key)) is not int or p[key] < 1:
            raise ValueError('Invalid ' + key)
    if number(p.get('exploration_fraction'), 1) is None:
        raise ValueError('Invalid exploration fraction')
    for k in ('percentile', 'fwci', 'rcr'):
        if number(p['thresholds'][k], 1 if k == 'percentile' else math.inf) is None:
            raise ValueError('Invalid threshold ' + k)
    if not p['topics'] or len(set(p['topics'])) != len(p['topics']):
        raise ValueError('Invalid topic list')
    return p


def fresh(snapshot, cutoff, now):
    try:
        stamp = datetime.fromisoformat(snapshot['fetched_at'])
        return cutoff <= stamp <= now
    except (ValueError, TypeError):
        return False


def evaluate(article, snapshots, policy, now):
    cutoff = now - timedelta(days=policy['max_evidence_age_days'])
    reasons = []
    valid = [s for s in snapshots if s['valid']]
    oa = [s for s in valid if s['provider'] == 'openalex']
    ids = {s['evidence'].get('id') for s in oa if s['evidence'].get('id')}
    blocked = any(s['evidence'].get(k) is True for s in oa
                  for k in ('is_retracted', 'is_pulled', 'is_paratext'))
    metrics = {}
    provenance = {}
    for provider, fields in (
        ('openalex', [('percentile', 'citation_normalized_percentile', 1),
                      ('fwci', 'fwci', math.inf)]),
        ('icite', [('rcr', 'relative_citation_ratio', math.inf)]),
    ):
        candidates = [s for s in valid if s['provider'] == provider and fresh(s, cutoff, now)]
        if not candidates:
            continue
        latest = max(candidates, key=lambda s: (s['fetched_at'], s['origin'] == 'metadata', s['origin']))
        e = latest['evidence']
        provenance[provider] = latest
        for name, key, maximum in fields:
            if provider == 'icite' and (e.get('provisional') is not False or e.get('is_research_article') is not True):
                continue
            raw = e.get(key)
            if name == 'percentile' and isinstance(raw, dict):
                raw = raw.get('value')
            value = number(raw, maximum)
            if value is not None:
                metrics[name] = value
    hits = sorted(k for k, value in metrics.items() if value >= policy['thresholds'][k])
    conflict = len(ids) > 1 or any(s.get('status') == 'identity_conflict' for s in snapshots)
    if blocked:
        priority = 'excluded'
        reasons.append('provider_integrity_or_paratext_flag')
    elif conflict:
        priority = 'review'
        reasons.append('identity_conflict')
    elif hits:
        priority = 'high'
        reasons.extend('threshold_met:' + k for k in hits)
    elif metrics:
        priority = 'standard'
        reasons.append('known_metrics_below_threshold')
    else:
        priority = 'unknown'
        reasons.append('no_usable_current_normalized_metric')
    integrity = provenance.get('openalex', {}).get('evidence', {})
    if not all(integrity.get(k) is False for k in ('is_retracted', 'is_pulled')):
        reasons.append('integrity_not_verified')
    reasons.append('peer_review_and_foundational_status_not_assessed')
    return dict(priority=priority, reasons=reasons, metrics=metrics, snapshots=snapshots,
                metric_sources=provenance, published_at=article.get('published_at'))


def choose(rows, policy, limit):
    order = policy['topics'] + ['other']
    queues = defaultdict(list)
    for row in rows:
        if row['priority'] in ('high', 'standard', 'unknown'):
            topic = next((t for t in order if t in row['topics']), 'other')
            row['selection_topic'] = topic
            queues[topic, row['priority']].append(row)
    for q in queues.values():
        q.sort(key=lambda r: (r['article_id']))
    selected = []

    def fill(priorities, target):
        while len(selected) < target:
            before = len(selected)
            for topic in order:
                if len(selected) >= target:
                    break
                for priority in priorities:
                    q = queues[topic, priority]
                    if q:
                        selected.append(q.pop(0))
                        break
            if len(selected) == before:
                break

    reserve = math.ceil(limit * policy['exploration_fraction'])
    fill(['high'], limit - reserve)
    fill(['unknown', 'standard'], min(limit, len(selected) + reserve))
    fill(['high', 'standard', 'unknown'], limit)
    for rank, row in enumerate(selected, 1):
        row['selected_rank'] = rank
    return selected


def run(db, policy, limit=None, now=None):
    now = now or datetime.now(timezone.utc)
    limit = policy['limit'] if limit is None else limit
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Limit must be 1–1000')
    db.executescript(METADATA_SCHEMA + DISCOVERY_SCHEMA + SCHEMA)
    rows = []
    with db:
        for aid, title, raw in db.execute('SELECT id,title,article_json FROM articles ORDER BY id'):
            article = json.loads(raw)
            discoveries = db.execute('SELECT query_id,route,openalex_id,query_json,fetched_at,evidence_json FROM historical_discoveries WHERE article_id=? ORDER BY query_id,route,openalex_id', (aid,)).fetchall()
            if not discoveries and ('foundational_candidate' not in article.get('streams', [article.get('stream')]) or article.get('content_type') not in ('research_paper', 'preprint')):
                continue
            topics = set(article.get('topics', [])) | {article.get('topic')}
            snapshots = []
            for query, route, oid, params, stamp, evidence in discoveries:
                topics.add(json.loads(params).get('topic'))
                e = json.loads(evidence)
                snapshots.append(dict(provider='openalex', origin=f'historical:{query}:{route}:{oid}',
                                      fetched_at=stamp, valid=e.get('id') == oid, evidence=e))
            ids = sorted(k for k, in db.execute('SELECT key FROM aliases WHERE article_id=?', (aid,))
                         if k.startswith(('doi:', 'pmid:', 'arxiv:')))
            for provider, identity, status, stamp, evidence in db.execute('SELECT provider,identity_json,status,fetched_at,evidence_json FROM research_metadata WHERE article_id=? ORDER BY provider', (aid,)):
                snapshots.append(dict(provider=provider, origin='metadata', status=status, fetched_at=stamp,
                                      valid=status == 'matched' and json.loads(identity) == ids and bool(evidence),
                                      evidence=json.loads(evidence) if evidence else {}))
            row = evaluate(article, snapshots, policy, now)
            row.update(article_id=aid, title=title, topics=sorted(t for t in topics if t), selected_rank=None)
            rows.append(row)
        selected = choose(rows, policy, limit)
        db.execute('DELETE FROM preselection')
        db.executemany('INSERT INTO preselection VALUES(?,?,?,?,?,?)',
                       [(r['article_id'], r['priority'], r['selected_rank'], policy['version'], now.isoformat(),
                         json.dumps(r, ensure_ascii=False)) for r in rows])
    return dict(policy_version=policy['version'], evaluated_at=now.isoformat(), limit=limit,
                candidates=len(rows), priorities=dict(Counter(r['priority'] for r in rows)),
                selected=len(selected), selected_by_topic=dict(Counter(r['selection_topic'] for r in selected)),
                shortlist=[r['article_id'] for r in selected], items=rows, api_calls=0)


def main():
    parser = argparse.ArgumentParser(description='Offline foundational research candidate shortlist')
    parser.add_argument('--db', type=Path, default=ROOT / 'data/signal.db')
    parser.add_argument('--config', type=Path, default=ROOT / 'config/preselection_policy.yaml')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error('Database not found')
    try:
        policy = load_policy(args.config)
        db = connect(args.db)
        try:
            report = run(db, policy, args.limit)
        finally:
            db.close()
    except (ValueError, KeyError, OSError, TypeError, yaml.YAMLError) as exc:
        parser.error(str(exc))
    path = args.db.with_suffix('.preselection_report.json')
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    temp.replace(path)
    print(json.dumps({k: v for k, v in report.items() if k != 'items'}, indent=2))
    print(f'Report: {path}')


if __name__ == '__main__':
    main()
