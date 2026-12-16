# onefivenine Alappuzha district batch — local end-to-end results

**Date:** 2026-12-16
**Scope:** one district (Alappuzha, Kerala) through the full local pipeline:
seed → fetch → parse → record → JSONL → SQLite relational DB → graph QA.
No s1d-labs pool/hub used yet.

## What was fetched

| Type | Pages | Notes |
|---|---:|---|
| State page (Kerala) | 1 | districts, state node |
| District page (Alappuzha) | 1 | 16 taluks, nearby, pins |
| Census district page | 1 | district totals + 6 subdistricts |
| Taluk/mandal hub pages | 15 | 16 requested; `Veliyanad` returned 404 at source |
| Mandal school/college lists | 26 | schools + colleges |
| City bus routes (sample) | 30 | across MTC, BMTC, AMTS, WBTC, KSRTC, etc. |
| PIN pages | 109 | every PIN referenced by the taluks |
| **Total** | **183 unique pages** | 1 source 404; 0 fetch failures in final set |

Raw HTML gz archive: **183 files, 3.07 MB** (avg 16.8 KB/page).
SQLite DB: **9.3 MB** (`data/batch/onefivenine_alappuzha.sqlite`).
Records JSONL before load: ~9.2 MB (incl. retry duplicates; loader upserts).

## Records loaded

| Table | Rows | Detail |
|---|---:|---|
| `geo_node` | 1,907 | 1,760 villages (864 hamlets, 717 localities, 93 official villages, 67 pin-page villages, 19 other villages), 109 pins, 16 taluks, 14 districts (Alappuzha + 13 from Kerala state page), 6 census subdistricts, 1 census district, 1 state |
| `geo_edge` | 2,987 | 851 pin↔village covers, 576 pin neighbours, 570 taluk↔POI, 223 taluk↔school, 145 taluk↔pin, 60 nearby-taluks, 60 nearby-districts, 60 nearby-cities, 60 nearby-airports, 53 nearby-rail, 31 taluk↔bank, 16 district↔taluk, 14 state↔district, 12 taluk↔college, 6 census subdistrict, 171 bus route↔other route, + others |
| `geo_edge_source` | 2,989 | one source row per page/ordinal |
| `listing_item` | 10,964 | content-only rows preserved (nav/footer/ads excluded) |
| `school` | 223 | 219 with PIN; across 8 taluks with rows |
| `college` | 12 | |
| `post_office` | 262 | across 93 PINs |
| `pin_company` | 2,245 | 1,960 registered companies + 285 LLPs/foreign |
| `bus_route` | 30 | |
| `bus_stop` | 872 | ordered stops |
| `district_totals` | 1 | census district totals |
| `subdistrict_population` | 6 | |
| `page` | 183 | provenance: URL, type, status, sha256, raw key |

## Graph navigation verified

- Path via `parent_id` recursive CTE:
  `Cheriyanad village → Chengannur taluk → Alappuzha district → Kerala state`.
- Chengannur taluk children: 102 hamlets, 11 official villages, 5 villages (from PIN pages), 2 localities, 1 other village.
- Cross-edges: e.g. Chengannur → `pin:688540` (Thirumalabhagom), `bank:CNRB0002913` (Canara Bank, Madanganj, MIS 305015201).
- PIN 110013 not in this district batch; Alappuzha PINs resolved 93/109 with post offices (others empty at source).

## Data quality and findings

- **0 parse failures** in the final batch; **0 warnings** across all 109 PIN pages.
- **Source anomalies captured, not dropped:**
  - Alappuzha district page says "14 taluks" but lists **16**.
  - 2 taluk pages have empty demographics sections (Karthikappally, Kuttanad).
  - Several college lists repeat the same numeric college id (e.g. `college:24207`): both listing rows kept, one college record, duplicate-id warning.
  - 1 bus route page had missing endpoints; warning only.
  - 6 district-listed PINs were not reachable from the taluk pages (outside batch/possibly stale).
- **25 orphan parents** are villages listed on PIN pages for neighbouring districts (Kottayam, Ernakulam, Kollam, Pathanamthitta) whose taluk pages were not fetched in this single-district batch; they close on a full run.
- **Unresolved references** are out-of-batch/placeholder entity types: neighbouring pins (152), `other_routes` for bus routes not fetched (170), banks deferred (31), tourist/rail/city placeholders (83). No unexplained missing references for loaded entities.

## Rate limit lesson

- First attempt: **8 workers × 0.2 s delay (~2.7 pages/s)** → site returned **429** after 35 pages.
- With exponential backoff and **1–2 workers × 1–1.5 s delay (~0.4–0.5 pages/s)**, all remaining pages succeeded; total 183 pages collected in ~5–6 minutes including backoff waits.
- **Recommendation for the pool:** start at **1 request/second aggregate** (`threads=1`, `delay_ms=2000`, `max_workers=2`; updated in `setup_family.py`), with the hub's automatic backoff. All core Tier 1 (~63,800 pages) ≈ 18 h at 1 req/s or ~9 h at 2 req/s.

## Scale projection for full core Tier 1 (63,788 pages)

- Raw gz: 3.07 MB / 183 × 63,788 ≈ **1.07 GB** (matches earlier ~1 GB estimate).
- SQLite: 9.3 MB / 183 × 63,788 ≈ **~3.2 GB upper bound** at this sample density (earlier estimate 1–2 GB; dense district sample includes lots of bus and PIN listing rows).
- Database + raw archive fit comfortably in the 500 GB member bucket.

## Pitch line

In a local end-to-end run on one Kerala district, **183 pages** produced **1,907 geographic nodes, 2,987 typed edges, 10,964 preserved listing rows, 223 schools, 12 colleges, 262 post offices, 2,245 registered companies/LLPs, and 30 bus routes with 872 stops** in a queryable **9.3 MB SQLite database**, with **0 parse failures** and every source discrepancy preserved as a warning.

## Reproduce

```sh
.venv/bin/python collect_local.py --urls data/batch/batch_b.txt \
  --records data/batch/batch_b.jsonl --raw-dir data/raw_batch \
  --stats data/batch/batch_b_stats.json --workers 2 --delay 1.0
.venv/bin/python load.py --records data/batch/batch_a.jsonl \
  --records data/batch/batch_a_retry2.jsonl --records data/batch/batch_b.jsonl \
  --db data/batch/onefivenine_alappuzha.sqlite --qa
```
