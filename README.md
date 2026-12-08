# The Daily Signal — Source Registry v1.0-rc1

Source inventory and validation harness, not the production ingestion pipeline. All 34 approved sources are retained. Additional Substack authors are deferred; previously approved Import AI and Sebastian Raschka remain.

## Windows PowerShell

From the extracted daily_signal directory:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\validate_sources.py --offline
.\.venv\Scripts\python.exe scripts\validate_sources.py
```

The online run produces validation_report.json. A response_received status is not approval: inspect counts, warnings, titles, candidate feed lists and relevance. Empty feeds may be legitimate but need review. Discovery checks only HTML alternate links, so manually inspect publisher feed directories when needed. All source enabled flags are false intentionally; the validator ignores these flags. Enable only after review and adapter implementation.

The query pack has seven PubMed and four arXiv topic searches. Date windows use PubMed entry date and arXiv submission date. Sample sizes are for testing, not production caps. The script tests ESearch only; production requires EFetch, paging, deduplication and checkpointing. For arXiv the script waits at least 3 seconds between calls. For PubMed, provide a contact email when implementing production access. Custom archive, proceedings and OpenReview adapters are not implemented. Feed candidates are not confirmed working; direct network access was unavailable in the authoring environment. YAML structure and Python syntax were checked, not dependency installation or live execution.

## Acceptance criteria

- Validate feeds and ensure topic scope and metadata match each source.
- Confirm journal queries and inspect warnings and sample records.
- Review search counts and sample relevance; revise broad queries as needed.
- Record adapter-pending sources explicitly; avoid silently dropping them.
- Enable validated sources only, then proceed to ingestion implementation.
