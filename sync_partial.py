#!/usr/bin/env python3
"""Build/refresh the localhost SQLite DB from whatever records exist so far.

Copies the base (pilot) DB if given, loads every records/*.jsonl under the
pipeline workdir across villages/apis/listings/places, atomically replaces the
output DB. Use --watch N to refresh every N seconds while the scrape runs.

    python sync_partial.py --run-dir data/lucknow_kanpur/run \
        --out data/localhost_live.sqlite \
        --base-db data/villages_test/onefivenine_villages.sqlite --watch 120
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def sync(run_dir: Path, out: Path, base: Path | None, delete_after_load: bool = True):
    tmp = out.with_name(out.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    if base and base.exists():
        shutil.copy2(base, tmp)
    record_files = []
    for stage in ("villages", "apis", "listings", "places"):
        record_files += sorted((run_dir / "records" / stage).glob("*.jsonl"))
    cmd = [sys.executable, str(HERE / "load.py")]
    for f in record_files:
        cmd += ["--records", str(f)]
    cmd += ["--db", str(tmp)]
    r = subprocess.run(cmd, cwd=str(HERE), capture_output=True, text=True)
    if r.returncode != 0:
        print("load failed:", r.stderr[-500:], flush=True)
        return None
    # quick summary
    con = sqlite3.connect(tmp)
    try:
        n_v = con.execute("SELECT COUNT(*) FROM village_detail").fetchone()[0]
        names = [x[0] for x in con.execute(
            "SELECT name FROM village_detail ORDER BY rowid DESC LIMIT 5")]
    finally:
        con.close()
    os.replace(tmp, out)
    print(f"[{time.strftime('%H:%M:%S')}] synced {len(record_files)} record files -> {out} "
          f"({n_v} villages; recent: {', '.join(names)})", flush=True)
    return n_v


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", default="data/lucknow_kanpur/run")
    ap.add_argument("--out", default="data/localhost_live.sqlite")
    ap.add_argument("--base-db", default="data/villages_test/onefivenine_villages.sqlite")
    ap.add_argument("--watch", type=int, default=0, help="refresh every N seconds")
    args = ap.parse_args(argv)
    run_dir = Path(args.run_dir)
    if not run_dir.is_absolute():
        run_dir = HERE / run_dir
    out = Path(args.out)
    if not out.is_absolute():
        out = HERE / out
    base = Path(args.base_db)
    if not base.is_absolute():
        base = HERE / base
    while True:
        sync(run_dir, out, base)
        if not args.watch:
            break
        time.sleep(args.watch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
