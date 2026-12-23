#!/usr/bin/env python3
"""Load collected onefivenine records (JSONL) into a relational SQLite database.

Usage:
    python load.py --records data/local/records.jsonl --db data/local/onefivenine.sqlite [--qa]

Record stream format: one JSON object per line, either
    {"record_id": "...", "data": {"_table": "...", ...}}
or the raw data object itself (must include "_table" and "id").
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS geo_node (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  name TEXT,
  parent_id TEXT,
  state_id TEXT,
  district_id TEXT,
  taluk_id TEXT,
  kind TEXT,
  canonical_url TEXT,
  lgd_code TEXT,
  census_code TEXT,
  lat REAL,
  lng REAL,
  attrs TEXT,
  first_seen_at TEXT,
  last_seen_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_geo_node_parent ON geo_node(parent_id);
CREATE INDEX IF NOT EXISTS idx_geo_node_state ON geo_node(state_id);
CREATE INDEX IF NOT EXISTS idx_geo_node_district ON geo_node(district_id);
CREATE INDEX IF NOT EXISTS idx_geo_node_taluk ON geo_node(taluk_id);
CREATE INDEX IF NOT EXISTS idx_geo_node_type ON geo_node(type);

CREATE TABLE IF NOT EXISTS geo_edge (
  src_type TEXT NOT NULL,
  src_id TEXT NOT NULL,
  dst_type TEXT NOT NULL,
  dst_id TEXT NOT NULL,
  rel TEXT NOT NULL,
  attrs TEXT,
  first_seen_at TEXT,
  last_seen_at TEXT,
  expired_at TEXT,
  PRIMARY KEY (src_type, src_id, dst_type, dst_id, rel)
);
CREATE INDEX IF NOT EXISTS idx_geo_edge_src ON geo_edge(src_type, src_id);
CREATE INDEX IF NOT EXISTS idx_geo_edge_dst ON geo_edge(dst_type, dst_id);

CREATE TABLE IF NOT EXISTS geo_edge_source (
  src_type TEXT NOT NULL,
  src_id TEXT NOT NULL,
  dst_type TEXT NOT NULL,
  dst_id TEXT NOT NULL,
  rel TEXT NOT NULL,
  page_url TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  PRIMARY KEY (src_type, src_id, dst_type, dst_id, rel, page_url, ordinal)
);

CREATE TABLE IF NOT EXISTS geo_alias (
  old_id TEXT PRIMARY KEY,
  node_id TEXT,
  reason TEXT,
  seen_at TEXT
);

CREATE TABLE IF NOT EXISTS listing_item (
  page_url TEXT NOT NULL,
  section TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  label TEXT,
  href TEXT,
  resolved_node_id TEXT,
  raw TEXT,
  PRIMARY KEY (page_url, section, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_listing_resolved ON listing_item(resolved_node_id);

CREATE TABLE IF NOT EXISTS page (
  url TEXT PRIMARY KEY,
  requested_url TEXT,
  canonical_url TEXT,
  entity_type TEXT,
  fetched_at TEXT,
  status INTEGER,
  content_hash TEXT,
  raw_key TEXT
);

-- typed domain tables (columns filled by the loader)
CREATE TABLE IF NOT EXISTS school (
  id TEXT PRIMARY KEY, name TEXT, state TEXT, district TEXT, taluk TEXT,
  village TEXT, pin TEXT, post_office TEXT, address TEXT, url TEXT,
  page_url TEXT, extra TEXT
);
CREATE INDEX IF NOT EXISTS idx_school_taluk ON school(taluk);
CREATE INDEX IF NOT EXISTS idx_school_pin ON school(pin);

CREATE TABLE IF NOT EXISTS college (
  id TEXT PRIMARY KEY, name TEXT, state TEXT, district TEXT, taluk TEXT,
  village TEXT, pin TEXT, post_office TEXT, address TEXT, url TEXT,
  page_url TEXT, extra TEXT
);
CREATE INDEX IF NOT EXISTS idx_college_taluk ON college(taluk);
CREATE INDEX IF NOT EXISTS idx_college_pin ON college(pin);

CREATE TABLE IF NOT EXISTS post_office (
  id TEXT PRIMARY KEY, pin TEXT, name TEXT, type TEXT, state TEXT, district TEXT
);

CREATE TABLE IF NOT EXISTS pin_company (
  id TEXT PRIMARY KEY, pin TEXT, name TEXT, kind TEXT, address TEXT,
  category TEXT, section TEXT
);
CREATE INDEX IF NOT EXISTS idx_pin_company_pin ON pin_company(pin);

CREATE TABLE IF NOT EXISTS bus_route (
  id TEXT PRIMARY KEY, route_no TEXT, route_name TEXT, from_stage TEXT,
  to_stage TEXT, city TEXT, operator TEXT, distance_km REAL,
  stated_stops INTEGER, source_url TEXT
);

CREATE TABLE IF NOT EXISTS bus_stop (
  id TEXT PRIMARY KEY, route_id TEXT, seq INTEGER, name TEXT, stage_id TEXT,
  stage_url TEXT, role TEXT
);
CREATE INDEX IF NOT EXISTS idx_bus_stop_route ON bus_stop(route_id, seq);

CREATE TABLE IF NOT EXISTS district_totals (
  id TEXT PRIMARY KEY, census_district_id TEXT, node_id TEXT, district_name TEXT,
  state_name TEXT, total_population INTEGER, total_male INTEGER,
  total_female INTEGER, rural_population INTEGER, rural_male INTEGER,
  rural_female INTEGER, urban_population INTEGER, urban_male INTEGER,
  urban_female INTEGER, source_url TEXT
);

CREATE TABLE IF NOT EXISTS subdistrict_population (
  id TEXT PRIMARY KEY, census_district_id TEXT, node_id TEXT, name TEXT,
  district_name TEXT, state_name TEXT, total_population INTEGER,
  houses INTEGER, source_url TEXT
);
CREATE INDEX IF NOT EXISTS idx_subdistrict_cd ON subdistrict_population(census_district_id);

-- shapes drawn on a mandal page's SVG map, in that map's own coordinates (viewbox);
-- not lat/lng: they have to be fitted to real boundaries before they are geographic
CREATE TABLE IF NOT EXISTS map_shape (
  id TEXT PRIMARY KEY, page_url TEXT, kind TEXT, target_url TEXT, name TEXT,
  path TEXT, label_x REAL, label_y REAL, viewbox TEXT
);
CREATE INDEX IF NOT EXISTS idx_map_shape_target ON map_shape(target_url);

CREATE TABLE IF NOT EXISTS village_detail (
  id TEXT PRIMARY KEY,
  village_id TEXT, site_village_id TEXT, name TEXT, local_name TEXT,
  lgd_code TEXT, block_name TEXT, taluk_name TEXT, district TEXT, state TEXT,
  division TEXT, elevation_m REAL, std_code TEXT,
  assembly_constituency TEXT, mla TEXT, parliament_constituency TEXT, mp TEXT,
  sarpanch TEXT, pin_code TEXT, post_office TEXT, gram_panchayat TEXT,
  extra TEXT, source_url TEXT
);
CREATE INDEX IF NOT EXISTS idx_village_detail_site ON village_detail(site_village_id);
CREATE INDEX IF NOT EXISTS idx_village_detail_lgd ON village_detail(lgd_code);
CREATE INDEX IF NOT EXISTS idx_village_detail_pin ON village_detail(pin_code);

CREATE TABLE IF NOT EXISTS place (
  id TEXT PRIMARY KEY,
  place_id TEXT UNIQUE,
  name TEXT, phone TEXT, address TEXT, category TEXT,
  town TEXT, district TEXT, state TEXT, detail_url TEXT,
  lat REAL, lng REAL, attrs TEXT, source_url TEXT,
  first_seen_at TEXT, last_seen_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_place_category ON place(category);
CREATE INDEX IF NOT EXISTS idx_place_pin_town ON place(district, town);

CREATE TABLE IF NOT EXISTS place_listing (
  page_url TEXT NOT NULL,
  category TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  place_id TEXT,
  name TEXT, address TEXT, phone TEXT, distance_km REAL, raw TEXT,
  PRIMARY KEY (page_url, category, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_place_listing_place ON place_listing(place_id);

CREATE TABLE IF NOT EXISTS polling_station (
  id TEXT PRIMARY KEY, village_id TEXT, ordinal INTEGER, name TEXT,
  raw TEXT, source_url TEXT
);

CREATE TABLE IF NOT EXISTS health_centre (
  id TEXT PRIMARY KEY, village_id TEXT, ordinal INTEGER, name TEXT,
  raw TEXT, source_url TEXT
);

CREATE TABLE IF NOT EXISTS nearby_institution (
  id TEXT PRIMARY KEY, village_id TEXT, kind TEXT, ordinal INTEGER,
  name TEXT, address TEXT, pin TEXT, post_office TEXT, source_url TEXT
);

CREATE TABLE IF NOT EXISTS review (
  id TEXT PRIMARY KEY, entity_type TEXT, entity_id TEXT, rating REAL,
  rating_text TEXT, text TEXT, author TEXT, created_at TEXT,
  source_url TEXT, raw TEXT
);

CREATE TABLE IF NOT EXISTS village_weather (
  id TEXT PRIMARY KEY, village_id TEXT, name TEXT, temp_c REAL, temp_text TEXT,
  description TEXT, humidity_pct INTEGER, wind TEXT, updated_text TEXT,
  nearest_station TEXT, forecast TEXT, source_url TEXT, fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS village_talk (
  id TEXT PRIMARY KEY, village_id TEXT, ordinal INTEGER, text TEXT, source_url TEXT
);
CREATE TABLE IF NOT EXISTS village_tourist_place (
  id TEXT PRIMARY KEY, village_id TEXT, ordinal INTEGER, name TEXT,
  path TEXT, url TEXT, source_url TEXT
);
CREATE TABLE IF NOT EXISTS village_nearby_place (
  id TEXT PRIMARY KEY, village_id TEXT, ordinal INTEGER, name TEXT, type TEXT,
  address TEXT, distance_km REAL, detail_url TEXT, source_url TEXT
);
CREATE TABLE IF NOT EXISTS village_reach (
  id TEXT PRIMARY KEY, village_id TEXT, kind TEXT, ordinal INTEGER, name TEXT,
  region TEXT, distance_km REAL, station_code TEXT, url TEXT, source_url TEXT
);
CREATE TABLE IF NOT EXISTS village_wiki (
  id TEXT PRIMARY KEY, village_id TEXT, ordinal INTEGER, title TEXT,
  url TEXT, snippet TEXT, source_url TEXT
);
CREATE TABLE IF NOT EXISTS village_article (
  id TEXT PRIMARY KEY, village_id TEXT, section TEXT, text TEXT,
  has_content INTEGER, source_url TEXT
);
"""

DOMAIN_COLUMNS = {
    "school": ["id", "name", "state", "district", "taluk", "village", "pin", "post_office", "address", "url", "page_url"],
    "college": ["id", "name", "state", "district", "taluk", "village", "pin", "post_office", "address", "url", "page_url"],
    "post_office": ["id", "pin", "name", "type", "state", "district"],
    "pin_company": ["id", "pin", "name", "kind", "address", "category", "section"],
    "bus_route": ["id", "route_no", "route_name", "from_stage", "to_stage", "city", "operator", "distance_km", "stated_stops", "source_url"],
    "bus_stop": ["id", "route_id", "seq", "name", "stage_id", "stage_url", "role"],
    "district_totals": ["id", "census_district_id", "node_id", "district_name", "state_name", "total_population", "total_male", "total_female", "rural_population", "rural_male", "rural_female", "urban_population", "urban_male", "urban_female", "source_url"],
    "subdistrict_population": ["id", "census_district_id", "node_id", "name", "district_name", "state_name", "total_population", "houses", "source_url"],
    "map_shape": ["id", "page_url", "kind", "target_url", "name", "path", "label_x", "label_y", "viewbox"],
}

JSON_FIELDS = {"attrs", "raw", "extra"}


class Loader:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.seen = Counter()
        self.loaded = Counter()
        self.warnings = Counter()
        self._extra_tables = set()

    def _migrate(self):
        def add_col(table, col, decl):
            cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")]
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        add_col("geo_edge", "expired_at", "TEXT")
        add_col("page", "requested_url", "TEXT")
        add_col("review", "rating_text", "TEXT")
        add_col("review", "source_url", "TEXT")

    def close(self):
        self.conn.commit()
        self.conn.close()

    def _dispatch(self, data):
        table = data["_table"]
        self.seen[table] += 1
        fn = getattr(self, f"_load_{table}", None)
        if fn is None:
            self._load_generic(table, data)
        else:
            fn(data)
        self.loaded[table] += 1

    def load_page(self, page_url: str, records: list):
        """Replace one page's derived rows as a set in one transaction.

        Deletes old listing_item and geo_edge_source rows for this page, inserts the
        new set, and expires edges that no page asserts any more.
        """
        with self.conn:
            old_edges = [tuple(r) for r in self.conn.execute(
                "SELECT src_type,src_id,dst_type,dst_id,rel FROM geo_edge_source WHERE page_url=?",
                (page_url,),
            )]
            self.conn.execute("DELETE FROM listing_item WHERE page_url=?", (page_url,))
            self.conn.execute("DELETE FROM geo_edge_source WHERE page_url=?", (page_url,))
            self.conn.execute("DELETE FROM place_listing WHERE page_url=?", (page_url,))
            for tbl in ("polling_station", "health_centre", "nearby_institution",
                        "village_weather", "village_talk", "village_tourist_place",
                        "village_nearby_place", "village_reach", "village_wiki",
                        "village_article", "review"):
                self.conn.execute(f"DELETE FROM {tbl} WHERE source_url=?", (page_url,))
            new_edges = set()
            for data in records:
                if data.get("_table") == "geo_edge":
                    key = (data.get("src_type"), data.get("src_id"), data.get("dst_type"),
                           data.get("dst_id"), data.get("rel"))
                    if all(key):
                        new_edges.add(key)
                self._dispatch(data)
            for key in set(old_edges):
                if key in new_edges:
                    continue
                left = self.conn.execute(
                    """SELECT COUNT(*) FROM geo_edge_source
                       WHERE src_type=? AND src_id=? AND dst_type=? AND dst_id=? AND rel=?""",
                    key,
                ).fetchone()[0]
                if left == 0:
                    self.conn.execute(
                        """UPDATE geo_edge SET expired_at=?
                           WHERE src_type=? AND src_id=? AND dst_type=? AND dst_id=? AND rel=?""",
                        (self.now, *key),
                    )

    @staticmethod
    def _json(v):
        if v is None or isinstance(v, str):
            return v
        return json.dumps(v, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def _merge_json(old, new):
        a = json.loads(old) if old else {}
        b = json.loads(new) if isinstance(new, str) else (new or {})
        if isinstance(a, dict) and isinstance(b, dict):
            a.update(b)
            return json.dumps(a, ensure_ascii=False, sort_keys=True)
        return json.dumps(b, ensure_ascii=False)

    def load_line(self, line: str):
        line = line.strip()
        if not line:
            return
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            self.warnings["bad_json"] += 1
            return
        if isinstance(obj, dict) and "data" in obj and "record_id" in obj:
            data = obj["data"]
        else:
            data = obj
        if not isinstance(data, dict) or "_table" not in data:
            self.warnings["missing_table"] += 1
            return
        self._dispatch(data)

    def _load_generic(self, table, data):
        # fallback for tables without explicit schema: store as JSON in a kv table
        if "generic_record" not in self._extra_tables:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS generic_record (tbl TEXT, id TEXT, data TEXT, PRIMARY KEY (tbl, id))"
            )
            self._extra_tables.add("generic_record")
        rid = data.get("id") or data.get("record_id") or ""
        self.conn.execute(
            "INSERT OR REPLACE INTO generic_record (tbl, id, data) VALUES (?,?,?)",
            (table, str(rid), json.dumps(data, ensure_ascii=False)),
        )
        self.warnings[f"generic:{table}"] += 1

    def _load_geo_node(self, d):
        rid = d.get("id")
        if not rid:
            self.warnings["geo_node_no_id"] += 1
            return
        attrs = self._json(d.get("attrs") or {})
        row = self.conn.execute(
            "SELECT kind, attrs, first_seen_at FROM geo_node WHERE id=?", (rid,)
        ).fetchone()
        if row is None:
            self.conn.execute(
                """INSERT INTO geo_node
                (id,type,name,parent_id,state_id,district_id,taluk_id,kind,canonical_url,
                 lgd_code,census_code,lat,lng,attrs,first_seen_at,last_seen_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid, d.get("type"), d.get("name"), d.get("parent_id"),
                    d.get("state_id"), d.get("district_id"), d.get("taluk_id"),
                    d.get("kind"), d.get("canonical_url"), d.get("lgd_code"),
                    d.get("census_code"), d.get("lat"), d.get("lng"), attrs,
                    self.now, self.now,
                ),
            )
        else:
            old_kind, old_attrs, first_seen = row
            # merge attrs, preserve both kinds if a node is classified differently
            merged = self._merge_json(old_attrs, attrs)
            kind = old_kind or d.get("kind")
            if d.get("kind") and old_kind and d.get("kind") != old_kind:
                a = json.loads(merged or "{}")
                kinds = a.setdefault("kinds", [])
                for k in (old_kind, d.get("kind")):
                    if k and k not in kinds:
                        kinds.append(k)
                merged = json.dumps(a, ensure_ascii=False, sort_keys=True)
            self.conn.execute(
                """UPDATE geo_node SET
                   type=COALESCE(type,?), name=COALESCE(name,?), parent_id=COALESCE(parent_id,?),
                   state_id=COALESCE(state_id,?), district_id=COALESCE(district_id,?),
                   taluk_id=COALESCE(taluk_id,?), kind=?, canonical_url=COALESCE(canonical_url,?),
                   attrs=?, last_seen_at=? WHERE id=?""",
                (
                    d.get("type"), d.get("name"), d.get("parent_id"), d.get("state_id"),
                    d.get("district_id"), d.get("taluk_id"), kind,
                    d.get("canonical_url"), merged, self.now, rid,
                ),
            )

    def _load_geo_edge(self, d):
        key = (d.get("src_type"), d.get("src_id"), d.get("dst_type"), d.get("dst_id"), d.get("rel"))
        if not all(key):
            self.warnings["geo_edge_bad_key"] += 1
            return
        attrs = self._json(d.get("attrs") or {})
        row = self.conn.execute(
            "SELECT attrs FROM geo_edge WHERE src_type=? AND src_id=? AND dst_type=? AND dst_id=? AND rel=?",
            key,
        ).fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO geo_edge (src_type,src_id,dst_type,dst_id,rel,attrs,first_seen_at,last_seen_at,expired_at) VALUES (?,?,?,?,?,?,?,?,NULL)",
                (*key, attrs, self.now, self.now),
            )
        else:
            self.conn.execute(
                "UPDATE geo_edge SET attrs=?, last_seen_at=?, expired_at=NULL WHERE src_type=? AND src_id=? AND dst_type=? AND dst_id=? AND rel=?",
                (self._merge_json(row[0], attrs), self.now, *key),
            )
        page_url = d.get("page_url")
        if page_url:
            ordinal = d.get("ordinal")
            ordinal = -1 if ordinal is None else int(ordinal)
            self.conn.execute(
                "INSERT OR IGNORE INTO geo_edge_source (src_type,src_id,dst_type,dst_id,rel,page_url,ordinal) VALUES (?,?,?,?,?,?,?)",
                (*key, page_url, ordinal),
            )

    def _load_geo_alias(self, d):
        old_id = d.get("old_id")
        if old_id:
            self.conn.execute(
                "INSERT OR REPLACE INTO geo_alias (old_id,node_id,reason,seen_at) VALUES (?,?,?,?)",
                (old_id, d.get("node_id"), d.get("reason"), d.get("seen_at") or self.now),
            )

    def _load_listing_item(self, d):
        page_url = d.get("page_url") or ""
        section = d.get("section") or ""
        ordinal = d.get("ordinal")
        if ordinal is None:
            self.warnings["listing_no_ordinal"] += 1
            ordinal = 0
        self.conn.execute(
            """INSERT OR REPLACE INTO listing_item
               (page_url, section, ordinal, label, href, resolved_node_id, raw)
               VALUES (?,?,?,?,?,?,?)""",
            (
                page_url, section, int(ordinal), d.get("label"), d.get("href"),
                d.get("resolved_node_id"), self._json(d.get("raw") or {}),
            ),
        )

    def _load_page(self, d):
        url = d.get("url") or d.get("canonical_url")
        if not url:
            self.warnings["page_no_url"] += 1
            return
        self.conn.execute(
            """INSERT OR REPLACE INTO page
               (url, requested_url, canonical_url, entity_type, fetched_at, status, content_hash, raw_key)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                url, d.get("requested_url"), d.get("canonical_url"), d.get("entity_type"),
                d.get("fetched_at") or self.now, d.get("status"), d.get("content_hash"), d.get("raw_key"),
            ),
        )

    def _load_domain(self, table, d):
        cols = DOMAIN_COLUMNS[table]
        extra_keys = set(d.keys()) - set(cols) - {"_table"}
        extra = {k: d[k] for k in extra_keys} if extra_keys else None
        vals = []
        for c in cols:
            v = d.get(c)
            if c == "extra":
                v = self._json(extra or {})
            elif isinstance(v, (dict, list)):
                v = self._json(v)
            vals.append(v)
        placeholders = ",".join("?" for _ in cols)
        self.conn.execute(
            f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) VALUES ({placeholders})",
            vals,
        )

    def _load_village_detail(self, d):
        vd_id = d.get("id")
        if not vd_id:
            self.warnings["village_detail_no_id"] += 1
            return
        core = ["admin", "about", "overview", "census_summary", "census", "languages",
                "politics_parties", "highways", "rivers", "nearby_villages", "nearby_cities",
                "borders", "surrounded_by", "rail_stations", "road_towns", "polling_stations",
                "health_centres", "content_links", "page_label", "identity"]
        extra = {k: d[k] for k in core if k in d}
        self.conn.execute(
            """INSERT OR REPLACE INTO village_detail
            (id,village_id,site_village_id,name,local_name,lgd_code,block_name,taluk_name,
             district,state,division,elevation_m,std_code,assembly_constituency,mla,
             parliament_constituency,mp,sarpanch,pin_code,post_office,gram_panchayat,
             extra,source_url)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                vd_id, d.get("village_id"), d.get("site_village_id"), d.get("name"),
                d.get("local_name"), d.get("lgd_code"), d.get("block_name"),
                d.get("taluk_name"), d.get("district"), d.get("state"), d.get("division"),
                d.get("elevation_m"), d.get("std_code"), d.get("assembly_constituency"),
                d.get("mla"), d.get("parliament_constituency"), d.get("mp"), d.get("sarpanch"),
                d.get("pin_code"), d.get("post_office"), d.get("gram_panchayat"),
                self._json(extra), d.get("source_url"),
            ),
        )

    def _load_place(self, d):
        rid = d.get("id") or (f"place:{d.get('place_id')}" if d.get("place_id") else None)
        if not rid:
            self.warnings["place_no_id"] += 1
            return
        place_id = d.get("place_id") or rid.split(":", 1)[-1]
        attrs = self._json(d.get("attrs") or {})
        lat = d.get("lat")
        lng = d.get("lng")
        try:
            a = json.loads(attrs) if attrs else {}
            if lat is None and isinstance(a, dict):
                lat = a.get("lat")
                lng = a.get("lng")
        except Exception:
            pass
        row = self.conn.execute(
            "SELECT name,phone,address,category,town,district,state,detail_url,lat,lng,attrs,source_url,first_seen_at FROM place WHERE id=?",
            (rid,),
        ).fetchone()
        if row is None:
            self.conn.execute(
                """INSERT INTO place
                (id,place_id,name,phone,address,category,town,district,state,detail_url,
                 lat,lng,attrs,source_url,first_seen_at,last_seen_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid, place_id, d.get("name"), d.get("phone"), d.get("address"),
                    d.get("category"), d.get("town"), d.get("district"), d.get("state"),
                    d.get("detail_url"), lat, lng, attrs,
                    d.get("source_url"), self.now, self.now,
                ),
            )
        else:
            old = list(row)
            merged_attrs = self._merge_json(old[10], attrs)
            self.conn.execute(
                """UPDATE place SET name=COALESCE(?,name), phone=COALESCE(?,phone),
                   address=COALESCE(?,address), category=COALESCE(?,category),
                   town=COALESCE(?,town), district=COALESCE(?,district), state=COALESCE(?,state),
                   detail_url=COALESCE(?,detail_url), lat=COALESCE(?,lat), lng=COALESCE(?,lng),
                   attrs=?, source_url=COALESCE(?,source_url), last_seen_at=? WHERE id=?""",
                (
                    d.get("name"), d.get("phone"), d.get("address"), d.get("category"),
                    d.get("town"), d.get("district"), d.get("state"),
                    d.get("detail_url"), lat, lng, merged_attrs, d.get("source_url"),
                    self.now, rid,
                ),
            )

    def _load_place_listing(self, d):
        self.conn.execute(
            """INSERT OR REPLACE INTO place_listing
            (page_url,category,ordinal,place_id,name,address,phone,distance_km,raw)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                d.get("page_url") or "", d.get("category") or "",
                int(d.get("ordinal") or 0), d.get("place_id"), d.get("name"),
                d.get("address"), d.get("phone"), d.get("distance_km"),
                self._json(d.get("raw") or {}),
            ),
        )

    def _load_polling_station(self, d):
        self.conn.execute(
            "INSERT OR REPLACE INTO polling_station (id,village_id,ordinal,name,raw,source_url) VALUES (?,?,?,?,?,?)",
            (d.get("id"), d.get("village_id"), d.get("ordinal"), d.get("name"),
             self._json(d.get("raw") or d.get("name")), d.get("source_url")),
        )

    def _load_health_centre(self, d):
        self.conn.execute(
            "INSERT OR REPLACE INTO health_centre (id,village_id,ordinal,name,raw,source_url) VALUES (?,?,?,?,?,?)",
            (d.get("id"), d.get("village_id"), d.get("ordinal"), d.get("name"),
             self._json(d.get("raw") or d.get("name")), d.get("source_url")),
        )

    def _load_nearby_institution(self, d):
        self.conn.execute(
            """INSERT OR REPLACE INTO nearby_institution
            (id,village_id,kind,ordinal,name,address,pin,post_office,source_url)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (d.get("id"), d.get("village_id"), d.get("kind"), d.get("ordinal"),
             d.get("name"), d.get("address"), d.get("pin"), d.get("post_office"),
             d.get("source_url")),
        )

    def _load_review(self, d):
        self.conn.execute(
            """INSERT OR REPLACE INTO review
            (id,entity_type,entity_id,rating,rating_text,text,author,created_at,source_url,raw)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (d.get("id"), d.get("entity_type"), d.get("entity_id"), d.get("rating"),
             d.get("rating_text"), d.get("text"), d.get("author"), d.get("created_at"),
             d.get("source_url"), self._json(d)),
        )

    def _load_village_weather(self, d):
        self.conn.execute(
            """INSERT OR REPLACE INTO village_weather
            (id,village_id,name,temp_c,temp_text,description,humidity_pct,wind,
             updated_text,nearest_station,forecast,source_url,fetched_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (d.get("id"), d.get("village_id"), d.get("name"), d.get("temp_c"),
             d.get("temp_text"), d.get("description"), d.get("humidity_pct"),
             d.get("wind"), d.get("updated_text"), d.get("nearest_station"),
             self._json(d.get("forecast") or []), d.get("source_url"), self.now),
        )

    def _load_village_talk(self, d):
        self.conn.execute(
            "INSERT OR REPLACE INTO village_talk (id,village_id,ordinal,text,source_url) VALUES (?,?,?,?,?)",
            (d.get("id"), d.get("village_id"), d.get("ordinal"), d.get("text"), d.get("source_url")),
        )

    def _load_village_tourist_place(self, d):
        self.conn.execute(
            "INSERT OR REPLACE INTO village_tourist_place (id,village_id,ordinal,name,path,url,source_url) VALUES (?,?,?,?,?,?,?)",
            (d.get("id"), d.get("village_id"), d.get("ordinal"), d.get("name"),
             d.get("path"), d.get("url"), d.get("source_url")),
        )

    def _load_village_nearby_place(self, d):
        self.conn.execute(
            """INSERT OR REPLACE INTO village_nearby_place
            (id,village_id,ordinal,name,type,address,distance_km,detail_url,source_url)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (d.get("id"), d.get("village_id"), d.get("ordinal"), d.get("name"),
             d.get("type"), d.get("address"), d.get("distance_km"),
             d.get("detail_url"), d.get("source_url")),
        )

    def _load_village_reach(self, d):
        self.conn.execute(
            """INSERT OR REPLACE INTO village_reach
            (id,village_id,kind,ordinal,name,region,distance_km,station_code,url,source_url)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (d.get("id"), d.get("village_id"), d.get("kind"), d.get("ordinal"),
             d.get("name"), d.get("region"), d.get("distance_km"),
             d.get("station_code"), d.get("url"), d.get("source_url")),
        )

    def _load_village_wiki(self, d):
        self.conn.execute(
            "INSERT OR REPLACE INTO village_wiki (id,village_id,ordinal,title,url,snippet,source_url) VALUES (?,?,?,?,?,?,?)",
            (d.get("id"), d.get("village_id"), d.get("ordinal"), d.get("title"),
             d.get("url"), d.get("snippet"), d.get("source_url")),
        )

    def _load_village_article(self, d):
        self.conn.execute(
            "INSERT OR REPLACE INTO village_article (id,village_id,section,text,has_content,source_url) VALUES (?,?,?,?,?,?)",
            (d.get("id"), d.get("village_id"), d.get("section"), d.get("text"),
             d.get("has_content"), d.get("source_url")),
        )

    def _load_school(self, d): self._load_domain("school", d)
    def _load_college(self, d): self._load_domain("college", d)
    def _load_post_office(self, d): self._load_domain("post_office", d)
    def _load_pin_company(self, d): self._load_domain("pin_company", d)
    def _load_bus_route(self, d): self._load_domain("bus_route", d)
    def _load_bus_stop(self, d): self._load_domain("bus_stop", d)
    def _load_district_totals(self, d): self._load_domain("district_totals", d)
    def _load_subdistrict_population(self, d): self._load_domain("subdistrict_population", d)
    def _load_map_shape(self, d): self._load_domain("map_shape", d)


def qa(conn: sqlite3.Connection):
    print("\n== table counts ==")
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )]
    for t in tables:
        n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"  {t:24} {n:6d}")

    print("\n== geography checks ==")
    missing_join = """
      FROM listing_item l
      LEFT JOIN geo_node n ON n.id=l.resolved_node_id
      LEFT JOIN post_office po ON po.id=l.resolved_node_id
      LEFT JOIN school sc ON sc.id=l.resolved_node_id
      LEFT JOIN college co ON co.id=l.resolved_node_id
      LEFT JOIN bus_route br ON br.id=l.resolved_node_id
      LEFT JOIN place pl ON pl.id=l.resolved_node_id
      WHERE l.resolved_node_id IS NOT NULL
        AND n.id IS NULL AND po.id IS NULL AND sc.id IS NULL AND co.id IS NULL AND br.id IS NULL
        AND pl.id IS NULL
    """
    for label, sql in [
        ("nodes by type", "SELECT type, COUNT(*) FROM geo_node GROUP BY type ORDER BY 2 DESC"),
        ("orphan parents", "SELECT COUNT(*) FROM geo_node n LEFT JOIN geo_node p ON p.id=n.parent_id WHERE n.parent_id IS NOT NULL AND p.id IS NULL"),
        ("listing resolved missing (all entity tables)", "SELECT COUNT(*) " + missing_join),
        ("listing resolved missing by section", "SELECT l.section, COUNT(*) " + missing_join + " GROUP BY l.section ORDER BY 2 DESC"),
        ("edges without sources", "SELECT COUNT(*) FROM geo_edge e LEFT JOIN geo_edge_source s ON s.src_type=e.src_type AND s.src_id=e.src_id AND s.dst_type=e.dst_type AND s.dst_id=e.dst_id AND s.rel=e.rel WHERE s.src_type IS NULL"),
    ]:
        try:
            rows = conn.execute(sql).fetchall()
            print(f"  {label}: {rows[:12]}")
        except Exception as e:  # noqa: BLE001
            print(f"  {label}: ERROR {e}")

    print("\n== sample graph navigation ==")
    # path from the Chengannur village up to state via parent_id (recursive CTE)
    vid = "village:/india/villages/Alappuzha/Chengannur/Cheriyanad"
    rows = conn.execute(
        """WITH RECURSIVE up(id,name,type,parent_id,d) AS (
             SELECT id,name,type,parent_id,0 FROM geo_node WHERE id=?
             UNION ALL
             SELECT p.id,p.name,p.type,p.parent_id,up.d+1 FROM geo_node p JOIN up ON up.parent_id=p.id
           ) SELECT id,name,type,d FROM up ORDER BY d""",
        (vid,),
    ).fetchall()
    print("  path village->state:", rows)

    rows = conn.execute(
        "SELECT type, kind, COUNT(*) FROM geo_node WHERE parent_id=? GROUP BY type,kind ORDER BY 3 DESC",
        ("taluk:/india/villag/Alappuzha/Chengannur",),
    ).fetchall()
    print("  children of Chengannur taluk:", rows)

    rows = conn.execute(
        """SELECT rel, dst_type, dst_id, attrs FROM geo_edge
           WHERE src_id='taluk:/india/villag/Alappuzha/Chengannur' AND rel IN ('has_pin','has_bank')
           ORDER BY rel, dst_id LIMIT 5"""
    ).fetchall()
    print("  Chengannur cross-edges:", rows)

    print("  orphan examples:", conn.execute(
        """SELECT n.id,n.type,n.parent_id FROM geo_node n
           LEFT JOIN geo_node p ON p.id=n.parent_id
           WHERE n.parent_id IS NOT NULL AND p.id IS NULL LIMIT 4"""
    ).fetchall())
    print("  listing-missing examples:", conn.execute(
        """SELECT l.page_url,l.section,l.resolved_node_id FROM listing_item l
           LEFT JOIN geo_node n ON n.id=l.resolved_node_id
           LEFT JOIN post_office po ON po.id=l.resolved_node_id
           LEFT JOIN school sc ON sc.id=l.resolved_node_id
           LEFT JOIN college co ON co.id=l.resolved_node_id
           LEFT JOIN bus_route br ON br.id=l.resolved_node_id
           LEFT JOIN place pl ON pl.id=l.resolved_node_id
           WHERE l.resolved_node_id IS NOT NULL
             AND n.id IS NULL AND po.id IS NULL AND sc.id IS NULL AND co.id IS NULL AND br.id IS NULL
             AND pl.id IS NULL
           LIMIT 4"""
    ).fetchall())

    rows = conn.execute(
        "SELECT pin, name, type FROM post_office WHERE pin='110013' ORDER BY name"
    ).fetchall()
    print("  post offices 110013:", rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Load onefivenine JSONL records into SQLite")
    ap.add_argument("--records", action="append", default=[], help="JSONL record file (repeatable)")
    ap.add_argument("--db", default="data/local/onefivenine.sqlite")
    ap.add_argument("--qa", action="store_true")
    args = ap.parse_args(argv)
    if not args.records:
        print("no --records files given", file=sys.stderr)
        return 2
    loader = Loader(args.db)
    pending_url = None
    pending = []

    def flush():
        nonlocal pending_url, pending
        if pending_url is not None and pending:
            loader.load_page(pending_url, pending)
        elif pending:
            for rec in pending:
                loader._dispatch(rec)
        pending_url = None
        pending = []

    for path in args.records:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    loader.warnings["bad_json"] += 1
                    continue
                data = obj.get("data") if isinstance(obj, dict) and "data" in obj else obj
                if not isinstance(data, dict) or "_table" not in data:
                    loader.warnings["missing_table"] += 1
                    continue
                if data["_table"] == "page":
                    flush()
                    pending_url = data.get("canonical_url") or data.get("url")
                    pending = [data]
                elif pending_url is not None:
                    # a non-page record with its own page_url that differs starts a new group
                    purl = data.get("page_url")
                    if purl and purl != pending_url:
                        flush()
                        pending_url = purl
                    pending.append(data)
                else:
                    loader._dispatch(data)
    flush()
    loader.conn.commit()
    print("seen:", dict(loader.seen))
    print("loaded:", dict(loader.loaded))
    print("warnings:", dict(loader.warnings))
    if args.qa:
        qa(loader.conn)
    loader.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
