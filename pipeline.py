#!/usr/bin/env python3
"""End-to-end sharded pipeline for the full onefivenine India scrape.

Stages: villages -> apis -> listings -> places -> load -> export

Every stage is resumable: collectors keep a SQLite progress DB per shard and the
pipeline writes .done markers only for shards with zero failed pages. Re-running
the same command skips completed shards and retries failed URLs.

    python pipeline.py --workdir data/full_run --proxies-file proxies.txt \
        --workers 8 --rate 1.0

Smoke test with a tiny subset:
    python pipeline.py --workdir data/smoke --limit 1 --workers 2 --rate 2
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
INV = HERE / "data" / "inventory"


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def read_lines(path: Path) -> list[str]:
    return [l.strip() for l in path.read_text().splitlines() if l.strip() and not l.startswith("#")]


def write_shards(lines: list[str], root: Path, prefix: str, size: int) -> list[Path]:
    root.mkdir(parents=True, exist_ok=True)
    for old in root.glob(f"{prefix}_*.txt"):
        old.unlink()
    files = []
    for i in range(0, len(lines), size):
        p = root / f"{prefix}_{i // size:04d}.txt"
        p.write_text("\n".join(lines[i:i + size]) + "\n")
        files.append(p)
    return files


def run_cmd(cmd: list[str], log_path: Path) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as lf:
        lf.write(f"\n=== {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {' '.join(cmd)}\n")
        lf.flush()
        p = subprocess.run(cmd, cwd=str(HERE), stdout=lf, stderr=subprocess.STDOUT)
    return p.returncode


def stats_failed(path: Path) -> int | None:
    try:
        return int(json.loads(path.read_text()).get("pages_failed", 0))
    except Exception:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="onefivenine full sharded pipeline")
    ap.add_argument("--workdir", default="data/full_run")
    ap.add_argument("--villages-inventory", default="")
    ap.add_argument("--listings-inventory", default="")
    ap.add_argument("--stages", default="villages,apis,listings,places,load,export",
                    help="comma list or 'all'")
    ap.add_argument("--proxies-file")
    ap.add_argument("--proxy", action="append", default=[])
    ap.add_argument("--rate", type=float, default=1.0, help="per-proxy requests/second")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--max-attempts", type=int, default=5)
    ap.add_argument("--cooldown", type=float, default=30.0)
    ap.add_argument("--shard-size", type=int, default=5000, help="village URLs per shard")
    ap.add_argument("--listing-shard-size", type=int, default=5000)
    ap.add_argument("--place-shard-size", type=int, default=25000)
    ap.add_argument("--limit", type=int, default=0,
                    help="cap inventory entries per source (smoke test)")
    ap.add_argument("--seed-missing-inventory", action="store_true",
                    help="run seed_sitemaps.py if a needed inventory file is missing")
    ap.add_argument("--delete-sqlite-after-export", action="store_true")
    args = ap.parse_args(argv)

    work = Path(args.workdir)
    if not work.is_absolute():
        work = HERE / work
    stages = set(["villages", "apis", "listings", "places", "load", "export"]
                 if args.stages == "all" else [s.strip() for s in args.stages.split(",") if s.strip()])
    for d in ["shards", "records/villages", "records/apis", "records/listings", "records/places",
              "raw", "progress/villages", "progress/apis", "progress/listings", "progress/places",
              "stats/villages", "stats/apis", "stats/listings", "stats/places",
              "logs", "done/villages", "done/apis", "done/listings", "done/places",
              "done/load", "done/export", "db", "parquet"]:
        (work / d).mkdir(parents=True, exist_ok=True)

    proxy_args = []
    if args.proxies_file:
        proxy_args += ["--proxies-file", args.proxies_file]
    for p in args.proxy:
        proxy_args += ["--proxy", p]
    net_args = proxy_args + ["--rate", str(args.rate), "--max-attempts", str(args.max_attempts),
                             "--cooldown", str(args.cooldown)]

    def done_path(stage, name):
        return work / "done" / stage / f"{name}.done"

    def is_done(stage, name):
        return done_path(stage, name).exists()

    def mark_done(stage, name):
        p = done_path(stage, name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n")

    # -------- inventories
    v_inv = Path(args.villages_inventory) if args.villages_inventory else INV / "onefivenine-village-details.txt"
    l_inv = Path(args.listings_inventory) if args.listings_inventory else INV / "onefivenine-place-listings.txt"
    if args.seed_missing_inventory and (not v_inv.exists() or not l_inv.exists()):
        log("running seed_sitemaps.py to build inventories...")
        rc = run_cmd([PY, str(HERE / "seed_sitemaps.py")], work / "logs" / "seed_sitemaps.log")
        if rc != 0:
            log(f"seed_sitemaps failed rc={rc}; see logs/seed_sitemaps.log")
            return rc

    def inventory_lines(path: Path):
        if not path.exists():
            return None
        lines = read_lines(path)
        if args.limit:
            lines = lines[:args.limit]
        return lines

    # -------- villages
    v_shards = []
    if "villages" in stages or "apis" in stages or "places" in stages or "load" in stages:
        lines = inventory_lines(v_inv)
        if lines is not None:
            v_shards = write_shards(lines, work / "shards", "villages", args.shard_size)
            log(f"villages inventory: {len(lines)} URLs, {len(v_shards)} shard(s)")

    if "villages" in stages and v_shards:
        for shard in v_shards:
            name = shard.stem
            if is_done("villages", name):
                continue
            log(f"villages: {name} ({sum(1 for _ in open(shard))} URLs)")
            records = work / "records/villages" / f"{name}.jsonl"
            stats = work / "stats" / "villages" / f"{name}.json"
            cmd = [PY, str(HERE / "collect_local.py"), "--urls", str(shard),
                   "--records", str(records), "--raw-dir", str(work / "raw"),
                   "--progress-db", str(work / "progress/villages" / f"{name}.sqlite"),
                   "--stats", str(stats), "--workers", str(args.workers)] + net_args
            rc = run_cmd(cmd, work / "logs" / f"villages-{name}.log")
            failed = stats_failed(stats)
            if rc == 0 and failed == 0:
                mark_done("villages", name)
            else:
                log(f"villages {name} incomplete (rc={rc}, failed={failed}); rerun to retry")

    # -------- village APIs (6 per village)
    if "apis" in stages and v_shards:
        for shard in v_shards:
            name = shard.stem
            if is_done("apis", name):
                continue
            vrec = work / "records/villages" / f"{name}.jsonl"
            if not vrec.exists():
                continue
            log(f"apis: {name}")
            records = work / "records/apis" / f"{name}.jsonl"
            stats = work / "stats" / "apis" / f"{name}.json"
            cmd = [PY, str(HERE / "enrich_village.py"), "--villages", str(vrec),
                   "--records", str(records), "--raw-dir", str(work / "raw"),
                   "--progress-db", str(work / "progress/apis" / f"{name}.sqlite"),
                   "--stats", str(stats), "--workers", str(args.workers)] + net_args
            rc = run_cmd(cmd, work / "logs" / f"apis-{name}.log")
            failed = stats_failed(stats)
            if rc == 0 and failed == 0:
                mark_done("apis", name)
            else:
                log(f"apis {name} incomplete (rc={rc}, failed={failed}); rerun to retry")

    # -------- listings
    l_shards = []
    lines_l = inventory_lines(l_inv)
    if lines_l is not None:
        l_shards = write_shards(lines_l, work / "shards", "listings", args.listing_shard_size)
        log(f"listing inventory: {len(lines_l)} URLs, {len(l_shards)} shard(s)")
    if "listings" in stages and l_shards:
        for shard in l_shards:
            name = shard.stem
            if is_done("listings", name):
                continue
            log(f"listings: {name} ({sum(1 for _ in open(shard))} URLs)")
            records = work / "records/listings" / f"{name}.jsonl"
            stats = work / "stats" / "listings" / f"{name}.json"
            cmd = [PY, str(HERE / "collect_local.py"), "--urls", str(shard),
                   "--records", str(records), "--raw-dir", str(work / "raw"),
                   "--progress-db", str(work / "progress/listings" / f"{name}.sqlite"),
                   "--stats", str(stats), "--workers", str(args.workers)] + net_args
            rc = run_cmd(cmd, work / "logs" / f"listings-{name}.log")
            failed = stats_failed(stats)
            if rc == 0 and failed == 0:
                mark_done("listings", name)
            else:
                log(f"listings {name} incomplete (rc={rc}, failed={failed}); rerun to retry")

    # -------- place details (discovered from villages + listings)
    p_shards = []
    if "places" in stages or "load" in stages:
        discovered_file = work / "shards" / "places_all.txt"
        if "places" in stages:
            srcs = sorted((work / "records/villages").glob("*.jsonl")) + \
                   sorted((work / "records/listings").glob("*.jsonl"))
            if srcs:
                log(f"discovering placeIds from {len(srcs)} record file(s)…")
                cmd = [PY, str(HERE / "seed_discovered.py"), "--out", str(discovered_file)]
                for s in srcs:
                    cmd += ["--records", str(s)]
                rc = run_cmd(cmd, work / "logs" / "seed_discovered.log")
                if rc != 0:
                    log(f"seed_discovered failed rc={rc}")
                lines_p = read_lines(discovered_file) if discovered_file.exists() else []
                if args.limit:
                    lines_p = lines_p[:args.limit]
                if lines_p:
                    p_shards = write_shards(lines_p, work / "shards", "places", args.place_shard_size)
                    log(f"place inventory: {len(lines_p)} URLs, {len(p_shards)} shard(s)")
        if not p_shards and (work / "shards").exists():
            p_shards = sorted((work / "shards").glob("places_*.txt"))
    if "places" in stages and p_shards:
        for shard in p_shards:
            name = shard.stem
            if is_done("places", name):
                continue
            log(f"places: {name} ({sum(1 for _ in open(shard))} URLs)")
            records = work / "records/places" / f"{name}.jsonl"
            stats = work / "stats" / "places" / f"{name}.json"
            cmd = [PY, str(HERE / "collect_local.py"), "--urls", str(shard),
                   "--records", str(records), "--raw-dir", str(work / "raw"),
                   "--progress-db", str(work / "progress/places" / f"{name}.sqlite"),
                   "--stats", str(stats), "--workers", str(args.workers)] + net_args
            rc = run_cmd(cmd, work / "logs" / f"places-{name}.log")
            failed = stats_failed(stats)
            if rc == 0 and failed == 0:
                mark_done("places", name)
            else:
                log(f"places {name} incomplete (rc={rc}, failed={failed}); rerun to retry")

    # -------- load into per-shard SQLite databases
    if "load" in stages:
        def load_group(stage, name, files):
            marker = done_path("load", f"{stage}_{name}")
            if marker.exists():
                return
            files = [f for f in files if f.exists()]
            if not files:
                return
            log(f"load {stage}_{name}")
            db = work / "db" / f"{stage}_{name}.sqlite"
            cmd = [PY, str(HERE / "load.py")]
            for f in files:
                cmd += ["--records", str(f)]
            cmd += ["--db", str(db)]
            rc = run_cmd(cmd, work / "logs" / f"load-{stage}-{name}.log")
            if rc == 0:
                marker.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n")
            else:
                log(f"load {stage}_{name} failed rc={rc}")

        for shard in v_shards:
            load_group("villages", shard.stem, [
                work / "records/villages" / f"{shard.stem}.jsonl",
                work / "records/apis" / f"{shard.stem}.jsonl",
            ])
        for shard in l_shards:
            load_group("listings", shard.stem, [work / "records/listings" / f"{shard.stem}.jsonl"])
        for shard in p_shards:
            load_group("places", shard.stem, [work / "records/places" / f"{shard.stem}.jsonl"])

    # -------- export Parquet
    if "export" in stages:
        if not done_path("export", "parquet").exists():
            log("exporting Parquet from SQLite shards…")
            cmd = [PY, str(HERE / "export_parquet.py"), "--db-dir", str(work / "db"),
                   "--out", str(work / "parquet")]
            if args.delete_sqlite_after_export:
                cmd.append("--delete-sqlite")
            rc = run_cmd(cmd, work / "logs" / "export_parquet.log")
            if rc == 0:
                done_path("export", "parquet").write_text(
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n")
            else:
                log(f"export failed rc={rc}")

    log(f"done (workdir: {work})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
