#!/usr/bin/env python3
"""Take one chunk of a URL inventory for a GitHub Actions matrix job.

    python ci_slice.py --inventory inventories/village-details.txt.gz \
        --task 3 --chunk 1500 --out work/urls.txt
"""
from __future__ import annotations

import argparse
import gzip
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--task", type=int, required=True)
    ap.add_argument("--chunk", type=int, required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    p = Path(args.inventory)
    if not p.exists():
        print(f"missing inventory {p}")
        return 1
    opener = gzip.open if str(p).endswith(".gz") else open
    with opener(p, "rt", encoding="utf-8") as f:
        lines = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    start = args.task * args.chunk
    end = start + args.chunk
    out = lines[start:end]
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(out) + ("\n" if out else ""))
    print(f"task {args.task}: lines {start}-{end} of {len(lines)} -> {len(out)} URLs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
