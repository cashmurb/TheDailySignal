import argparse
import json
from pathlib import Path
from src.store.db import ingest

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, default=ROOT / 'data/articles.json')
    parser.add_argument('--db', type=Path, default=ROOT / 'data/signal.db')
    args = parser.parse_args()
    records = json.loads(args.input.read_text(encoding='utf-8'))
    if not isinstance(records, list):
        parser.error('Input must be a JSON array')
    report = ingest(args.db, records)
    path = args.db.with_suffix('.import_report.json')
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k != 'unresolved'}, indent=2))


if __name__ == '__main__':
    main()
