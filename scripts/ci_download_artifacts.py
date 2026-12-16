#!/usr/bin/env python3
"""Download artifacts matching a prefix from this repo (run locally / on box).

    GITHUB_TOKEN=... python scripts/ci_download_artifacts.py \
        --repo asucodes/onefivenine --prefix ofn- --out data/artifacts

Skips expired artifacts. Extracts each artifact zip into <out>/<artifact-name>/.
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import zipfile
from pathlib import Path

import requests

API = "https://api.github.com"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--prefix", default="ofn-")
    ap.add_argument("--out", default="data/artifacts")
    ap.add_argument("--exclude-prefix", default="ofn-placeids-")
    args = ap.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print("set GITHUB_TOKEN", file=sys.stderr)
        return 2
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    arts = []
    page = 1
    while True:
        r = requests.get(f"{API}/repos/{args.repo}/actions/artifacts",
                         headers=h, params={"per_page": 100, "page": page}, timeout=60)
        r.raise_for_status()
        batch = r.json().get("artifacts", [])
        arts += [a for a in batch if a.get("name", "").startswith(args.prefix)
                 and not a.get("name", "").startswith(args.exclude_prefix)
                 and not a.get("expired")]
        if len(batch) < 100:
            break
        page += 1
    print(f"downloading {len(arts)} artifact(s)…", file=sys.stderr)
    for a in arts:
        dest = out / a["name"]
        if dest.exists():
            continue
        r = requests.get(a["archive_download_url"], headers=h, timeout=300)
        if r.status_code != 200:
            print(f"skip {a['name']}: {r.status_code}", file=sys.stderr)
            continue
        dest.mkdir(parents=True, exist_ok=True)
        try:
            zipfile.ZipFile(io.BytesIO(r.content)).extractall(dest)
        except zipfile.BadZipFile:
            print(f"bad zip {a['name']}", file=sys.stderr)
            continue
        print(f"  {a['name']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
