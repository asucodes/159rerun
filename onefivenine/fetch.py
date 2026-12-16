"""Fetching helpers: polite GET with metrics, encoding repair, canonical URL, raw gz save."""
from __future__ import annotations

import gzip
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

try:  # available in pool jobs
    from scrape_hub_client import timed_get  # type: ignore
except Exception:  # local development without the sdk
    timed_get = None

BASE = "https://www.onefivenine.com"
UA = "s1d-labs scraper (https://github.com/s1d-labs)"


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    return s


def fix_encoding(r: requests.Response) -> str:
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding or "utf-8"
    return r.text


def get(session: requests.Session, url: str, hub=None, timeout: float = 30):
    """GET a page. Returns (text, final_url, status) or (None, url, status_or_None)."""
    if hub is not None and timed_get is not None:
        r = timed_get(hub, session, url, timeout=timeout)
    else:
        try:
            r = session.get(url, timeout=timeout)
        except requests.RequestException:
            return None, url, None
    if r is None:
        return None, url, None
    text = fix_encoding(r)
    return text, r.url, r.status_code


def page_slug(url: str) -> str:
    """Filesystem-safe slug for a page URL (for raw upload paths and fixture names)."""
    p = urlsplit(url)
    parts = [x for x in p.path.split("/") if x.strip()]
    slug = "--".join(parts) or "home"
    if p.query:
        slug += "--" + p.query
    slug = "".join(c if c.isalnum() or c in "-_." else "_" for c in slug)
    return slug[:180]


def save_raw_gz(text: str, out_dir: str | Path, url: str, prefix: str = "") -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = (prefix + "-" if prefix else "") + page_slug(url) + ".html.gz"
    path = out / name
    path.write_bytes(gzip.compress(text.encode("utf-8")))
    return path


def polite_sleep(delay_ms: int):
    time.sleep(max(0.0, delay_ms / 1000.0))
