#!/usr/bin/env python3
"""Union several export parquet folders into one staging folder (one file per table).

    python scripts/union_exports.py --out data/final_all_staging \
        data/final_clean/parquet data/final_2026_clean/parquet data/mandals_2026/parquet \
        --exclude village_talk

Writes <out>/parquet/<table>.parquet with all source rows (union_by_name) and
<out>/_manifest.json. No dedupe here; run scripts/clean_export.py afterwards.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import duckdb


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("sources", nargs="+", help="folders holding <table>.parquet (one per table)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--exclude", action="append", default=[])
    ap.add_argument("--memory", default="6GB")
    ap.add_argument("--threads", type=int, default=4)
    args = ap.parse_args(argv)

    out = Path(args.out)
    if out.exists():
        print(f"{out} already exists; pick a new folder", file=sys.stderr)
        return 2
    (out / "parquet").mkdir(parents=True)
    excluded = set(args.exclude)

    by_table = {}
    for src in args.sources:
        sd = Path(src)
        for f in sorted(sd.glob("*.parquet")):
            if f.stem in excluded:
                continue
            by_table.setdefault(f.stem, []).append(f)
        for d in sorted(p for p in sd.iterdir() if p.is_dir()):
            if d.name in excluded:
                continue
            tfs = sorted(d.glob("*.parquet"))
            if tfs:
                by_table.setdefault(d.name, []).extend(tfs)

    con = duckdb.connect()
    con.execute(f"SET memory_limit='{args.memory}'")
    con.execute(f"SET threads={int(args.threads)}")
    con.execute(f"SET temp_directory='{str(out / '_tmp').replace(chr(39), chr(39)*2)}'")
    tmp = out / "_tmp"
    tmp.mkdir(exist_ok=True)

    tables = {}
    for name in sorted(by_table):
        files = by_table[name]
        # source dirs in priority order: later list item still contributes; dedupe happens in clean_export
        flist = "[" + ",".join("'" + str(f).replace("'", "''") + "'" for f in files) + "]"
        dst = out / "parquet" / f"{name}.parquet"
        dq = str(dst).replace("'", "''")
        try:
            con.execute(
                f"COPY (SELECT * FROM read_parquet({flist}, union_by_name=true)) "
                f"TO '{dq}' (FORMAT PARQUET, COMPRESSION ZSTD)")
            rows = con.execute(f"SELECT COUNT(*) FROM read_parquet('{dq}')").fetchone()[0]
        except Exception as e:  # noqa: BLE001
            print(f"WARN {name}: {e}", file=sys.stderr)
            continue
        tables[name] = {"rows": rows, "bytes": dst.stat().st_size, "sources": len(files)}
        print(f"{name}: {rows} rows from {len(files)} files -> {dst} ({dst.stat().st_size/1e6:.1f} MB)", flush=True)

    manifest = {"tables": {k: {"rows": v["rows"], "bytes": v["bytes"]} for k, v in tables.items()},
                "total_rows": sum(v["rows"] for v in tables.values()),
                "total_bytes": sum(v["bytes"] for v in tables.values()),
                "sources": [str(s) for s in args.sources],
                "excluded_tables": sorted(excluded)}
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps({"tables": len(tables), "total_rows": manifest["total_rows"],
                      "total_mb": round(manifest["total_bytes"] / 1e6, 1)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
