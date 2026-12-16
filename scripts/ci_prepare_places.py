#!/usr/bin/env python3
"""Build the places inventory from all previous `ofn-placeids-*` artifacts.

Used by the GitHub Actions `places` stage: lists artifacts in this repo via
the API, downloads the small `place_urls.txt` files in parallel, dedupes, and
writes places.txt.gz (lines `place_detail<TAB>url`).
"""
from __future__ import annotations

import argparse
import concurrent.futures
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
    ap.add_argument("--download-workers", type=int, default=12)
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

    def download(a):
        url = a.get("archive_download_url")
        if not url:
            return set(), None
        for attempt in range(3):
            try:
                r = requests.get(url, headers=h, timeout=180)
                if r.status_code != 200:
                    return set(), f"{a.get('name')}: {r.status_code}"
                try:
                    z = zipfile.ZipFile(io.BytesIO(r.content))
                except zipfile.BadZipFile:
                    return set(), None
                out = set()
                for name in z.namelist():
                    if name.endswith("place_urls.txt") or name == "place_urls.txt":
                        for line in z.read(name).decode("utf-8", "replace").splitlines():
                            line = line.strip()
                            if line and not line.startswith("#"):
                                out.add(line)
                return out, None
            except requests.RequestException as e:
                if attempt == 2:
                    return set(), f"{a.get('name')}: {e}"
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.download_workers) as ex:
        for out, err in ex.map(download, artifacts):
            done += 1
            if err:
                print(f"skip {err}", file=sys.stderr)
            seen |= out
            if done % 50 == 0:
                print(f"  {done}/{len(artifacts)} artifacts, {len(seen)} unique URLs", file=sys.stderr)
    lines = sorted(seen)
    with gzip.open(args.out, "wt", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))
    print(f"wrote {args.out}: {len(lines)} unique place URLs", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
