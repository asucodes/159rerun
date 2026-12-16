# onefivenine full scrape — runbook (one VM + 8 proxies)

This is the production runbook for the complete India scrape. It uses one VM
driving all 8 proxies through `pipeline.py`; GitHub Actions / scrape-hub is
optional and documented at the bottom.

## 1. VM + prerequisites

Recommended: Ubuntu/Debian VM, **4–8 vCPU, 8–16 GB RAM, 150–300 GB free disk**,
normal outbound bandwidth. Expected run: **~8–12 days** with 8 proxies at
1 req/s each (ramp to 1.5–2 req/s if 429s stay low).

```sh
git clone <this repo> onefivenine   # or copy the folder
cd onefivenine
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`proxies.txt` — one proxy per line, comments with `#` allowed:

```
http://user:pass@host1:port
http://user:pass@host2:port
...
```

Test them first (each should return 200):

```sh
while read -r p; do [ -z "$p" ] && continue; curl -s -o /dev/null -w "%{http_code} $p\n" -x "$p" --max-time 20 https://www.onefivenine.com/; done < proxies.txt
```

## 2. Run the whole thing

```sh
.venv/bin/python pipeline.py \
  --workdir data/full_run \
  --proxies-file proxies.txt \
  --workers 8 \
  --rate 1.0
```

Stages run in order, sharded, and are fully resumable:

1. **villages** — village detail pages (960,851)
2. **apis** — 6 per-village APIs (talk, tourist places, nearby places, how-to-reach, wikipedia, about-history)
3. **listings** — town/category listing pages (95,662); discovers full POI lists + placeIds
4. **places** — unique place detail pages (~1.8 M, from village + listing placeIds) for POI lat/lng
5. **load** — each shard into its own SQLite DB
6. **export** — all SQLite shards exported to partitioned Parquet via DuckDB

Useful options:
- `--stages villages,apis` — run selected stages only.
- `--limit 2` — smoke test (caps entries per inventory source).
- `--rate 1.5` — per-proxy requests/second (default 1.0; ramp after watching 429s).
- `--workers 8` — concurrent requests; 8 proxies × ~1 req/s ≈ 8 req/s aggregate.
- `--shard-size 5000`, `--listing-shard-size 5000`, `--place-shard-size 25000`.
- `--delete-sqlite-after-export` — remove shard SQLite files after Parquet export.
- `--seed-missing-inventory` — runs `seed_sitemaps.py` if inventories are absent.

## 3. Resume / failure handling

- Every shard has a SQLite progress DB under `workdir/progress/<stage>/`.
  Completed URLs (`ok` or soft-404 `empty`) are skipped on restart; failures retry.
- `.done` markers under `workdir/done/<stage>/` are written only for shards with
  **0 failed pages**. Re-run the exact same `pipeline.py` command to retry any
  incomplete shard.
- Check progress logs: `workdir/logs/<stage>-<shard>.log`; stats JSON:
  `workdir/stats/<stage>/<shard>.json`.
- If the process dies, just run the same command again. Streaming record writes
  and per-page progress commits make restarts safe (duplicates from a crash are
  handled by loader per-page set replacement).

## 4. Output layout

```
data/full_run/
  shards/villages_0000.txt ... listings_0000.txt ... places_0000.txt
  records/villages/*.jsonl, records/apis/*.jsonl, records/listings/*.jsonl, records/places/*.jsonl
  raw/<page_type>/<xx>/<slug>.html.gz        # raw gz archive (~84 GB total)
  progress/<stage>/<shard>.sqlite            # checkpoint/resume
  db/<stage>_<shard>.sqlite                  # reloadable SQLite shards
  parquet/<table>/*.parquet                  # final partitioned tables
  parquet/_manifest.json                     # table/file/row summary
  logs/, stats/, done/
```

Query Parquet with DuckDB (e.g. `SELECT * FROM read_parquet('parquet/village_detail/*.parquet')`).

Storage budget: raw gz ~84 GB + Parquet ~45–55 GB = **~135–145 GB**; JSONL is
temporary (~228 GB) and can be deleted after load/export.

## 5. Smoke test (already verified locally)

```sh
printf 'https://www.onefivenine.com/india/villages/Gaya/Belaganj/Alalpur\n' > /tmp/v.txt
printf 'https://www.onefivenine.com/india/Listing/Town/atms/Gaya/Belaganj\n' > /tmp/l.txt
.venv/bin/python pipeline.py --workdir data/smoke \
  --villages-inventory /tmp/v.txt --listings-inventory /tmp/l.txt \
  --workers 2 --rate 2 --limit 1
```

## 6. QA after collection

- `pytest -q` (parsers, APIs, refresh, proxy layer, export) — 78 tests.
- Per-shard stats/logs show ok/failed/empty/warnings; soft-404 pages never become nodes.
- Loader QA: `.venv/bin/python load.py --records <files> --db <db> --qa` checks
  orphan parents and unresolved listing references.
- Re-fetch a sample of pages and compare parsed-content hashes (`page.content_hash`)
  to detect drift; refresh is a re-crawl (sitemap `lastmod` is not usable).

## 7. Optional: s1d-labs hub / GitHub Actions distribution

The repo already matches the s1d family contract:
- `family.py` has projects for all tiers; `setup_family.py` registers projects,
  pools, probes and seeds queues from `data/inventory/*.txt` (set
  `ONEFIVENINE_SEED_LIMIT` for test; set `ONEFIVENINE_HUB_PROXY=IN` to borrow
  hub proxies).
- `crawl.py --local` + `scrape-check` work for hub pool tasks; a member lends
  Actions via the `s1d-labs/scrape-runner` template and registers the repo+token
  on scrape.s1d.me.
- Hub default proxy borrow limit per family is **4** — ask the hub owner to
  raise it to **8** if you want 8 proxied workers.
- The one-VM `pipeline.py` is recommended for the full run because it drives
  all 8 proxies without needing 8 concurrent Actions jobs and includes
  checkpoint/resume + Parquet export. `crawl.py` currently runs one page per
  queue item (Tier-1 task); use the VM pipeline for village/API/place tiers.

## 8. Excluded by decision

- Weather (live snapshot endpoint) — not scraped.
- Place reviews (sparse onefivenine GPlace widget) — not scraped.
- Banks/IFSC, rail, census village mirror, surnames — upstream mirrors, optional later.
