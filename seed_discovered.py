#!/usr/bin/env python3
"""Build the place-detail queue from collected village/listing records.

placeIds are not in the sitemap; they are discovered on village pages and
listing pages. Reads JSONL record files, extracts every unique placeId, and
writes a URL list for the onefivenine-places project:
    place_detail<TAB>https://www.onefivenine.com/listing.do?method=viewGGPlace&placeId=<id>

Usage:
    python seed_discovered.py --records data/local/records.jsonl \
        --out data/inventory/onefivenine-places.txt
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PLACE_ID_RE = re.compile(r"(?:place:|placeId=)(\d+)")


def extract_place_ids(obj) -> set[str]:
    found = set()
    if isinstance(obj, dict):
        # direct place records
        pid = obj.get("place_id")
        if pid:
            found.add(str(pid))
        for k in ("id", "resolved_node_id", "dst_id"):
            v = obj.get(k)
            if isinstance(v, str) and (v.startswith("place:") or "placeId=" in v):
                for m in PLACE_ID_RE.finditer(v):
                    found.add(m.group(1))
        raw = obj.get("raw")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                raw = None
        if isinstance(raw, dict):
            found |= extract_place_ids(raw)
        for v in obj.values():
            if isinstance(v, str) and "viewGGPlace" in v:
                for m in PLACE_ID_RE.finditer(v):
                    found.add(m.group(1))
    elif isinstance(obj, list):
        for x in obj:
            found |= extract_place_ids(x)
    return found


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)
    ids = set()
    for path in args.records:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                data = obj.get("data") if isinstance(obj, dict) and "data" in obj else obj
                ids |= extract_place_ids(data)
    ordered = sorted(ids, key=lambda x: (len(x), x))
    if args.limit:
        ordered = ordered[:args.limit]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(
        f"place_detail\thttps://www.onefivenine.com/listing.do?method=viewGGPlace&placeId={pid}"
        for pid in ordered
    ) + ("\n" if ordered else ""))
    print(f"unique placeIds: {len(ordered)} -> {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
