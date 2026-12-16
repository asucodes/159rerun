# onefivenine.com scraper — build plan

**Owner:** Ashirvad Dwivedi
**Date:** 2026-12-16 (revised after review)
**Status:** Awaiting approval — no scraping/building until approved.
**Full-collection extension:** see `FULL_DATA_PLAN.md` (village details, linked listings/places, full site data).

## Goal

Scrape and parse https://www.onefivenine.com/ into maintained records, then load
them into a relational database with a navigable geography graph. Start with
Tier 1 (hub pages that yield many records per fetch). Add proxies and the
distribution layer later if and when needed.

## Recon summary (16 Dec 2026)

- Server-rendered JSP (`.dont` / `.do` endpoints); no browser needed. Plain
  `requests`/`curl` returns 200 with full HTML.
- `https://www.onefivenine.com/sitemap_index.xml` lists 80 sitemap files with
  about 2.63 M URLs across 13 categories.
- `robots.txt` disallows `*.dont*`, `*.do*`, `/india/BusRoutes/*`,
  `/india/article/`; sitemaps and detail pages are allowed.
- Sitemap URLs can be stale: some 301 to a canonical URL (for example
  `Nicobars/Campbell-Bay/Laxminagar` -> `Great-Nicobar/Laxmi-Nagar`, which also
  moves the village to a different district). Follow redirects; the id is the
  canonical path after redirects and old paths become aliases.
- Unknown URLs answer HTTP 200 with a generic page (soft 404). Every page type
  has required structure markers; a page missing them gets status `empty` and
  writes no nodes. Site error pages ("Unknown Technical Error" / title
  "Some Problem") are treated the same way.
- Many pages are thin or mirror upstream data (Census 2011, PIN directory,
  IFSC, UDISE/AISHE, rail). The site's own value is in the hierarchy, the
  many-to-many links (PIN/village, taluk resources), bus routes, and
  user-edited content.
- Taluk/mandal pages are hubs: one page lists a taluk's official villages,
  other villages, hamlets, localities, PIN codes, banks, schools, colleges,
  hotels/POIs, demographics and nearby taluks/districts/stations.
- Rail sample `RailDetails/12544` returned "Unknown Technical Error"; probe
  rail pages in Phase 0 before committing to them. Rail and banks mostly copy
  upstream data (railway timetables, RBI IFSC list).
- Onefivenine data is public; writes/edits/forums need login and are out of
  scope for now.

## Scope — Tier 1

### Core Tier 1

| # | Project | Pages (approx.) | URL source | Yields |
|---|---|---:|---|---|
| 0 | `onefivenine-hierarchy` | 37 states + ~640 districts | state pages, district pages, census districts | state/district nodes, district totals, subdistrict stats, links |
| 1 | `onefivenine-mandals` | 6,752 | `/india/villag/<D>/<T>` | villages/hamlets/localities, pins, banks/schools/colleges/POIs, nearby links, demographics |
| 2 | `onefivenine-pins` | 25,891 | `/india/pincode/<PIN>` | pin, post offices, pin-village edges, neighbouring pins, companies |
| 3 | `onefivenine-school-lists` | 13,512 | `*_Mandal_Schools.html`, `*_Mandal_Colleges.html` | school and college directory rows |
| 5 | `onefivenine-bus` | 17,002 | `/india/BusRouteStage/..._Route.htm` | bus routes + ordered stops |

**Core total: ~63,800 pages.**

### Conditional Tier 1 (decide after Phase 0 probe / value check)

| # | Project | Pages | Note |
|---|---|---:|---|
| 4 | `onefivenine-banks` | ~12,145 | Mostly RBI IFSC data + SEO aliases; keep only if the site's district/taluk links matter. Default: defer, use RBI upstream. |
| 6 | `onefivenine-rail` | 23,323 | Probe in Phase 0; drop from Tier 1 if broken, and defer because railway timetable data has upstream sources. |

Conditional total ~35,500 pages. If both are dropped, Tier 1 stays ~64k pages.

Tier 2/3 (later): village detail pages (LGD/census/sarpanch/POIs), census
village pages, surnames, IFSC detail + aliases, places listings, weather,
travel places, reviews/forums.

### Storage estimate

Based on sampled raw/gzip sizes per page type:

| Scope | Raw HTML | Gzipped | Notes |
|---|---:|---:|---|
| Core Tier 1 (~64k pages) | ~4.6 GB | ~1.0 GB | hierarchy, mandals, pins, school lists, bus |
| Conditional banks + rail (~35k pages) | ~1.45 GB | ~0.3 GB | defer unless needed |
| Sitemaps | ~70 MB | ~70 MB | mostly plain XML |

Parsed typed records (core): ~1.2–2.0 M rows -> ~0.35–0.5 GB JSONL /
~0.15–0.2 GB Parquet; Postgres with indexes ~0.8–1.5 GB. Bucket total with raw
gz + parsed: ~1.5–2.0 GB.

**`listing_item` estimate (revised):** content sections only (no nav, header,
footer, ads, sidebar, "related" widgets). Mandal pages have ~150–400 content
entries each; PIN pages have sizable locality lists. Expect ~3–8 M rows
overall (~0.5–1.5 GB JSONL, ~0.2–0.4 GB Parquet, ~0.5–1.5 GB indexed DB).
**Re-estimate from the Phase 0 fixtures and a stratified sample of real pages
before the full run.** Keep raw gz for all Tier 1 pages for provenance and
re-parse.

## Architecture on s1d-labs infra

- Family repo `s1d-labs/onefivenine` (local first; created on scrape.s1d.me by
  the owner when ready).
- `scrape.json`: family, setup, tasks (`crawl`; optional `seed`).
- `family.py`: PROJECTS (one per project above), targets, probes, env.
- `setup_family.py`: register projects, `set_pool`, `set_probes`, `seed_queue`.
- Task `crawl` dispatches by `payload["type"]` to a parser; uses
  `timed_get`/`requests`, follows redirects, uploads raw gz via
  `hub.upload_many`, writes rows via `hub.record(id, data)`, calls
  `hub.complete`, respects `hub.settings` and `stop_flag()`. No secrets; OIDC
  auth.
- No proxies in v1; add only if the pool sees blocks. Distribution/load layer
  later.

### Request rate and politeness (explicit)

- Target **2 requests/second aggregate** across the pool; **hard cap 4 req/s**.
- Initial pool settings: `threads=1` per worker, `delay_ms=2000`,
  `max_workers=4` -> 4 workers x 0.5 req/s = 2 req/s.
- Expected wall time: core ~64k pages ≈ **9 h** at 2 req/s; all Tier 1 (~99k)
  ≈ **14 h**; at 1 req/s ≈ 18–28 h. Pause on `paused`, back off on 429/403/503
  via hub backoff; re-read `hub.settings` each claim.
- Robots: fetch sitemaps and detail pages only; do not call `.dont` list
  endpoints.

### Refresh plan

Checked 2026-12-16: most sitemaps have **no per-URL `lastmod`**; bus routes have
one identical date for all 17,002 URLs. `lastmod` is not usable for change
detection. Refresh is therefore a re-crawl (monthly for high-value states /
quarterly full), comparing a **parsed-content hash** (`page.content_hash`,
computed from canonical parsed records, not raw HTML, so ads/rotating widgets
do not count as changes). Refresh replaces each page's derived rows as a set:
delete old `listing_item` and `geo_edge_source` rows for the page, insert the
new set in one transaction; edges no longer asserted by any page get
`geo_edge.expired_at` set, while `last_seen_at` updates on every sighting.

## Repo layout

```
onefivenine/
  PLAN.md
  scrape.json
  family.py
  setup_family.py
  seed_sitemaps.py
  crawl.py
  onefivenine/
    fetch.py            # timed_get, encoding fix, canonical URL, raw gz upload
    ids.py              # canonical path ids, slug decode, key builders, alias helper
    records.py          # record shapes / builders
    parsers/
      __init__.py       # REGISTRY type -> parse function
      mandal.py
      pin.py
      school_list.py
      bus_route.py
      district.py
      bank_list.py      # only if banks kept
      rail.py           # only if rail kept
  tests/
    pages/              # saved HTML fixtures (2-3 per page type)
    test_parsers.py
  requirements.txt      # requests, lxml, pytest
  data/raw/             # local raw output for development
```

## Data model

### Geography as a relational graph

```
geo_node(id PK, type, name, parent_id, state_id, district_id, taluk_id,
         kind, canonical_url UNIQUE, lgd_code, census_code, lat, lng,
         attrs JSONB, first_seen_at, last_seen_at)
geo_edge(src_type, src_id, dst_type, dst_id, rel,
         attrs JSONB, first_seen_at, last_seen_at,
         PRIMARY KEY (src_type, src_id, dst_type, dst_id, rel))
geo_edge_source(src_type, src_id, dst_type, dst_id, rel, page_url, ordinal,
                PRIMARY KEY (src_type, src_id, dst_type, dst_id, rel,
                             page_url, ordinal))
geo_alias(old_id PK, node_id, reason, seen_at)
listing_item(page_url, section, ordinal, label, href, resolved_node_id,
             raw JSONB, PK(page_url, section, ordinal))
```

- **No `geo_closure` in v1.** The hierarchy has fixed depth (state, district,
  taluk, village) and `geo_node` stores `state_id`, `district_id`, `taluk_id`.
  Index those columns; use simple queries or a recursive CTE for paths and
  descendants. Add a closure table later only if query performance needs it.
- **Edge key** is `(src_type, src_id, dst_type, dst_id, rel)`; attributes update
  in place and sources live in `geo_edge_source` (one row per page/ordinal) so
  the same edge seen on two pages is one edge with two sources.
- **Node ids:** deterministic canonical URL path **after redirects** (for
  example `village:/india/villages/Alappuzha/Chengannur/Cheriyanad`). Do not add
  a separate state-based format and do not depend on crawl order. Old/redirected
  paths are recorded in `geo_alias` pointing at the canonical node. When Tier 2
  village pages provide **LGD codes**, store `lgd_code` and plan a key migration
  to LGD as the stable key (one-time rekey script maps old path ids via
  `geo_alias`). `district_id`/`taluk_id`/`state_id` always come from the fetched
  page's own breadcrumb/content, never parsed out of an id string.
- Node types: state, district, taluk, village, hamlet, locality, city,
  census_district, census_subdistrict, census_village.
- `listing_item` covers **content sections only**, skipping navigation, header,
  footer, ads, sidebars and related-link widgets. Every content anchor/bullet/
  row keeps exact label, href, section and order; unresolved entries have
  `resolved_node_id = NULL` for review.
- Node identity is the canonical URL path, not the name — same-named villages
  in different taluks stay separate. Multiple kinds/pages for one node keep all
  listing rows.
- Census hierarchy is a separate scheme linked by a crosswalk, never merged
  silently.

### Domain tables (loaded later)

- `village` (geo_node extension), `pin_code`, `post_office`, `pin_village`,
  `pin_neighbor`, `pin_company`
- `school`, `college`
- `bus_route`, `bus_stop`
- `bank_branch` (conditional), `rail_station`, `train`, `train_stop`
  (conditional)
- `constituency`, `poi`, `travel_place`, `company` (as available)
- `page` provenance (url, canonical_url, status, fetched_at, sitemap, lastmod,
  content_hash, raw_key), `extraction_run`.

## Parser contract

Each parser is pure:

```python
def parse_mandal(html: str, url: str) -> dict:
    # {"records": [(rid, data), ...], "edges": [...], "counts": {...}, "warnings": [...]}
```

- HTML parsed with `lxml.html`; scripts/styles stripped.
- Shared helpers: text clean, URL normalize/join, section after heading,
  table rows, label:value fields, anchor filters.
- Record ids are deterministic and derived from site ids/URLs:
  - village/locality: canonical path as-is; school `school:<numeric id>`;
    college `college:<numeric id>`; bank `bank:<IFSC>`; pin `pin:<6-digit>`;
    bus route `route:<CityBus>:<id>`, stop `route:<...>:stop:<seq>`; station
    `station:<code>`; train `train:<no>`; train stop `train:<no>:stop:<seq>`;
    edge keys composite.
- Missing fields -> null.
- **Count mismatches:** page-stated counts (for example PIN page "covers 2
  villages and 66 localities", "2 post offices") are compared with parsed rows;
  a mismatch is logged as a warning and flags the page in QA — it does **not**
  fail the parse. Only HTTP failure or a parse producing zero records on a
  page that should have content fails the item.
- Reruns produce the same ids. The loader replaces a page's derived rows
  (`listing_item`, `geo_edge_source`) as a set in one transaction so shortened
  or reordered lists do not leave stale rows; `geo_edge.expired_at` marks edges
  no page asserts any more.

### Tier 1 parser specifics

| Parser | Extraction |
|---|---|
| `parse_mandal` | Breadcrumb/URL -> state/district/taluk nodes. Headings *Official villages*, *Other villages*, *Hamlets*, *Localities and places* -> village nodes with kind + `listing_item`. Pin codes, banks, schools, colleges, hotels, companies -> edges/listing rows. Demographics/languages -> attrs. Nearby taluks/districts/airports/stations -> nearby edges. |
| `parse_pin` | Header sentence -> pin meta (stated counts kept as attrs/flags). Village/locality sections per mandal -> `pin_covers` edges. Post offices table -> `post_office` rows. Neighbouring PINs -> edges. Companies/LLPs -> optional rows. |
| `parse_school_list` | Detect school vs college from URL/heading; each row: id + name anchor, State/District/Taluk chain, address -> `Pin- <6 digits>`, optional `Post - <name>`. |
| `parse_bus_route` | Route header (from/to, route no/name, city/operator), ordered Stops list -> `bus_route` + `bus_stop` seq, other routes. |
| `parse_district` | District totals and taluk list; census district total/rural/urban and subdistrict population/house rows. |
| `parse_bank_list` | (Conditional) Branch cards: bank/branch, IFSC, MICR, address, detail link; validate IFSC regex. |
| `parse_rail` | (Conditional) Station code/name/state/district and trains list; train page schedule stops. Probe first; defer if broken. |
| `seed_sitemaps.py` | Reads sitemap index + files, classifies URLs by regex, gives real per-type page counts, batches into project queues. Built and run in Phase 0. |

## Testing and validation

1. **Phase 0:** run `seed_sitemaps.py` over the 80 sitemap files -> real URL
   counts per type and URL pattern confirmation. Use it to pick a stratified
   sample of fixtures (2-3 real pages per type across states/sizes, plus a
   broken rail page if rail is probed).
2. `tests/test_parsers.py` asserts exact fields and counts on fixtures; check
   stated-count mismatch flags and validators (IFSC, PIN, numeric ids).
3. `python crawl.py --local <url>` prints parsed records without a hub.
4. `scrape-check` on 3 real items per project; rerun to confirm stable ids.
5. Pilot: seed 5-10 items per project, run setup on the hub, watch
   scrape.s1d.me; verify counts and raw uploads; then seed all Tier 1 URLs.
6. Loader (`load.py`, later): read bucket records, merge into relational
   schema, dedupe by canonical key, run QA queries (orphans, null parents,
   duplicate aliases, count-mismatch flags).

## Build order

1. **Phase 0 — repo skeleton** (family-template contract), `fetch.py`, `ids.py`,
   **`seed_sitemaps.py` + sitemap classification**, rail probe, fixture
   collection from classified sample, test harness.
2. **Phase 1** — state/district scaffolding + `parse_mandal` + tests (highest
   yield).
3. **Phase 2** — `parse_pin` + tests (built-in count validation/flags).
4. **Phase 3** — `parse_school_list`, `parse_bus_route`, `parse_district`;
   add `parse_bank_list` / `parse_rail` only if kept after Phase 0/value check.
5. **Phase 4** — scrape-check, hub family setup, pilot, full Tier 1 run.
6. **Phase 5** — loader into relational DB + geography queries + QA;
   distribution layer after.
7. **Later** — Tier 2/3 (village detail + LGD rekey, census mirror, surnames,
   UGC), proxies if needed.

## Decisions needed / defaults if no reply

1. Local path: `/home/asu/Documents/saptang-II/winter_research/onefivenine/`,
   local git only; no push to GitHub without explicit OK. (Default: yes.)
2. First parser: state/district scaffolding + mandal. (Default: yes.)
3. Libraries: `requests`, `lxml`, `pytest`. (Default: yes.)
4. Local mode: raw gz under `data/raw/`, fixtures in `tests/pages/`, records
   printed as JSON; DB loader later. (Default: yes.)
5. Banks/rail: default defer (upstream covers them); revisit after Phase 0.
6. Hub family/account creation done by Ashirvad later, when ready to run on the
   pool. (Default: yes.)

## Risks / notes

- Sitemap URLs can redirect (including district moves); always key and store
  canonical URLs after redirects; old paths become `geo_alias` rows.
- Site pages vary in size; resample stratified pages before final storage
  estimate.
- Some content is broken or has placeholders (`-1.0` census blanks, rail
  error); map to null and flag, never invent.
- Be polite: explicit rate cap (2 req/s target, 4 req/s hard cap), respect hub
  settings/backoff/robots; report all request metrics.
- Nothing public (commit/push/report) until explicitly approved.
