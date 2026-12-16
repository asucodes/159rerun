#!/usr/bin/env python3
"""Build the places inventory from all previous `ofn-placeids-*` artifacts.

Used by the GitHub Actions `places` stage: lists artifacts in this repo via
the API, downloads the small `place_urls.txt` files, dedupes, and writes
places.txt.gz (lines `place_detail<TAB>url`).
"""
from __future__ import annotations

import argparse
import gzip
import io
import os
import sys
import zipfile

import requests

API = "https://api.github.com"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="places.txt.gz")
    ap.add_argument("--prefix", default="ofn-placeids-")
    args = ap.parse_args(argv)
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print("GITHUB_TOKEN missing", file=sys.stderr)
        return 2
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    seen = set()
    artifacts = []
    page = 1
    while True:
        r = requests.get(f"{API}/repos/{repo}/actions/artifacts",
                         headers=h, params={"per_page": 100, "page": page}, timeout=60)
        r.raise_for_status()
        data = r.json()
        arts = data.get("artifacts", [])
        artifacts.extend([a for a in arts if a.get("name", "").startswith(args.prefix)
                          and not a.get("expired")])
        if len(arts) < 100:
            break
        page += 1
    print(f"found {len(artifacts)} place-id artifact(s)", file=sys.stderr)
    for i, a in enumerate(artifacts, 1):
        url = a.get("archive_download_url")
        if not url:
            continue
        r = requests.get(url, headers=h, timeout=120)
        if r.status_code != 200:
            print(f"skip {a.get('name')}: {r.status_code}", file=sys.stderr)
            continue
        try:
            z = zipfile.ZipFile(io.BytesIO(r.content))
        except zipfile.BadZipFile:
            continue
        for name in z.namelist():
            if name.endswith("place_urls.txt") or name == "place_urls.txt":
                for line in z.read(name).decode("utf-8", "replace").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        seen.add(line)
        if i % 25 == 0:
            print(f"  {i}/{len(artifacts)} artifacts, {len(seen)} unique URLs", file=sys.stderr)
    lines = sorted(seen)
    with gzip.open(args.out, "wt", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))
    print(f"wrote {args.out}: {len(lines)} unique place URLs", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
