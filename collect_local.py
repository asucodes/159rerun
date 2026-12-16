#!/usr/bin/env python3
"""Concurrent local/VM collector with checkpoint/resume and proxy/rate limiting.

Input: one URL per line, optionally '<type>\\t<url>'. Type inferred when omitted.

    python collect_local.py --urls shard.txt --records out.jsonl \
      --raw-dir data/raw --progress-db progress/shard.sqlite \
      --proxies-file proxies.txt --workers 8 --rate 1.0

Records are streamed to the JSONL as pages finish. With --progress-db, URLs that
already finished (ok/empty) are skipped on restart; failures are retried.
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

from onefivenine import fetch, net, records as rec_mod
from onefivenine.parsers import parse_page
import crawl


def parse_input_line(line: str):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "\t" in line:
        t, url = line.split("\t", 1)
        return t.strip(), url.strip()
    return None, line


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", required=True)
    ap.add_argument("--records", required=True, help="output JSONL (appended if exists)")
    ap.add_argument("--raw-dir", default="data/raw_batch")
    ap.add_argument("--stats", default="")
    ap.add_argument("--progress-db", default="", help="SQLite checkpoint/resume database")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--delay", type=float, default=0.0, help="optional extra sleep per worker")
    ap.add_argument("--rate", type=float, default=None, help="per-proxy requests/second (default 1.0)")
    ap.add_argument("--proxy", action="append", default=[], help="proxy URL (repeatable)")
    ap.add_argument("--proxies-file", help="file with one proxy per line")
    ap.add_argument("--max-attempts", type=int, default=5)
    ap.add_argument("--cooldown", type=float, default=30.0)
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--no-raw", action="store_true")
    args = ap.parse_args(argv)

    proxies = list(args.proxy)
    if args.proxies_file:
        for line in Path(args.proxies_file).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                proxies.append(line)
    env_proxies = os.environ.get("ONEFIVENINE_PROXIES", "")
    if env_proxies:
        proxies.extend(p.strip() for p in env_proxies.split(",") if p.strip())
    rate = args.rate if args.rate is not None else (1.0 / args.delay if args.delay else 1.0)
    fetcher = net.Fetcher(
        proxies=proxies or [None],
        rate_per_s=rate,
        max_attempts=args.max_attempts,
        timeout=args.timeout,
        default_cooldown=args.cooldown,
    )

    entries = []
    for line in Path(args.urls).read_text().splitlines():
        p = parse_input_line(line)
        if p:
            entries.append(p)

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

    todo = [(pt, url) for pt, url in entries if url not in done]
    skipped = len(entries) - len(todo)

    Path(args.records).parent.mkdir(parents=True, exist_ok=True)
    raw_root = Path(args.raw_dir)
    lock = threading.Lock()
    stats = {
        "pages_ok": 0, "pages_failed": 0, "pages_empty": 0, "pages_skipped": skipped,
        "bytes_fetched": 0, "raw_gz_bytes": 0,
        "records_by_table": Counter(), "records_total": 0,
        "by_type": Counter(), "failed": [], "soft404": [], "warnings": [],
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    t0 = time.time()

    def mark(url, page_type, status):
        if progress is None:
            return
        progress.execute(
            "INSERT OR REPLACE INTO progress (url,type,status,updated_at) VALUES (?,?,?,?)",
            (url, page_type, status, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
        )
        progress.commit()

    def one(page_type, url):
        r = fetcher.get(url)
        html = r["text"]
        final_url = r["final_url"]
        status = r["status"]
        elapsed = r["elapsed"]
        if not r["ok"] or html is None or (status is not None and status >= 400):
            return {"page_type": page_type, "url": url, "ok": False, "status": status,
                    "error": r.get("error") or "fetch failed", "elapsed": elapsed}
        final_url = final_url or url
        if not page_type:
            page_type = crawl.infer_type(final_url)
        res = parse_page(page_type, html, final_url)
        gz = gzip.compress(html.encode("utf-8"))
        raw_path = None
        if not args.no_raw:
            slug = fetch.page_slug(final_url)
            out = raw_root / page_type / slug[:2]
            out.mkdir(parents=True, exist_ok=True)
            raw_path = out / (slug + ".html.gz")
            raw_path.write_bytes(gz)
        if res.get("status") == "empty":
            return {"ok": False, "empty": True, "page_type": page_type, "url": url,
                    "final_url": final_url, "status": status, "error": res.get("reason"),
                    "elapsed": elapsed, "warnings": []}
        parsed = list(res["records"])
        recs = rec_mod.page_records(url, final_url, page_type, status, parsed,
                                    str(raw_path) if raw_path else None) + parsed
        return {
            "ok": True, "page_type": page_type, "url": url, "final_url": final_url,
            "status": status, "html_bytes": len(html.encode("utf-8")), "gz_bytes": len(gz),
            "elapsed": elapsed, "records": recs, "counts": res["counts"],
            "warnings": res.get("warnings") or [],
        }

    with open(args.records, "a", encoding="utf-8") as out_f:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(one, pt, url) for pt, url in todo]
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
                        if r.get("empty"):
                            stats["pages_empty"] += 1
                            stats["soft404"].append({"url": r["url"], "final_url": r.get("final_url"),
                                                     "type": r.get("page_type"), "reason": r.get("error")})
                            mark(r["url"], r.get("page_type"), "empty")
                        else:
                            stats["pages_failed"] += 1
                            stats["failed"].append({"url": r["url"], "status": r["status"], "error": r["error"]})
                        continue
                    for rid, data in r["records"]:
                        out_f.write(json.dumps({"record_id": rid, "data": data}, ensure_ascii=False) + "\n")
                        stats["records_by_table"][data.get("_table", "?")] += 1
                    out_f.flush()
                    mark(r["url"], r["page_type"], "ok")
                    stats["pages_ok"] += 1
                    stats["bytes_fetched"] += r["html_bytes"]
                    stats["raw_gz_bytes"] += r["gz_bytes"]
                    stats["by_type"][r["page_type"]] += 1
                    for w in r["warnings"]:
                        stats["warnings"].append({"url": r["final_url"], "warning": w})
                    stats["records_total"] += len(r["records"])
                if args.delay:
                    time.sleep(args.delay)
                if stats["pages_ok"] and stats["pages_ok"] % 100 == 0:
                    print(f"  {stats['pages_ok']} pages ok, {stats['pages_failed']} failed, "
                          f"{stats['pages_empty']} empty, skipped {skipped}, {time.time()-t0:.0f}s",
                          file=sys.stderr)

    if progress is not None:
        progress.commit()
        progress.close()
    elapsed = time.time() - t0
    stats["elapsed_s"] = round(elapsed, 2)
    stats["pages_per_s"] = round(stats["pages_ok"] / elapsed, 2) if elapsed else 0
    stats["proxy_stats"] = fetcher.stats()
    fetcher.close()
    stats = {k: (dict(v) if isinstance(v, Counter) else v) for k, v in stats.items()}
    if args.stats:
        Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
        Path(args.stats).write_text(json.dumps(stats, indent=2))
    print(json.dumps({
        "pages_ok": stats["pages_ok"], "pages_failed": stats["pages_failed"],
        "pages_empty": stats["pages_empty"], "pages_skipped": stats["pages_skipped"],
        "elapsed_s": stats["elapsed_s"], "pages_per_s": stats["pages_per_s"],
        "bytes_fetched": stats["bytes_fetched"], "raw_gz_bytes": stats["raw_gz_bytes"],
        "records_total": stats["records_total"],
        "by_type": stats["by_type"], "records_by_table": stats["records_by_table"],
        "warnings": len(stats["warnings"]), "failed": stats["failed"][:5],
    }, indent=2))
    return 0 if stats["pages_failed"] == 0 or stats["pages_ok"] > 0 or stats["pages_skipped"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
