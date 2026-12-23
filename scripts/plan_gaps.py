#!/usr/bin/env python3
"""Work out what is left to fetch, from a fresh sitemap survey and an export.

    python scripts/plan_gaps.py --survey data/resurvey/2026-12-23 \
        --export data/final/parquet --out data/gaps/2026-12-23

Inputs: the survey folder written by scripts/resurvey_sitemaps.py (needs
villages_2026.txt[.gz], localities_2026.txt[.gz] and urls_by_type/) and an export
folder of <table>.parquet files.

Writes one URL list per job, ready for pipeline.py --villages-inventory or
collect_local.py --urls, plus plan.json with counts and request estimates:

    villages_todo.txt      sitemap villages with no fetched page at that URL
    localities_todo.txt    sitemap localities not fetched (optional job)
    mandals_todo.txt       every mandal page (maps + village classes)
    delisted_fetched.txt   pages we hold that are in neither sitemap list now
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from pathlib import Path

import duckdb

SITE = "https://www.onefivenine.com"
APIS_PER_VILLAGE = 6


def path_of(u: str) -> str:
    return re.sub(r"^https?://www\.onefivenine\.com", "", (u or "").strip()).rstrip("/")


def read_list(p: Path) -> list[str]:
    for cand in (p, p.with_name(p.name + ".gz")):
        if cand.exists():
            op = gzip.open if cand.suffix == ".gz" else open
            with op(cand, "rt", encoding="utf-8") as f:
                return [path_of(l) for l in f if l.strip()]
    raise FileNotFoundError(p)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--survey", required=True)
    ap.add_argument("--export", required=True, help="folder of <table>.parquet")
    ap.add_argument("--out", required=True)
    ap.add_argument("--rate", type=float, default=1.0, help="requests/second, for the time estimate")
    args = ap.parse_args(argv)
    survey, export, out = Path(args.survey), Path(args.export), Path(args.out)
    if out.exists():
        print(f"{out} exists; pick a new folder", file=sys.stderr)
        return 2
    out.mkdir(parents=True)

    villages = read_list(survey / "villages_2026.txt")
    localities = read_list(survey / "localities_2026.txt")
    mandals = read_list(survey / "urls_by_type" / "mandal.txt")

    con = duckdb.connect()
    con.execute("SET preserve_insertion_order=false")
    page = str(export / "page.parquet").replace("'", "''")
    have = set()
    for u, r in con.execute(
            f"SELECT url, requested_url FROM read_parquet('{page}') WHERE entity_type='village_detail'").fetchall():
        have.add(path_of(u))
        have.add(path_of(r))
    finals = {path_of(u) for (u,) in con.execute(
        f"SELECT url FROM read_parquet('{page}') WHERE entity_type='village_detail'").fetchall()}

    v_todo = [p for p in villages if p not in have]
    l_todo = [p for p in localities if p not in have]
    listed = set(villages) | set(localities)
    delisted = sorted(p for p in finals if p not in listed)

    def write(name, paths):
        (out / name).write_text("".join(f"{SITE}{p}\n" for p in paths))

    write("villages_todo.txt", v_todo)
    write("localities_todo.txt", l_todo)
    write("mandals_todo.txt", mandals)
    write("delisted_fetched.txt", delisted)

    def est(pages, apis=0):
        req = pages * (1 + apis)
        return {"pages": pages, "requests": req, "days_at_rate": round(req / args.rate / 86400, 1)}

    plan = {
        "survey": str(survey), "export": str(export), "rate_req_per_s": args.rate,
        "sitemap": {"villages": len(villages), "localities": len(localities), "mandals": len(mandals)},
        "have_village_pages": len(finals),
        "jobs": {
            "villages_pages_only": est(len(v_todo)),
            "villages_with_6_apis": est(len(v_todo), APIS_PER_VILLAGE),
            "localities_pages_only": est(len(l_todo)),
            "mandals": est(len(mandals)),
        },
        "delisted_fetched_pages": len(delisted),
    }
    (out / "plan.json").write_text(json.dumps(plan, indent=2))
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
