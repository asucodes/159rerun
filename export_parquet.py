#!/usr/bin/env python3
"""Export all SQLite shard databases to partitioned Parquet via DuckDB.

    python export_parquet.py --db-dir data/full_run/db --out data/full_run/parquet

Writes <out>/<table>/<db-stem>__<table>.parquet for every table found in any
SQLite DB, plus <out>/_manifest.json with row/file summary. Query all shards
with e.g. SELECT * FROM read_parquet('.../parquet/village_detail/*.parquet').
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import duckdb


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-dir", default="data/full_run/db")
    ap.add_argument("--db", action="append", default=[], help="explicit SQLite file (repeatable)")
    ap.add_argument("--out", default="data/full_run/parquet")
    ap.add_argument("--compression", default="ZSTD")
    ap.add_argument("--delete-sqlite", action="store_true")
    args = ap.parse_args(argv)

    dbs = [Path(x) for x in args.db] if args.db else sorted(Path(args.db_dir).glob("*.sqlite"))
    dbs = [d for d in dbs if d.exists()]
    if not dbs:
        print("no SQLite databases found", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    manifest = defaultdict(lambda: {"files": [], "rows": 0})
    for db in dbs:
        conn = sqlite3.connect(str(db))
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        conn.close()
        for table in tables:
            tdir = out / table
            tdir.mkdir(parents=True, exist_ok=True)
            part = tdir / f"{db.stem}__{table}.parquet"
            esc_db = str(db).replace("'", "''")
            esc_out = str(part).replace("'", "''")
            try:
                rows = con.execute(f"SELECT COUNT(*) FROM sqlite_scan('{esc_db}', '{table}')").fetchone()[0]
                if rows == 0:
                    continue
                con.execute(
                    f"COPY (SELECT * FROM sqlite_scan('{esc_db}', '{table}')) "
                    f"TO '{esc_out}' (FORMAT PARQUET, COMPRESSION '{args.compression}')"
                )
            except Exception as e:  # noqa: BLE001
                print(f"WARN {db.name}:{table}: {e}", file=sys.stderr)
                continue
            manifest[table]["files"].append(part.name)
            manifest[table]["rows"] += rows
        if args.delete_sqlite:
            db.unlink()
    total_files = sum(len(v["files"]) for v in manifest.values())
    total_rows = sum(v["rows"] for v in manifest.values())
    summary = {t: {"files": len(v["files"]), "rows": v["rows"]} for t, v in sorted(manifest.items())}
    size = sum(p.stat().st_size for p in out.rglob("*.parquet"))
    (out / "_manifest.json").write_text(json.dumps(
        {"databases": [d.name for d in dbs], "tables": summary,
         "total_files": total_files, "total_rows": total_rows,
         "parquet_bytes": size}, indent=2))
    print(json.dumps({"tables": summary, "total_files": total_files,
                      "total_rows": total_rows, "parquet_mb": round(size / 1e6, 2)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
