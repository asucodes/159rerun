#!/usr/bin/env python3
"""Fetch a small list of pages politely and keep the raw HTML, for surveys.

    python scripts/survey_fetch.py sample.tsv --out data/resurvey/pages --delay 2

Input: TSV of <group>\t<url> (or one URL per line). Goes through the public
site only (no origin-IP mode), one request at a time. Writes
<out>/raw/<n>.html.gz and <out>/index.tsv (n, group, url, status, final_url,
bytes). Rerunning skips rows already in index.tsv.
"""
from __future__ import annotations

import argparse
import gzip
import sys
import time
from pathlib import Path

import requests

UA = "s1d-labs scraper (https://github.com/s1d-labs)"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("urls")
    ap.add_argument("--out", required=True)
    ap.add_argument("--delay", type=float, default=2.0)
    args = ap.parse_args(argv)
    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    idx = out / "index.tsv"
    done = set()
    if idx.exists():
        done = {l.split("\t")[2] for l in idx.read_text().splitlines() if l}
    rows = []
    for line in Path(args.urls).read_text().splitlines():
        if not line.strip():
            continue
        group, url = line.split("\t", 1) if "\t" in line else ("", line)
        rows.append((group, url.strip().replace("http://", "https://", 1)))
    s = requests.Session()
    s.headers["User-Agent"] = UA
    n0 = len(done)
    with idx.open("a") as f:
        for n, (group, url) in enumerate(rows):
            if url in done:
                continue
            for attempt in range(4):
                try:
                    r = s.get(url, timeout=40)
                    if r.status_code == 429:
                        time.sleep(30 * (attempt + 1))
                        continue
                    break
                except requests.RequestException as e:  # noqa: PERF203
                    r = None
                    print(f"{url}: {e}", file=sys.stderr)
                    time.sleep(10)
            status = r.status_code if r is not None else 0
            body = r.content if r is not None else b""
            (out / "raw" / f"{n}.html.gz").write_bytes(gzip.compress(body))
            f.write(f"{n}\t{group}\t{url}\t{status}\t{r.url if r is not None else ''}\t{len(body)}\n")
            f.flush()
            time.sleep(args.delay)
    print(f"fetched {sum(1 for _ in idx.open()) - n0} new rows into {idx}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
