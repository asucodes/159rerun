#!/usr/bin/env python3
"""Clean a per-state Parquet export built by stacking several CI runs.

    python scripts/clean_export.py data/exports/arunachal_pradesh --out /tmp/ap_clean

The export under <src>/parquet/ has one file per table, and when it is built by
concatenating the SQLite shards of several runs the same key shows up once per
run (geo_node had the state node 8 times). This collapses every table to one
row per primary key, using the keys in load.SCHEMA:

  - the row kept is the one seen last (last_seen_at, then fetched_at);
  - first_seen_at becomes the earliest value across the duplicates and
    last_seen_at the latest, which is what load.py does when it upserts.

It also blanks constituency fields that hold only the suffix ("parliamentary
constituency"), which the village parser produced for pages with an empty
name before the strip_suffix fix.

It does not merge villages that appear under two URL spellings
(Riew-(Mobuk) and Riew-_3aMobuk_4a); those have different ids and both stay.
Rows of child tables keyed by the site's numeric village id (health_centre,
polling_station, ...) can collide across such a pair; one of them is kept.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from load import SCHEMA  # noqa: E402

SUFFIX_ONLY = {
    "assembly_constituency": "assembly constituency",
    "parliament_constituency": "parliamentary constituency",
}

# Form text the old village parser stored as a value when the row was blank:
# the next line of the identity box ("PinCode :", "Commodities Prices : X Market /
# Mandi", "Update ..."). Seen on 203k sarpanch and 38k post_office values.
FORM_JUNK = r"^\s*(pincode\s*:|commodities prices\s*:|update\b|enter\b)"
FORM_JUNK_COLS = ("sarpanch", "mp", "mla", "post_office", "pin_code", "gram_panchayat")

# village_detail names that are the whole page title, from pages whose identity
# box the old parser missed: "Chakargaon (चक्रगओं) Locality, South Andamans Dist..."
TITLE_NAME = r"^.+ (Village|Town|Locality), .+$"
TITLE_STRIP = r"\s*\(.*$|\s+(Village|Town|Locality), .*$"


def junk_predicate(table: str, c: str, expr: str) -> str | None:
    """SQL condition that marks expr (column c of table) as junk, or None."""
    if c in SUFFIX_ONLY:
        return f"lower(trim({expr})) = '{SUFFIX_ONLY[c]}'"
    if table == "village_detail" and c in FORM_JUNK_COLS:
        return f"regexp_matches(lower({expr}), '{FORM_JUNK}')"
    return None


def primary_keys() -> dict:
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA)
    out = {}
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        cols = sorted((r for r in con.execute(f"PRAGMA table_info({name})") if r[5]),
                      key=lambda r: r[5])
        out[name] = [r[1] for r in cols]
    return out


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def clean_table(con, src: Path, dst: Path, pk: list, table: str = "", chunk_rows: int = 0) -> dict:
    s = str(src).replace("'", "''")
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{s}')").fetchall()]
    before = con.execute(f"SELECT COUNT(*) FROM read_parquet('{s}')").fetchone()[0]

    select = []
    for c in cols:
        expr = f"t.{q(c)}"
        junk = junk_predicate(table, c, expr)
        if junk:
            expr = f"CASE WHEN {junk} THEN NULL ELSE {expr} END"
        if table == "village_detail" and c == "name":
            expr = (f"CASE WHEN regexp_matches({expr}, '{TITLE_NAME}') "
                    f"THEN trim(regexp_replace({expr}, '{TITLE_STRIP}', '')) ELSE {expr} END")
        if c == "first_seen_at" and pk:
            expr = f"min(t.first_seen_at) OVER w"
        if c == "last_seen_at" and pk:
            expr = f"max(t.last_seen_at) OVER w"
        select.append(f"{expr} AS {q(c)}")

    if pk:
        order = [f"t.{c} DESC NULLS LAST" for c in ("last_seen_at", "fetched_at", "seen_at") if c in cols]
        if table == "place" and "lat" in cols:
            # keep the geocoded row: village-page previews have no coordinates
            order.insert(0, "CASE WHEN t.lat IS NULL THEN 1 ELSE 0 END")
        large = bool(chunk_rows and before > chunk_rows)
        if (not large) or (not order):
            order.append("to_json(t)::VARCHAR")  # deterministic among exact ties
        part = ", ".join(f"t.{q(c)}" for c in pk)

        def build_sql(where: str = "") -> str:
            return f"""
            SELECT * EXCLUDE (_rn) FROM (
              SELECT {", ".join(select)},
                     row_number() OVER (PARTITION BY {part} ORDER BY {", ".join(order)}) AS _rn
              FROM read_parquet('{s}') t
              {where}
              WINDOW w AS (PARTITION BY {part})
            ) WHERE _rn = 1
            ORDER BY {", ".join(q(c) for c in pk)}"""

        d = str(dst).replace("'", "''")
        if large:
            # Dedupe huge tables a hash bucket at a time: a single 96M-row window
            # sort needs more disk than the box has (seen: "Disk quota exceeded").
            buckets = int(math.ceil(before / chunk_rows))
            hexpr = "hash(" + ", ".join(f"t.{q(c)}" for c in pk) + ")"
            parts = []
            for k in range(buckets):
                pf = dst.parent / f".{dst.stem}.part{k}.parquet"
                pq = str(pf).replace("'", "''")
                con.execute(f"COPY ({build_sql(f'WHERE {hexpr} % {buckets} = {k}')}) "
                            f"TO '{pq}' (FORMAT PARQUET, COMPRESSION 'ZSTD')")
                parts.append(pf)
            flist = "[" + ",".join("'" + str(pf).replace("'", "''") + "'" for pf in parts) + "]"
            con.execute(f"COPY (SELECT * FROM read_parquet({flist}, union_by_name=true)) "
                        f"TO '{d}' (FORMAT PARQUET, COMPRESSION 'ZSTD')")
            for pf in parts:
                pf.unlink(missing_ok=True)
        else:
            con.execute(f"COPY ({build_sql()}) TO '{d}' (FORMAT PARQUET, COMPRESSION 'ZSTD')")
    else:
        sql = f"SELECT {', '.join(select)} FROM read_parquet('{s}') t"
        d = str(dst).replace("'", "''")
        con.execute(f"COPY ({sql}) TO '{d}' (FORMAT PARQUET, COMPRESSION 'ZSTD')")
    after = con.execute(f"SELECT COUNT(*) FROM read_parquet('{d}')").fetchone()[0]
    blanked = 0
    junk_counts = {}
    for c in cols:
        pred = junk_predicate(table, c, q(c))
        if not pred:
            continue
        # counted in the source rows, before dedupe, like the suffix count
        n = con.execute(f"SELECT COUNT(*) FROM read_parquet('{s}') WHERE {pred}").fetchone()[0]
        if c in SUFFIX_ONLY:
            blanked += n
        elif n:
            junk_counts[c] = n
    if table == "village_detail" and "name" in cols:
        junk_counts["name_was_page_title"] = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{s}') WHERE regexp_matches(name, '{TITLE_NAME}')").fetchone()[0]
    return {"rows_before": before, "rows": after, "bytes": dst.stat().st_size,
            "suffix_values_blanked": blanked, "junk_values_fixed": junk_counts}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("src", help="export folder holding parquet/ and _manifest.json")
    ap.add_argument("--out", required=True, help="new folder to write the cleaned export to")
    ap.add_argument("--exclude", action="append", default=[], metavar="TABLE",
                    help="leave a table out (e.g. village_talk, which holds personal data)")
    ap.add_argument("--exclude-reason", default="excluded when cleaning")
    ap.add_argument("--memory", default="6GB", help="DuckDB memory limit")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--chunk-rows", type=int, default=6_000_000,
                    help="dedupe rows in hash buckets of this size (0=off)")
    args = ap.parse_args(argv)

    src, out = Path(args.src), Path(args.out)
    if out.exists():
        print(f"{out} already exists; pick a new folder", file=sys.stderr)
        return 2
    files = sorted(f for f in (src / "parquet").glob("*.parquet") if f.stem not in args.exclude)
    if not files:
        print(f"no parquet files under {src / 'parquet'}", file=sys.stderr)
        return 2
    (out / "parquet").mkdir(parents=True)

    pks = primary_keys()
    con = duckdb.connect()
    con.execute(f"SET memory_limit='{args.memory}'")
    con.execute(f"SET threads={int(args.threads)}")
    con.execute("SET preserve_insertion_order=false")
    tmpdir = (out / "_tmp").resolve()
    tmpdir.mkdir(parents=True, exist_ok=True)
    con.execute(f"SET temp_directory='{str(tmpdir).replace(chr(39), chr(39) * 2)}'")
    tables = {}
    for f in files:
        name = f.stem
        pk = pks.get(name, [])
        if not pk:
            print(f"WARN {name}: no primary key in load.SCHEMA, copied without dedupe", file=sys.stderr)
        tables[name] = clean_table(con, f, out / "parquet" / f.name, pk, name,
                                    chunk_rows=args.chunk_rows)

    manifest = {}
    mpath = src / "_manifest.json"
    if mpath.exists():
        manifest = json.loads(mpath.read_text())
    manifest["tables"] = {k: {"rows": v["rows"], "bytes": v["bytes"]} for k, v in tables.items()}
    manifest["total_rows"] = sum(v["rows"] for v in tables.values())
    manifest["total_bytes"] = sum(v["bytes"] for v in tables.values())
    if "village_detail" in tables:
        manifest["village_detail_rows"] = tables["village_detail"]["rows"]
    if args.exclude:
        listed = {e["table"] if isinstance(e, dict) else e
                  for e in manifest.get("excluded_tables", [])}
        manifest.setdefault("excluded_tables", []).extend(
            {"table": t, "reason": args.exclude_reason} for t in args.exclude if t not in listed)
    manifest["cleaned"] = {
        "by": "scripts/clean_export.py",
        "removed_duplicate_rows": {k: v["rows_before"] - v["rows"] for k, v in tables.items()
                                   if v["rows_before"] != v["rows"]},
        "suffix_values_blanked": sum(v["suffix_values_blanked"] for v in tables.values()),
        "junk_values_fixed": {f"{t}.{c}": n for t, v in tables.items()
                              for c, n in v.get("junk_values_fixed", {}).items()},
    }
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest["cleaned"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
