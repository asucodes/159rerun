#!/usr/bin/env python3
"""Re-read the sitemap index into a new folder and diff it with the old inventory.

    python scripts/resurvey_sitemaps.py --out data/resurvey/2026-12-23

Fetches sitemap_index.xml and every sitemap file one at a time (1 s apart),
classifies each URL with seed_sitemaps.classify, and writes:

    <out>/urls_by_type/<type>.txt.gz   every URL, one per line
    <out>/summary.json                 counts per type, old vs new, added/removed
    <out>/village_detail_added.txt     village URLs not in the old inventory
    <out>/village_detail_removed.txt   old village URLs gone from the sitemap

Never touches data/inventory/ (the inventory the crawl used).
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

import requests

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import seed_sitemaps as ss  # noqa: E402


def path_of(u: str) -> str:
    return urlsplit(u.strip()).path.rstrip("/")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--old", default=str(HERE / "data/inventory"))
    ap.add_argument("--delay", type=float, default=1.0)
    args = ap.parse_args(argv)
    out = Path(args.out)
    if out.exists():
        print(f"{out} exists; pick a new folder", file=sys.stderr)
        return 2
    (out / "urls_by_type").mkdir(parents=True)

    s = requests.Session()
    s.headers["User-Agent"] = ss.UA
    index = ss.fetch_bytes(s, ss.INDEX).decode("utf-8", "replace")
    sitemaps = ss.locs(index)
    print(f"{len(sitemaps)} sitemap files", file=sys.stderr)
    types: dict[str, set[str]] = defaultdict(set)
    per_file = []
    for i, sm in enumerate(sitemaps, 1):
        urls = ss.locs(ss.decode_sitemap(sm, ss.fetch_bytes(s, sm)))
        c = Counter()
        for u in urls:
            t = ss.classify(u)
            types[t].add(u.strip())
            c[t] += 1
        per_file.append({"sitemap": sm, "urls": len(urls), "types": dict(c)})
        print(f"  {i}/{len(sitemaps)} {sm} {len(urls)}", file=sys.stderr)
        time.sleep(args.delay)

    for t, urls in types.items():
        with gzip.open(out / "urls_by_type" / f"{t}.txt.gz", "wt", encoding="utf-8") as f:
            f.write("\n".join(sorted(urls)) + "\n")

    old = json.loads((Path(args.old) / "inventory.json").read_text())
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sitemaps": len(sitemaps),
        "old_generated_at": old.get("generated_at"),
        "counts": {t: {"old": old["counts"].get(t, 0), "new": len(u)}
                   for t, u in sorted(types.items(), key=lambda x: -len(x[1]))},
        "sitemap_files": per_file,
    }
    old_v = Path(args.old) / "onefivenine-village-details.txt"
    if old_v.exists():
        old_paths = {path_of(l) for l in old_v.open(encoding="utf-8", errors="replace") if l.strip()}
        new_paths = {path_of(u) for u in types.get("village_detail", ())}
        added, removed = sorted(new_paths - old_paths), sorted(old_paths - new_paths)
        (out / "village_detail_added.txt").write_text("\n".join(added) + "\n")
        (out / "village_detail_removed.txt").write_text("\n".join(removed) + "\n")
        summary["village_detail_diff"] = {"old": len(old_paths), "new": len(new_paths),
                                          "added": len(added), "removed": len(removed)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != "sitemap_files"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
