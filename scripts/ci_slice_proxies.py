#!/usr/bin/env python3
"""Give each Actions matrix job its own slice of proxy URLs."""
from __future__ import annotations

import argparse
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--proxies", required=True)
    ap.add_argument("--job", type=int, required=True)
    ap.add_argument("--jobs", type=int, required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    p = Path(args.proxies)
    lines = []
    if p.exists():
        lines = [l.strip() for l in p.read_text().splitlines() if l.strip() and not l.startswith("#")]
    # support comma-separated single-line secret too
    if len(lines) == 1 and "," in lines[0]:
        lines = [x.strip() for x in lines[0].split(",") if x.strip()]
    mine = [x for i, x in enumerate(lines) if i % args.jobs == args.job]
    Path(args.out).write_text("\n".join(mine) + ("\n" if mine else ""))
    print(f"job {args.job}/{args.jobs}: {len(mine)} of {len(lines)} proxies -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
