import json
import sqlite3
from pathlib import Path
from src.process.dedupe import identity_keys, normalize_title, compatible

SCHEMA = '''
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    title_key TEXT NOT NULL,
    source_key TEXT NOT NULL,
    article_json TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS title_source ON articles(title_key, source_key);
CREATE TABLE IF NOT EXISTS aliases (
    key TEXT PRIMARY KEY,
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS assessments (
    article_id INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    assessment_status TEXT NOT NULL DEFAULT 'pending',
    classification TEXT,
    foundational_score REAL CHECK(foundational_score BETWEEN 0 AND 100),
    educational_score REAL CHECK(educational_score BETWEEN 0 AND 100),
    relevance_score REAL CHECK(relevance_score BETWEEN 0 AND 10),
    evidence_json TEXT NOT NULL DEFAULT '{}',
    policy_version TEXT,
    assessed_at TEXT
);
'''


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript(SCHEMA)
    return db


def prepare(record):
    a = dict(record)
    if not a.get('title') or not a.get('source') or not a.get('collected_at'):
        raise ValueError('Missing title, source or collection time')
    a['stream'] = 'foundational_candidate' if a.get('stream') == 'archive' else a.get('stream', 'daily')
    for field, value in [('discovery_routes', a.get('discovered_via')), ('topics', a.get('topic')), ('streams', a['stream'])]:
        a[field] = sorted(set(a.get(field, [])) | ({value} if value else set()))
    a['streams'] = sorted({'foundational_candidate' if s == 'archive' else s for s in a['streams']})
    return a


def merge(old, new):
    result = dict(old)
    for k in ('description', 'published_at'):
        if not result.get(k) or (k == 'description' and len(new.get(k) or '') > len(result.get(k) or '')):
            result[k] = new.get(k)
    result['identifiers'] = {**(old.get('identifiers') or {}), **(new.get('identifiers') or {})}
    for k in ('discovery_routes', 'topics', 'streams'):
        result[k] = sorted(set(old[k]) | set(new[k]))
    return result


def store_one(db, record):
    a = prepare(record)
    keys = identity_keys(a)
    title = normalize_title(a['title'])
    source = normalize_title(a['source'])
    matches = {r[0] for key in keys for r in db.execute('SELECT article_id FROM aliases WHERE key=?', (key,))}
    if not matches and len(title) >= 25:
        candidates = db.execute('SELECT id FROM articles WHERE title_key=? AND source_key=?', (title, source)).fetchall()
        if len(candidates) == 1:
            candidate = candidates[0][0]
            existing = {r[0] for r in db.execute('SELECT key FROM aliases WHERE article_id=?', (candidate,))}
            if compatible(existing | keys) and not any(not k.startswith('url:') for k in existing | keys):
                matches.add(candidate)
    if len(matches) > 1:
        return 'conflict'
    if matches:
        aid = next(iter(matches))
        existing = {r[0] for r in db.execute('SELECT key FROM aliases WHERE article_id=?', (aid,))}
        if not compatible(existing | keys):
            return 'conflict'
        old_json, first, last = db.execute('SELECT article_json, first_seen, last_seen FROM articles WHERE id=?', (aid,)).fetchone()
        merged = merge(json.loads(old_json), a)
        db.execute('UPDATE articles SET article_json=?, first_seen=?, last_seen=? WHERE id=?', (json.dumps(merged, ensure_ascii=False), min(first, a['collected_at']), max(last, a['collected_at']), aid))
        status = 'existing'
    else:
        aid = db.execute('INSERT INTO articles(title,title_key,source_key,article_json,first_seen,last_seen) VALUES(?,?,?,?,?,?)', (a['title'], title, source, json.dumps(a, ensure_ascii=False), a['collected_at'], a['collected_at'])).lastrowid
        db.execute('INSERT INTO assessments(article_id) VALUES(?)', (aid,))
        status = 'inserted'
    db.executemany('INSERT OR IGNORE INTO aliases(key,article_id) VALUES(?,?)', [(key, aid) for key in keys])
    return status


def ingest(path, records):
    db = connect(path)
    report = {'received': len(records), 'inserted': 0, 'existing': 0, 'conflict': 0, 'invalid': 0, 'unresolved': []}
    try:
        with db:
            for record in records:
                try:
                    status = store_one(db, record)
                except (ValueError, KeyError, TypeError) as exc:
                    status = 'invalid'
                    report['unresolved'].append({'record': record, 'reason': str(exc)})
                if status == 'conflict':
                    report['unresolved'].append({'record': record, 'reason': 'Conflicting or bridging identities; manual review required'})
                report[status] += 1
        report['database_total'] = db.execute('SELECT COUNT(*) FROM articles').fetchone()[0]
        return report
    finally:
        db.close()
