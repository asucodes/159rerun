#!/usr/bin/env python3
"""Add a backfill crawl to an existing state export.

    python scripts/merge_backfill.py data/exports/arunachal_pradesh \
        data/backfill/arunachal_pradesh/parquet --out data/exports_staging/arunachal_pradesh

Unions every table of the export (parquet/<table>.parquet) with the backfill's
pipeline output (<backfill>/<table>/*.parquet), by column name. Tables listed in
the export manifest's excluded_tables stay out even when the backfill has them.
The result is not deduplicated: run scripts/clean_export.py on it afterwards.

If the backfill was crawled from redirect targets rather than the original
inventory URLs, pass --redirects with the probe TSV (original path, HTTP code,
final URL). Backfill page rows whose requested_url is such a final URL get the
original inventory URL back, so a village moved into a new district still shows
where it came from.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import duckdb


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("export", help="export folder holding parquet/ and _manifest.json")
    ap.add_argument("backfill", help="pipeline parquet folder (one sub-folder per table)")
    ap.add_argument("--out", required=True, help="new folder for the merged export")
    ap.add_argument("--note", default="", help="free text stored in the manifest's backfill block")
    ap.add_argument("--redirects", help="TSV of original path, HTTP code, final URL")
    args = ap.parse_args(argv)

    export, backfill, out = Path(args.export), Path(args.backfill), Path(args.out)
    if out.exists():
        print(f"{out} already exists; pick a new folder", file=sys.stderr)
        return 2
    manifest = json.loads((export / "_manifest.json").read_text())
    excluded = {e["table"] for e in manifest.get("excluded_tables", [])}

    base = {f.stem: f for f in (export / "parquet").glob("*.parquet")}
    extra = {d.name: sorted(d.glob("*.parquet")) for d in backfill.iterdir()
             if d.is_dir() and any(d.glob("*.parquet"))}
    (out / "parquet").mkdir(parents=True)
    con = duckdb.connect()
    restored = 0
    if args.redirects:
        site = "http://www.onefivenine.com"
        pairs = {}
        for orig, code, final in csv.reader(open(args.redirects), delimiter="\t"):
            fpath = re.sub(r"^https?://www\.onefivenine\.com", "", final)
            if code == "200" and fpath != orig:
                pairs[site + fpath] = site + orig
        con.execute("CREATE TABLE redirect_map (final TEXT, orig TEXT)")
        con.executemany("INSERT INTO redirect_map VALUES (?, ?)", list(pairs.items()))
        page_files = ", ".join("'" + str(p).replace("'", "''") + "'" for p in extra.get("page", []))
        if page_files:
            con.execute(f"""CREATE TABLE backfill_page AS
                SELECT * REPLACE (coalesce(m.orig, p.requested_url) AS requested_url)
                FROM read_parquet([{page_files}], union_by_name=true) p
                LEFT JOIN redirect_map m ON m.final = p.requested_url""")
            con.execute("ALTER TABLE backfill_page DROP COLUMN final")
            con.execute("ALTER TABLE backfill_page DROP COLUMN orig")
            restored = con.execute(
                "SELECT count(*) FROM backfill_page WHERE requested_url IN (SELECT orig FROM redirect_map)"
            ).fetchone()[0]
            tmp = out / "_backfill_page.parquet"
            con.execute(f"COPY backfill_page TO '{str(tmp).replace(chr(39), chr(39) * 2)}' (FORMAT PARQUET)")
            extra["page"] = [tmp]
    added = {}
    for name in sorted((set(base) | set(extra)) - excluded):
        srcs = ([str(base[name])] if name in base else []) + [str(p) for p in extra.get(name, [])]
        lst = ", ".join("'" + s.replace("'", "''") + "'" for s in srcs)
        dst = str(out / "parquet" / f"{name}.parquet").replace("'", "''")
        con.execute(f"COPY (SELECT * FROM read_parquet([{lst}], union_by_name=true)) "
                    f"TO '{dst}' (FORMAT PARQUET, COMPRESSION 'ZSTD')")
        if name in extra:
            lst_x = ", ".join("'" + str(p).replace("'", "''") + "'" for p in extra[name])
            added[name] = con.execute(
                f"SELECT count(*) FROM read_parquet([{lst_x}], union_by_name=true)").fetchone()[0]
    skipped = sorted(set(extra) & excluded)
    tmp = out / "_backfill_page.parquet"
    if tmp.exists():
        tmp.unlink()

    manifest.setdefault("backfills", []).append({
        "by": "scripts/merge_backfill.py",
        "from": str(backfill),
        "rows_added_before_dedupe": added,
        "excluded_tables_skipped": skipped,
        "requested_url_restored_from_redirects": restored,
        "note": args.note,
        # clean_export.py rewrites "cleaned" on the next run; keep the old counts here
        "previous_cleaning": manifest.get("cleaned"),
    })
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps({"added": added, "skipped": skipped}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
