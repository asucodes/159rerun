# onefivenine India village scrape — team brief

**Date:** 2026-12-16
**Owner:** Ashirvad Dwivedi
**Status:** Plan for approval
**Detailed plan:** `FULL_DATA_PLAN.md` · **Runbook:** `RUNBOOK.md` · **Pilot evidence:** `BATCH_RESULTS.md`, `VILLAGE_COMPARE.md`

## What we are scraping

Onefivenine exposes a rich page per Indian village plus per-village AJAX data
and per-town POI listings. This scrapes everything server-rendered and all
linked per-village APIs (weather and place reviews are excluded — see below).

| Source | Count | Notes |
|---|---:|---|
| Village detail pages | 960,851 | `/india/villages/<State>/<District>/<Taluk>/<Village>` from sitemap |
| Per-village APIs | 960,851 × 6 = 5.77 M requests | talk, tourist places, nearby places, how-to-reach, Wikipedia nearby, about-history |
| Town/category listing pages | 95,662 | `/india/Listing/Town/<category>/<district>/<taluk>` |
| Place detail pages | ~1.8 M unique places | `viewGGPlace&placeId=...`; needed for POI lat/lng |
| **Total requests** | **~8.62 M** | listing-pages-only variant without place details: ~6.82 M |

Excluded:
- **Weather** — live snapshot, not historical village data.
- **Place reviews** — sparse onefivenine `GPlace` widget (11 reviews across 122 pilot pages, mostly `guest` with no text).
- Banks/IFSC details, railway details, census-village mirror, surnames — mostly upstream mirrors; can be added later if needed.

## Data points collected

### 1. Village detail page
- Identity: village name, local-script name, numeric `villageId`, LGD code, block/taluk name, district, state, division
- Geography: elevation, STD code, nearby villages + distances, nearby cities, border districts, surrounding blocks + directions
- Administration: revenue block + code, development block + code, revenue village code, Gram Panchayat, local body code, Panchayat Samiti, Zilla Parishad, ward count, panchayat village list
- Politics: assembly constituency + MLA, Lok Sabha constituency + MP, major political parties, sarpanch (when present)
- Postal/services: PIN code, post office name
- Language shares (Census 2011 mother tongues)
- Reach: national highways + distances, rivers + distances, nearby railway stations, road-connectivity towns
- Education/health: nearby colleges (name/address), nearby schools (name/address/PIN/post office), government health centres, polling stations
- Content: about text, overview text, census table/summary, page content links, linked panchayat/sub-village links
- POIs: 16 categories, preview rows (name, address, distance, placeId, detail link) and all 15 “more ..” listing links
- Provenance: canonical URL, redirect alias, fetched time, parsed-content hash, raw gz key, lossless listing rows

### 2. Per-village APIs (6)
- **Talk**: village comments/talk text (often empty)
- **Tourist places**: nearby tourist place names + links
- **Nearby places (full)**: ~70 places per village on average — name, type, address, distance, detail URL
- **How to reach**: airports and railway stations — name, region, distance, station code/link
- **Wikipedia nearby**: article title, Wikipedia URL, snippet
- **About & History**: article text or “no information” flag

### 3. Town/category listing pages
- Up to 20 places per category/town: name, address, phone, distance, category, numeric `placeId`, detail URL
- Categories include bus stops, ATMs, cinemas, temples, mosques, hotels/lodges, restaurants, hospitals, petrol bunks, colleges, schools, electronics, supermarkets, parks, police, government offices
- Site-side ceiling: listing pages expose at most 20 places per category; no pagination exists

### 4. Place detail pages (for coordinates)
- Place name, address, phone, category, breadcrumb/location, **lat/lng** (from static map data), detail URL
- Reviews are skipped

## Storage requested

Measured from the two-village pilot and extrapolated to full scope:

| Dataset | Raw gz archive | Parsed JSONL (intermediate) |
|---|---:|---:|
| Village pages + 6 APIs × 960,851 | 67.5 GB | 221.0 GB |
| 95,662 listing pages | 0.6 GB | 3.1 GB |
| ~1.8 M place detail pages | 15.6 GB | 3.6 GB |
| **Total** | **~84 GB** | **~228 GB** |

**Request: ~150 GB bucket allocation** for the final dataset — raw gz archive (~84 GB) + Parquet tables (~45–55 GB, compressed). JSONL (~228 GB) is temporary and can be dropped after load, or kept if space allows (~380 GB total). A single bucket has 500 GB, so this fits with room for other families.

## Proxies and infrastructure requested

- **8 proxies / IPs** dedicated to this family, one per pool worker.
- **Raise the family’s scrape-hub proxy borrow limit to 8** (default is 4; at 4 proxies time roughly doubles).
- **8 concurrent GitHub Actions workers** from contributor accounts, one per proxy.
- Politeness: start at **~1 req/s per proxy** (8 req/s aggregate), ramp to 1.5–2 req/s only if 429s stay low; exponential backoff/rotation/`Retry-After` handled in `onefivenine/net.py`; hub backoff enabled.
- Raw uploads go through the hub’s signed uploads; work is batched (25–100 URLs/item) and state-partitioned so failures are resumable.

### Expected collection time with 8 proxies

| Per-proxy rate | Aggregate | Full scope (~8.62 M req) | Listing-only (~6.82 M req) |
|---:|---:|---:|---:|
| 1.0 req/s | 8 req/s | ~12.5 days | ~9.9 days |
| 1.5 req/s | 12 req/s | ~8.3 days | ~6.6 days |
| 2.0 req/s | 16 req/s | ~6.2 days | ~4.9 days |

**Expected wall time: ~7–12 days** for the full dataset with 8 proxies (or ~5–10 days for listing-pages-only). GitHub Actions 6-hour job limits are fine (workers run ~5.5 h slices); each worker uploads raw gz as it goes.

## What we can achieve after the scrape

- **Complete India village graph and relational dataset**:
  - 960k villages/localities linked state → district → taluk → village, with LGD/villageIds, admin/political/postal/census info
  - Cross-linked highways, rivers, railways, airports, tourist places, Wikipedia articles, polling booths, health centres, schools, colleges
  - ~1.8 M geolocated POIs (lat/lng) and full town/category listings
  - Lossless source listing rows + provenance/raw archive for auditing; refreshable via parsed-content hashes
- **Explorable zoomable map**: state/district/taluk/village points, ~1.8 M POIs, schools/colleges/health/polling/rail/tourist layers, filters, click-through to every recorded data point and source link; vector tiles (PMTiles) for smooth zoom.
- **Queryable data products**: Parquet exports per state, SQL/DuckDB/Postgres tables, Graph/API endpoints, MCP access for Claude/lab tools.
- **Analyses and briefs for journalists/researchers**:
  - village infrastructure comparisons, school/college/health access, highway/river/rail proximity
  - join village data with ECI voter-roll work via LGD/village codes
  - join with tender/company/MGNREGA/PMAY/road datasets already in the lab
  - polling-booth/constituency mapping, PIN/local-body coverage, data completeness/QA maps
- **Public-facing outputs**: browsable village explorer (we already have a local demo web app for Alalpur/Cheriyanad), downloadable open datasets, method/QA notes.

## Evidence and validation so far
- Core Tier-1 pipeline plus village/API/place parsers built; **77 tests pass**.
- Local two-village pilot (Alalpur + Cheriyanad): 154 pages loaded into SQLite, 2 full village records, 61 geolocated POIs per village, all 15 listing pages each, all data points matched against the live page; soft-404 rejection, redirect aliases, refresh set-replacement, and proxy/rate-limit layer tested.
- Web demo (`webapp.py` + SQLite) shows all collected data points for a searched village, including per-village API data.
