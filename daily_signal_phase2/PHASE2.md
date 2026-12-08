# Phase 2 — Storage and candidate collection

Extract this update at the existing project root. It includes Phase 1.1, so applying that older patch separately is unnecessary. Back up your project or commit your local modifications first. Keep your existing validation script, configuration queries and data files. The archive contains no database or collected data.

1. `python -m unittest discover -s tests -v`
2. `python -m src.store.import_json` (imports existing data/articles.json without network access)
3. Repeat step 2 to verify that no new rows are inserted.
4. `python -m src.pipeline` (collects and automatically stores records)
5. Optional: `python -m src.pipeline --archive --limit 100` (larger bounded archive pass; also increases daily per-query cap).

Normal runs collect up to 5 foundational candidates per eligible feed, and up to 20 daily records per source/query. Smoke runs still only write smoke JSON, not the database. Old `archive` stream values are converted during import. A normal collection overwrites raw articles.json, but not signal.db. The import report and storage report are JSON snapshots, with unresolved conflicting identities retained for inspection. No existing database is shipped or deleted.

The database uses three tables: articles (canonical JSON + searchable title/source + first/last seen), aliases (unique normalized identifiers and URLs), assessments (pending with nullable scores/classification and empty evidence JSON). Discovery routes, topics and streams are merged. Exact normalized title is only used for long same-source titles when neither record has a recognized academic ID. Conflicting identities and links bridging separate rows are held for manual review instead of merged. This is conservative matching, not semantic deduplication. ArXiv versions are treated as one work; full revision histories are not retained. The longer description is retained, not necessarily the most authoritative. No scoring, citation lookup, read tracking or digest history is implemented yet.

On the supplied 337-record archive snapshot: 308 inserted, 29 existing, zero conflicts or invalid records. Re-import: zero inserted, 337 existing. Eight offline tests passed; the foundational RSS test was skipped because feedparser is not installed in the development environment. Live feeds and Windows date handling still require local verification. The five newest candidates per feed can repeat; a larger archive import helps, while future work must add candidate rotation and more historical research discovery.

See config/assessment_policy.yaml and docs/ASSESSMENT.md for the proposed scientific assessment policy, not executable scoring rules.
