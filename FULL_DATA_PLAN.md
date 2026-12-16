# onefivenine full-data plan — "essentially all of it"

**Owner:** Ashirvad Dwivedi
**Date:** 2026-12-16
**Status:** Awaiting approval
**Builds on:** `PLAN.md` (Tier 1 core, built and tested) and `BATCH_RESULTS.md`
(Alappuzha district pilot).

## Goal

Collect every public data point onefivenine displays or links to for a village /
place, and preserve it in a queryable relational store — no "load more" gaps.
After this collection is complete, build the explorable map on top of the same DB.

## What "essentially all of it" means

Three layers of data exist on the site:

1. **Village detail pages** (the rich Alalpur-style page): server-rendered
   village facts + nearby lists + POI previews.
2. **Linked hub/listing pages**: "more .." town/category listings and the
   other entity pages linked from a village (schools, colleges, PINs, rail,
   tourist places, nearby villages/cities).
3. **Linked place detail pages**: every `viewGGPlace&placeId=...` target.

The site exposes:
- **960,851** village detail URLs (`/india/villages/...`) in the sitemap.
- **95,662** town/category listing pages (`/india/Listing/Town/...`) +
  **10,576** places hubs (`/india/Places/...`).
- **Unique POI detail pages** (`/listing.do?method=viewGGPlace&placeId=...`):
  not in the sitemap; discovered from village/listing pages; estimated
  ~1–1.9 M unique placeIds before dedupe.
- **58k** school/college detail pages, **4,680** political constituency pages,
  **~12k** bank list + **~74k** IFSC detail pages, **23k** rail pages, plus
  mirrors (census villagers, surnames) if included.

### The one hard ceiling (site-side, not ours)
Town/category listing pages show **at most 20 POIs** per category and have no
pagination (`?pageNo=2` returns the same 20). So "all data the site links to"
is fully obtainable; POIs the site never exposes on any page are not.
We union every listing page + every place link found on every village page to
maximise coverage.

### What is not in static HTML
- **Weather** (`getVillageWeather` AJAX): live values, changes hourly; not
  archival. Plan: skip (or timestamped snapshots later if explicitly wanted).
- **Map pin / nearby AJAX** (`mapPinDetails`, `nearByPlacesByPlace`): loaded
  after page load via `.dont` endpoints; `robots.txt` disallows `*.dont*`.
  Plan: do not fetch `.dont` endpoints; coordinates for the later map come from
  an upstream join or a separately approved coordinate source.
- **Village talk/forum** (`listVillageTalk`): `.dont` AJAX; defer.

## Page inventory & priorities

| Priority | Dataset | Sitemap / source | Count | Why |
|---|---|---|---:|---|
| A (done) | States, districts, census districts | seed + sitemap | 1,487 | hierarchy root |
| A (done) | Mandal/taluk hubs | sitemap | 6,749 | core graph, villages/pins/schools/POIs |
| A (done) | PIN pages | sitemap | 25,891 | post offices, pin↔village edges |
| A (done) | School/college mandal lists | sitemap | 13,510 | school/college directory |
| A (done) | Bus routes | sitemap | 17,002 | routes + ordered stops |
| **B1** | **Village detail pages** | sitemap `/india/villages/...` | **960,851** | every Alalpur-style field + links |
| **B2** | **Town/category listings** | sitemap `/india/Listing/Town/...` | **95,662** | full 20-item category lists + placeIds |
| **B3** | **Places hubs** | sitemap `/india/Places/...` | **10,576** | category/taluk index pages |
| **B4** | **Place detail pages** | discovered placeId links | ~1–1.9 M unique | name, address, phone, map, reviews |
| **B5** | School/college details | sitemap `_School.html`, `_College.html` | 57,987 | email/website/type/about/reviews |
| C1 | Political constituencies | sitemap | 4,680 | assembly/parliament pages |
| C2 | Bank list + IFSC detail | sitemap (skip alias URLs) | 12,045 + 73,614 | full bank branch data |
| C3 | Rail stations + trains | sitemap | 23,323 | stations/timetables (some broken at source) |
| D1 | Census village mirror | sitemap | 640,188 | Census 2011 mirror; optional/low value |
| D2 | Surnames | sitemap | 489,754 | upstream/ECI-derived; optional |
| D3 | Weather | sitemap | 6,749 | live only; skip or snapshot |
| — | IFSC alias URLs | sitemap | 131,404 | duplicate SEO URLs; skip |
| — | Bus stages | sitemap | 51,922 | stops already come from route pages; skip |

**Core full-collection set (A + B): ~1.2M pages before deduping place details**
(village 960,851 + listings 95,662 + hubs 10,576 + ~58k institution details), plus
place detail pages once per unique placeId.

## Data model extensions

Keep the existing tables and add:

```
geo_node additions / fields
  site_village_id TEXT UNIQUE     -- hidden villageId (e.g. 3300840)
  lgd_code TEXT                   -- e.g. 254875
  census_code TEXT
  attrs JSON                      -- full village facts (below)

place (
  id TEXT PRIMARY KEY,            -- place:<placeId>
  place_id TEXT UNIQUE,           -- site numeric id
  name TEXT, phone TEXT, address TEXT,
  category TEXT,                  -- atms, busstops, temples, ...
  town TEXT, district TEXT, state TEXT,
  lat REAL, lng REAL,             -- if obtained from an allowed source
  attrs JSON,                     -- detail-page fields/reviews
  first_seen_at, last_seen_at
)

place_listing (
  page_url TEXT, category TEXT, ordinal INT,
  place_id TEXT, name TEXT, address TEXT, phone TEXT,
  distance_km REAL, raw JSON,
  PRIMARY KEY (page_url, category, ordinal)
)

village_detail (
  village_id TEXT PRIMARY KEY,    -- village:<canonical path>
  site_village_id TEXT, lgd_code TEXT,
  block_name TEXT, block_code TEXT, development_block_code TEXT,
  revenue_village_code TEXT, division TEXT, gram_panchayat TEXT,
  local_body_code TEXT, panchayat_samiti TEXT, zilla_parishad TEXT,
  wards INT, elevation_m REAL, std_code TEXT,
  assembly_constituency TEXT, mla TEXT, mla_party TEXT,
  parliament_constituency TEXT, mp TEXT, mp_party TEXT,
  sarpanch TEXT, pin_code TEXT, post_office TEXT,
  attrs JSON, source_url TEXT
)

institution_detail additions (school/college):
  email, website, university, public_private, medium, type,
  about, lat, lng, attrs JSON

review (
  id TEXT PRIMARY KEY, entity_type TEXT, entity_id TEXT,
  rating REAL, text TEXT, author TEXT, created_at TEXT
)
```

**New `geo_edge` relations from village pages:**
`nearby_village`, `nearby_city`, `border_district`, `highway`, `river`,
`nearby_rail_station`, `road_connect`, `health_centre`, `polling_booth`,
`has_place`, `has_school`, `has_college`, `has_poi` (already exists), and
`more_listing` (village → town/category listing page).
Every content entry is still preserved in `listing_item` (section, ordinal,
label, href, resolved id, raw).

## New parsers (one family, one `crawl` task dispatch)

| Parser | Page | Key extraction |
|---|---|---|
| `village_detail` | `/india/villages/<S>/<D>/<T>/<V>` (pretty URL; allowed by robots) | Hidden `villageId` → stable id; all admin/political/geographic fields; highways/rivers with distances; nearby villages/cities/districts/stations; health centres; polling stations; school/college lists; 16 POI preview sections (top 4 each); all "more .." links; all `viewGGPlace` links; every content row → `listing_item`. |
| `place_listing` | `/india/Listing/Town/<cat>/<D>/<T>` | All rows (≤20): name, address, phone, distance, category, `placeId`; emit `place_listing` + `place` stub + `geo_edge`; dedupe by placeId. |
| `place_hub` | `/india/Places/...` | Category/taluk index links; content listings. |
| `place_detail` | `/listing.do?method=viewGGPlace&placeId=...` | Name, address, phone, category, any static fields/reviews; merge into `place`; update `attrs`. |
| `institution_detail` | `/india/info/*_School.html`, `*_College.html` | Existing list fields + email/website/university/type/about/public-private/medium/reviews. |
| `political` | `/india/assembly/...`, `/india/parliament/...` | Constituency metadata if tier C1 is included. |
| `bank_list` / `ifsc_detail` | `/india/banks/...`, `/india/bank/ifsccode/...` | Branch rows (IFSC/MICR/address/contact/taluk/pin); skip `ifsc_alias` URLs. |
| `rail` | `RailwayStation`, `RailDetails` | Station + train schedule; mark "Some Problem" pages as source-broken. |

## Queue architecture & discovery

1. **Sitemap-seeded projects** (B1, B2, B3, B5, C1–C3, D1–D2): extend
   `seed_sitemaps.py` to write inventory files for each project. For large
   projects use **batched queue items**: 25–100 URLs per item
   (`payload: {"type": "...", "urls": [...]}`) so 1M pages do not create 1M hub
   queue rows. A failed URL is logged as `hub.failure("fetch", url, ...)` and
   does not fail the batch.
2. **Discovery-driven project for place details (B4)**:
   - Phase 1 (village pages + listings) writes `place` stubs and
     `place_listing` rows containing `placeId`.
   - `seed_discovered.py` reads the collected records (local JSONL or bucket
     export/Postgres), dedupes `placeId`s, emits batches for the
     `onefivenine-places` project.
   - Phase 3 fetches each unique place detail once, upserts `place`; all
     pages dedupe by numeric id.
3. **Relationships for map later**: every place/village row keeps canonical
   site links and ids; coordinates are added in a separate enrichment step
   after collection (upstream LGD/Census/DataMeet or approved site source).

## Scale, time and storage

Measured sample sizes:
- Village page: ~99 KB raw / **19.3 KB gz**.
- Town listing: ~31 KB raw / ~5–6 KB gz (20 items).
- Place detail: ~33 KB raw / ~7 KB gz.
- School/college detail / bank / rail: ~25–50 KB raw / ~5–10 KB gz.

| Dataset | Pages | Est. gz raw | Est. parsed rows |
|---|---:|---:|---:|
| Village details | 960,851 | ~18.5 GB | ~80–150 M (attrs + POIs + edges + listings) |
| Town listings + places hubs | 106,238 | ~0.6 GB | ~2–4 M |
| Place details (unique) | ~1–1.9 M | ~8–15 GB | ~1–2 M place rows + reviews |
| School/college details | 57,987 | ~0.5 GB | ~58k + reviews |
| Tier C (political/banks/rail) | ~118,000 | ~0.9 GB | ~150k |
| Tier D mirrors (census + surnames) | 1.13 M | ~7–10 GB | optional |
| **Core full set (A + B)** | **~2.2–3.1 M fetches** | **~28–35 GB gz** | **~100–160 M rows** |

- Raw archive gz fits easily in the 500 GB member bucket; **do not store raw
  uncompressed** for this scale (~150+ GB).
- **Loading at this scale:** single SQLite is for district pilots only. Full
  collection loads to partitioned Parquet by state (one file set per table) and
  optionally Postgres; `load.py` gets `--partition state` / parquet export mode.
- **Time at measured polite rate:** the site 429s at ~2.7 req/s; use
  **1 req/s aggregate** (2 workers × 2 s delay) by default.
  - 1M pages at 1 req/s ≈ 11.6 days; at 2 req/s ≈ 5.8 days; with additional
    IPs/proxies (after explicit approval and testing) can parallelise further.
  - Do **pilot first**, then state-by-state rollout, so failures never waste
    days.
- Local disk: final parsed Parquet/Postgres likely ~10–30 GB; raw gz ~30–35 GB
  can live in the bucket, not local disk.

## Soft 404s, IDs, refresh and rate/proxy layer (added after review)

- **Soft 404s:** each parser type has required structure markers; generic 200
  pages and site error pages return `status="empty"` with no records and never
  become nodes. (Implemented in `onefivenine/parsers/__init__.py`.)
- **IDs:** deterministic canonical path after redirects; old paths are
  `geo_alias` rows; ancestors come from the fetched page content.
- **Refresh:** sitemap `lastmod` is absent for most files and identical where
  present, so refresh is a re-crawl with **parsed-content hashes** (not raw
  HTML). The loader replaces each page's `listing_item` + `geo_edge_source` set
  in one transaction and expires edges no page asserts any more
  (`geo_edge.expired_at`).
- **Proxy / rate-limit layer:** `onefivenine/net.py` adds a per-proxy rate
  limiter, proxy rotation with cooldown/Retry-After handling, connection-pooled
  sessions, exponential backoff and retries. `collect_local.py` uses it for
  local batch runs with a proxy file/env; pool workers use the hub's lent proxy
  (`SCRAPE_PROXY`/`HTTPS_PROXY`) and hub backoff.

## Politeness / robots / rate policy

- Scrape only pretty URLs from sitemaps and links (allowed). Do **not** call
  `.dont` endpoints (`*.dont*` disallowed in robots.txt), including weather and
  map AJAX. This means no weather and no AJAX map pin from the site.
- Start at 1 req/s aggregate (`threads=1`, `delay_ms=2000`, `max_workers=2`);
  hard cap 4 req/s only after observation; hub backoff handles 429/403/503.
- Batch items so a few 429s retry cleanly; log failed URLs for reprocessing.

## Build order

1. **Phase B-pilot (Alalpur block/Belaganj)**
   - Save fixtures: Alalpur (already fetched), a small village, a large POI
     village (from another state).
   - Implement `parse_village_detail` + tests (assert all fields from the
     pasted Alalpur page: LGD 254875, block Belaganj, MLA Surendra Prasad
     Yadav, MP JITAN RAM MANJHI, pin 804403, 61 place links, 16 categories,
     polling stations, nearby villages/cities, etc.).
   - Pilot: scrape one taluk/block of villages + their "more" listings; load;
     QA all fields/links; compare against page text.
2. **Phase B-listings + discovery**
   - Implement `parse_place_listing`, `parse_place_hub`; test on
     `/Listing/Town/atms/Gaya/Belaganj` (20 items).
   - Build `seed_discovered.py`; implement `parse_place_detail`; verify a
     handful of `viewGGPlace` pages.
   - Re-run Alappuzha district pilot including village details + listings +
     place details; report storage/time and missing-link QA.
3. **Phase B-institutions**
   - Implement `institution_detail` parser for all school/college detail pages;
     merge into existing `school`/`college` tables.
4. **Phase C/D (completeness)**
   - Implement political, bank/IFSC, rail; optional mirrors census/surnames if
     approved. Keep `ifsc_alias`, bus stages, weather out.
5. **Scale-out**
   - Batched seeding per state; partitioned loader; state-by-state runs.
   - s1d-labs family setup and pool run last (per current decision), using the
     same `onefivenine` family repo with added projects + parsers.
6. **Map (after collection)**
   - Coordinates enrichment (separate approved source/upstream join), GeoJSON/
     PMTiles export, zoomable map with clustering, filters and click-through to
     records/listing provenance. Not part of this collection phase.

## QA / validation

- Field-level assertions on fixtures + stated-count reconciliation; warnings
  never drop records.
- Village coverage: every sitemap village URL fetched or logged failed;
  `page` provenance row per URL; captured `site_village_id` uniqueness.
- Link closure checks after loading:
  - every `viewGGPlace` placeId seen has a `place` stub; place details fetched
    once (no duplicate fetches);
  - every "more .." link resolves to a scraped `place_listing` page;
  - no orphan edges for loaded entity types (report out-of-scope gaps);
  - count of place rows per category/town matches listing page cardinality
    (≤20 rule noted).
- Rate-limit/error report per run: pages ok/failed, 429 retries, warnings.

## Deliverables before pool setup

- `village.py`, `place_listing.py`, `place_hub.py`, `place_detail.py`,
  `institution_detail.py` parsers + tests/fixtures.
- `seed_discovered.py`, batched queue seeding, loader extensions + Parquet
  partitioned loader.
- Updated `BATCH_RESULTS.md`/`FULL_DATA_RESULTS.md` from the district-level
  full pilot (village detail included) with counts, storage, timing and QA.

## Open decisions / defaults

1. Tier C/D inclusion: default build A+B+village details + school/college
   details first; add political/bank/rail and mirrors after pilot if desired.
2. Weather/AJAX map: skipped (robots-disallowed, live data); coordinates added
   in separate map phase from an approved source.
3. Batch size for queue items: 25 URLs/page batches initially.
4. Rate: 1 req/s start; proxies only if needed and approved.

## Risks

- 960k village pages + ~1M place details is a multi-day distributed run; site
  rate limits and broken links will cause retries — batch + state partitioning
  keeps progress resumable.
- Some village pages are sparse/empty or duplicate POIs; record everything,
  dedupe by site ids (`villageId`, `placeId`).
- Town listing 20-item cap is the site's own limit; no scraper can recover
  places never exposed.
- Coordinate/map quality depends on the separate enrichment source; collection
  keeps all site ids/names/addresses to support joins.
