#!/usr/bin/env python3
"""Fetch per-village AJAX data endpoints (and optional place reviews), with
concurrency, checkpoint/resume and proxy/rate limiting.

    python enrich_village.py --villages shard.jsonl \
      --records apis_shard.jsonl --raw-dir data/raw_apis \
      --progress-db progress/apis_shard.sqlite \
      --proxies-file proxies.txt --workers 8 --rate 1.0
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from onefivenine import apis, fetch, net, records


def load_villages(path: Path):
    out, seen = [], set()
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        d = obj.get("data") if "data" in obj else obj
        if d.get("_table") == "village_detail":
            vid, url = d.get("site_village_id"), d.get("source_url")
            if vid and url and str(vid) not in seen:
                seen.add(str(vid))
                out.append({"village_id": str(vid), "name": d.get("name"), "url": url})
    return out


def load_places(path: Path):
    out, seen = [], set()
    if not path or not path.exists():
        return out
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        d = obj.get("data") if "data" in obj else obj
        if d.get("_table") == "place" and d.get("detail_url") and d.get("place_id"):
            pid = str(d["place_id"])
            if pid not in seen:
                seen.add(pid)
                out.append({"place_id": pid, "name": d.get("name")})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--villages", required=True)
    ap.add_argument("--places")
    ap.add_argument("--records", required=True)
    ap.add_argument("--raw-dir", default="data/raw_apis")
    ap.add_argument("--stats", default="")
    ap.add_argument("--progress-db", default="")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--delay", type=float, default=0.0)
    ap.add_argument("--rate", type=float, default=1.0)
    ap.add_argument("--proxy", action="append", default=[])
    ap.add_argument("--proxies-file")
    ap.add_argument("--max-attempts", type=int, default=5)
    ap.add_argument("--cooldown", type=float, default=30.0)
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--no-raw", action="store_true")
    args = ap.parse_args(argv)

    proxies = list(args.proxy)
    if args.proxies_file:
        proxies += [l.strip() for l in Path(args.proxies_file).read_text().splitlines()
                    if l.strip() and not l.startswith("#")]
    envp = os.environ.get("ONEFIVENINE_PROXIES", "")
    if envp:
        proxies += [p.strip() for p in envp.split(",") if p.strip()]
    fetcher = net.Fetcher(proxies=proxies or [None], rate_per_s=args.rate,
                          max_attempts=args.max_attempts, timeout=args.timeout,
                          default_cooldown=args.cooldown)

    villages = load_villages(Path(args.villages))
    places = load_places(Path(args.places)) if args.places else []
    tasks = []
    for v in villages:
        for page_type, url, parser in apis.village_api_urls(v["village_id"], v["url"]):
            tasks.append((page_type, url, parser, {"village_id": v["village_id"]}))
    for pl in places:
        tasks.append(("place_reviews", apis.review_url(pl["place_id"]), apis.parse_reviews,
                      {"place_id": pl["place_id"]}))

    done = set()
    progress = None
    if args.progress_db:
        Path(args.progress_db).parent.mkdir(parents=True, exist_ok=True)
        progress = sqlite3.connect(args.progress_db, check_same_thread=False)
        progress.execute("PRAGMA journal_mode=WAL")
        progress.execute("PRAGMA synchronous=NORMAL")
        progress.execute("""CREATE TABLE IF NOT EXISTS progress (
            url TEXT PRIMARY KEY, type TEXT, status TEXT, updated_at TEXT)""")
        progress.commit()
        done = {r[0] for r in progress.execute(
            "SELECT url FROM progress WHERE status IN ('ok','empty')")}
    todo = [t for t in tasks if t[1] not in done]
    skipped = len(tasks) - len(todo)

    raw_root = Path(args.raw_dir)
    lock = threading.Lock()
    stats = {"pages_ok": 0, "pages_failed": 0, "pages_skipped": skipped, "failed": [], "warnings": [],
             "by_type": Counter(), "records_by_table": Counter(), "records_total": 0}
    t0 = time.time()

    def one(page_type, url, parser, kw):
        r = fetcher.get(url)
        if not r["ok"] or not r["text"]:
            return {"ok": False, "page_type": page_type, "url": url, "status": r.get("status"),
                    "error": r.get("error")}
        html = r["text"]
        final_url = r["final_url"] or url
        res = parser(html, final_url, **kw)
        raw_path = None
        if not args.no_raw:
            slug = fetch.page_slug(final_url)
            out = raw_root / page_type / slug[:2]
            out.mkdir(parents=True, exist_ok=True)
            raw_path = out / (slug + ".html.gz")
            raw_path.write_bytes(gzip.compress(html.encode("utf-8")))
        parsed = list(res.get("records") or [])
        recs = records.page_records(url, final_url, page_type, r.get("status"), parsed,
                                    str(raw_path) if raw_path else None) + parsed
        return {"ok": True, "page_type": page_type, "url": url, "final_url": final_url,
                "records": recs, "warnings": res.get("warnings") or []}

    Path(args.records).parent.mkdir(parents=True, exist_ok=True)
    with open(args.records, "a", encoding="utf-8") as out_f:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(one, *t) for t in todo]
            for fut in as_completed(futs):
                try:
                    r = fut.result()
                except Exception as e:  # noqa: BLE001
                    with lock:
                        stats["pages_failed"] += 1
                        stats["failed"].append({"url": "?", "error": f"{type(e).__name__}: {e}"})
                    continue
                with lock:
                    if not r["ok"]:
                        stats["pages_failed"] += 1
                        stats["failed"].append({"type": r["page_type"], "url": r["url"],
                                                "status": r.get("status"), "error": r.get("error")})
                        continue
                    for rid, data in r["records"]:
                        out_f.write(json.dumps({"record_id": rid, "data": data}, ensure_ascii=False) + "\n")
                        stats["records_by_table"][data.get("_table", "?")] += 1
                    out_f.flush()
                    if progress is not None:
                        progress.execute(
                            "INSERT OR REPLACE INTO progress (url,type,status,updated_at) VALUES (?,?,?,?)",
                            (r["url"], r["page_type"], "ok",
                             time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
                        progress.commit()
                    stats["pages_ok"] += 1
                    stats["by_type"][r["page_type"]] += 1
                    stats["records_total"] += len(r["records"])
                    for w in r["warnings"]:
                        stats["warnings"].append({"url": r["final_url"], "warning": w})
                if args.delay:
                    time.sleep(args.delay)
                if stats["pages_ok"] and stats["pages_ok"] % 100 == 0:
                    print(f"  {stats['pages_ok']} api pages ok, {stats['pages_failed']} failed, "
                          f"skipped {skipped}, {time.time()-t0:.0f}s", file=sys.stderr)

    if progress is not None:
        progress.commit()
        progress.close()
    elapsed = time.time() - t0
    stats["elapsed_s"] = round(elapsed, 2)
    stats["pages_per_s"] = round(stats["pages_ok"] / elapsed, 2) if elapsed else 0
    stats["proxy_stats"] = fetcher.stats()
    fetcher.close()
    stats["by_type"] = dict(stats["by_type"])
    stats["records_by_table"] = dict(stats["records_by_table"])
    if args.stats:
        Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
        Path(args.stats).write_text(json.dumps(stats, indent=2))
    print(json.dumps({k: stats[k] for k in ["pages_ok", "pages_failed", "pages_skipped",
                                             "elapsed_s", "pages_per_s", "records_total",
                                             "by_type", "records_by_table"]}, indent=2))
    return 0 if stats["pages_failed"] == 0 or stats["pages_ok"] > 0 or stats["pages_skipped"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
