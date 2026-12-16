#!/usr/bin/env python3
"""onefivenine family crawl task.

Pool mode (run by the s1d runner): claims queue items, fetches each page with
timed_get, uploads raw gz, parses with the registered parser, records rows via
hub.record, marks the item done.

Local mode:
    python crawl.py --local <url> [--type TYPE]
    python crawl.py --fixture tests/pages/mandal_chengannur.html --url <final_url> --type mandal
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

from onefivenine import fetch, records
from onefivenine.parsers import REGISTRY, parse_page
import seed_sitemaps

try:
    from scrape_hub_client import HubClient, stop_flag as hub_stop_flag  # type: ignore
except Exception:  # local development without the sdk
    HubClient = None
    hub_stop_flag = None

PROJECT = os.environ.get("SCRAPE_POOL_PROJECT", "")
STOP = threading.Event()

TYPE_ALIASES = {
    "mandal_school_list": "school_list",
    "mandal_college_list": "school_list",
    "district_school_list": "school_list",
    "district_college_list": "school_list",
    "district_pin_list": "school_list",
    "village_other": "mandal",
    "census_district": "census_district",
    "state_page": "state_page",
    "district_page": "district_page",
    "bus_route": "bus_route",
    "mandal": "mandal",
    "pin": "pin",
    "places_listing": "place_listing",
    "places_hub": "place_hub",
    "school_detail": "institution_detail",
    "college_detail": "institution_detail",
    "village_detail": "village_detail",
    "place_listing": "place_listing",
    "place_detail": "place_detail",
}


def infer_type(url: str) -> str:
    raw = seed_sitemaps.classify(url)
    t = TYPE_ALIASES.get(raw, raw)
    if t not in REGISTRY:
        # try direct registry name
        if raw in REGISTRY:
            return raw
        raise KeyError(f"cannot infer parser type for {url!r} (classified {raw!r})")
    return t


def _get_stop_event():
    if hub_stop_flag is not None:
        try:
            return hub_stop_flag()
        except Exception:
            pass
    return STOP


def _install_signals():
    def on_sig(signum, _frame):
        STOP.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, on_sig)
        except Exception:
            pass


def run_local(url: str | None, fixture: str | None, page_type: str | None, save_raw: bool = False) -> int:
    requested_url = url or ""
    if fixture:
        html = Path(fixture).read_text(encoding="utf-8")
        final_url = url or ""
        status = 200
    else:
        if not url:
            print("--local needs a URL", file=sys.stderr)
            return 2
        session = fetch.new_session()
        html, final_url, status = fetch.get(session, url)
        if html is None:
            print(f"fetch failed: {url}", file=sys.stderr)
            return 1
    if page_type is None:
        if not final_url:
            print("--type is required when --url is omitted", file=sys.stderr)
            return 2
        page_type = infer_type(final_url)
    raw_key = None
    if save_raw:
        p = fetch.save_raw_gz(html, "data/raw", final_url or url or "fixture", prefix=page_type)
        raw_key = str(p)
        print(f"raw: {p}", file=sys.stderr)
    res = parse_page(page_type, html, final_url)
    if res.get("status") == "empty":
        print(json.dumps({"type": page_type, "status": "empty", "reason": res.get("reason"),
                          "final_url": final_url, "counts": res["counts"], "warnings": res["warnings"]},
                         ensure_ascii=False), file=sys.stderr)
        return 0
    recs = res["records"]
    for rid, data in records.page_records(requested_url, final_url or requested_url, page_type,
                                          status, recs, raw_key):
        print(json.dumps({"record_id": rid, "data": data}, ensure_ascii=False))
    for rid, data in recs:
        print(json.dumps({"record_id": rid, "data": data}, ensure_ascii=False))
    print(json.dumps({"type": page_type, "status": res.get("status", "ok"), "final_url": final_url,
                      "counts": res["counts"], "warnings": res["warnings"]}, ensure_ascii=False), file=sys.stderr)
    return 0


def run_pool() -> int:
    if HubClient is None:
        print("scrape_hub_client is not installed; pool mode needs the sdk", file=sys.stderr)
        return 2
    if not PROJECT:
        print("SCRAPE_POOL_PROJECT is not set", file=sys.stderr)
        return 2
    _install_signals()
    stop = _get_stop_event()
    deadline = time.time() + float(os.environ.get("SCRAPE_MAX_HOURS", "1")) * 3600 - 120
    hub = HubClient(
        PROJECT,
        job_index=int(os.environ.get("SCRAPE_JOB_INDEX", "0")),
        total_jobs=int(os.environ.get("SCRAPE_TOTAL_JOBS", "1")),
    )
    session = fetch.new_session()
    done = 0
    try:
        while time.time() < deadline and not stop.is_set():
            settings = hub.settings or {}
            if settings.get("paused"):
                time.sleep(30)
                continue
            items = hub.claim(1, steal=True, retry_failed=True)
            if not items:
                break
            item = items[0]
            key = item["key"]
            payload = item.get("payload") or {}
            url = payload.get("url")
            if not url:
                hub.complete([key], "failed", error="missing payload.url")
                continue
            page_type = payload.get("type")
            try:
                html, final_url, status = fetch.get(session, url, hub=hub, timeout=30)
            except Exception as e:  # noqa: BLE001
                hub.failure("fetch", key, f"{type(e).__name__}: {e}"[:200])
                hub.complete([key], "failed", error=f"fetch error: {type(e).__name__}")
                continue
            if html is None:
                hub.complete([key], "failed", error=f"http status {status}")
                continue
            if status is not None and status >= 400:
                hub.complete([key], "failed", error=f"http status {status}")
                continue
            if not page_type:
                try:
                    page_type = infer_type(final_url or url)
                except Exception as e:  # noqa: BLE001
                    hub.complete([key], "failed", error=f"unknown page type: {e}"[:200])
                    continue
            final_url = final_url or url
            try:
                res = parse_page(page_type, html, final_url)
            except Exception as e:  # noqa: BLE001
                hub.failure("parse", key, f"{type(e).__name__}: {e}"[:200])
                hub.complete([key], "failed", error=f"parse error: {type(e).__name__}"[:200])
                continue
            if res.get("status") == "empty":
                hub.metric("soft404", 1)
                hub.failure("soft404", key, str(res.get("reason"))[:200])
                hub.complete([key], "failed", error=str(res.get("reason"))[:200])
                continue
            # upload raw gz (provenance)
            raw_path = f"raw/{page_type}/{fetch.page_slug(final_url)}.html.gz"
            raw_uploaded = None
            try:
                uploaded = hub.upload_many([(raw_path, gzip.compress(html.encode("utf-8")), "application/gzip")])
                raw_uploaded = (uploaded or [{}])[0].get("key") or raw_path
            except Exception as e:  # noqa: BLE001 - raw upload must not lose parsed records
                hub.metric("raw_upload_errors", 1)
                hub.failure("raw_upload", key, f"{type(e).__name__}: {e}"[:200])
            parsed_records = res.get("records") or []
            for rid, data in records.page_records(url, final_url, page_type, status, parsed_records, raw_uploaded):
                hub.record(rid, data)
            for rid, data in parsed_records:
                hub.record(rid, data)
            if res.get("warnings"):
                hub.metric("parse_warnings", len(res["warnings"]))
                hub.failure("count_mismatch", key, "; ".join(str(w) for w in res["warnings"])[:200])
            hub.complete([key], "done", fetched=len(parsed_records))
            done += 1
            time.sleep(max(0.5, (settings.get("delay_ms", 0) or 0) / 1000.0))
        hub.close()
        return 0
    except BaseException as e:  # noqa: BLE001
        try:
            hub.close("failed", f"{type(e).__name__}: {e}"[:200])
        except Exception:
            pass
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description="onefivenine crawl task")
    ap.add_argument("--local", nargs="?", const="", default=None, help="fetch and parse one URL without a hub")
    ap.add_argument("--fixture", help="parse a saved HTML file without fetching")
    ap.add_argument("--url", help="canonical/final URL for --fixture or --local")
    ap.add_argument("--type", dest="page_type", help="page type (e.g. mandal, pin, school_list, bus_route)")
    ap.add_argument("--save-raw", action="store_true", help="local mode: save gz raw under data/raw")
    args = ap.parse_args(argv)
    if args.local is not None or args.fixture:
        url = args.local or args.url
        if args.local == "":
            url = args.url
        return run_local(url or None, args.fixture, args.page_type, args.save_raw)
    return run_pool()


if __name__ == "__main__":
    sys.exit(main())
