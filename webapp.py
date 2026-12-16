#!/usr/bin/env python3
"""Local onefivenine village explorer (API + UI).

    python webapp.py --db data/villages_test/onefivenine_villages.sqlite --port 8765

Routes:
    GET /                         -> UI
    GET /api/villages?q=...       -> matching villages
    GET /api/village?id=<id>      -> all collected data points for one village
    GET /api/village?name=<name>  -> exact name lookup (case-insensitive)
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "data" / "villages_test" / "onefivenine_villages.sqlite"
UI_FILE = HERE / "webapp_ui.html"


def connect(db_path: str):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    return con


def _decode(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return v
    return v


def _row_dict(row):
    if row is None:
        return None
    d = dict(row)
    for k in ("attrs", "raw", "extra"):
        if k in d and isinstance(d[k], str):
            parsed = _decode(d[k])
            if isinstance(parsed, (dict, list)):
                d[k] = parsed
    return d


def count_villages(db_path: str) -> int:
    con = connect(db_path)
    try:
        has = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='village_detail'"
        ).fetchone()
        if not has:
            return 0
        return con.execute("SELECT COUNT(*) FROM village_detail").fetchone()[0]
    finally:
        con.close()


def search_villages(db_path: str, q: str = "", limit: int = 1000):
    con = connect(db_path)
    try:
        has = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='village_detail'"
        ).fetchone()
        if not has:
            return []
        q = (q or "").strip()
        if q:
            rows = con.execute(
                """SELECT id, village_id, name, state, district, taluk_name, block_name,
                          site_village_id, lgd_code, pin_code
                   FROM village_detail
                   WHERE lower(name) LIKE ? OR lower(district) LIKE ? OR lower(state) LIKE ?
                   ORDER BY name LIMIT ?""",
                (f"%{q.lower()}%", f"%{q.lower()}%", f"%{q.lower()}%", limit),
            ).fetchall()
        else:
            rows = con.execute(
                """SELECT id, village_id, name, state, district, taluk_name, block_name,
                          site_village_id, lgd_code, pin_code
                   FROM village_detail ORDER BY name LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def get_village(db_path: str, vd_id: str | None = None, name: str | None = None):
    con = connect(db_path)
    try:
        row = None
        if vd_id:
            row = con.execute("SELECT * FROM village_detail WHERE id=?", (vd_id,)).fetchone()
        if row is None and name:
            row = con.execute(
                "SELECT * FROM village_detail WHERE lower(name)=lower(?) ORDER BY name LIMIT 1",
                (name.strip(),),
            ).fetchone()
        if row is None and name:
            rows = search_villages(db_path, name, limit=2)
            return {"error": "not found", "matches": rows}
        if row is None:
            return {"error": "not found"}

        vd = dict(row)
        extra = _decode(vd.pop("extra", None)) or {}
        vid = vd.get("village_id")
        svid = str(vd.get("site_village_id")) if vd.get("site_village_id") is not None else None
        node = con.execute("SELECT * FROM geo_node WHERE id=?", (vid,)).fetchone()
        node = _row_dict(node)
        vurl = (node or {}).get("canonical_url") or vd.get("source_url")
        page = con.execute("SELECT * FROM page WHERE url=?", (vurl,)).fetchone()
        page = dict(page) if page else None
        if page and page.get("requested_url"):
            page["requested_url"] = page["requested_url"]

        polling = [dict(r) for r in con.execute(
            "SELECT ordinal, name, raw FROM polling_station WHERE village_id=? ORDER BY ordinal",
            (vid,)).fetchall()]
        health = [dict(r) for r in con.execute(
            "SELECT ordinal, name, raw FROM health_centre WHERE village_id=? ORDER BY ordinal",
            (vid,)).fetchall()]
        nearby = [dict(r) for r in con.execute(
            """SELECT kind, ordinal, name, address, pin, post_office
               FROM nearby_institution WHERE village_id=? ORDER BY kind, ordinal""",
            (vid,)).fetchall()]

        places = []
        for r in con.execute(
            """SELECT pl.category, pl.ordinal, pl.place_id, pl.name, pl.address, pl.phone,
                      pl.distance_km, pl.raw AS listing_raw,
                      p.lat, p.lng, p.detail_url, p.attrs AS place_attrs, p.source_url AS place_source_url
               FROM place_listing pl
               LEFT JOIN place p ON p.place_id = pl.place_id
               WHERE pl.page_url = ?
               ORDER BY pl.category, pl.ordinal""",
            (vurl,),
        ).fetchall():
            d = dict(r)
            d["listing_raw"] = _decode(d.get("listing_raw"))
            d["place_attrs"] = _decode(d.get("place_attrs"))
            places.append(d)

        edges = []
        for r in con.execute(
            """SELECT rel, src_type, src_id, dst_type, dst_id, attrs, expired_at
               FROM geo_edge WHERE src_id=? ORDER BY rel, dst_id""",
            (vid,),
        ).fetchall():
            d = dict(r)
            d["attrs"] = _decode(d.get("attrs"))
            edges.append(d)

        weather = None
        talks = [dict(r) for r in con.execute(
            "SELECT ordinal, text FROM village_talk WHERE village_id=? ORDER BY ordinal", (svid,)).fetchall()]
        tourist = [dict(r) for r in con.execute(
            "SELECT ordinal, name, url FROM village_tourist_place WHERE village_id=? ORDER BY ordinal", (svid,)).fetchall()]
        nearby_places = [dict(r) for r in con.execute(
            """SELECT ordinal, name, type, address, distance_km, detail_url
               FROM village_nearby_place WHERE village_id=? ORDER BY ordinal""", (svid,)).fetchall()]
        reach = [dict(r) for r in con.execute(
            """SELECT kind, ordinal, name, region, distance_km, station_code, url
               FROM village_reach WHERE village_id=? ORDER BY kind, ordinal""", (svid,)).fetchall()]
        wiki = [dict(r) for r in con.execute(
            "SELECT ordinal, title, url, snippet FROM village_wiki WHERE village_id=? ORDER BY ordinal", (svid,)).fetchall()]
        article = con.execute(
            "SELECT section, text, has_content FROM village_article WHERE village_id=? AND section='about_history' LIMIT 1",
            (svid,)).fetchone()
        article = dict(article) if article else None
        reviews = []
        place_ids = [f"place:{p['place_id']}" for p in places if p.get("place_id")]
        if place_ids:
            qmarks = ",".join("?" for _ in place_ids)
            for r in con.execute(
                f"""SELECT entity_id, rating, rating_text, text, author
                    FROM review WHERE entity_id IN ({qmarks}) ORDER BY entity_id, id""",
                place_ids,
            ).fetchall():
                d = dict(r)
                d["place_id"] = d["entity_id"].split(":", 1)[-1]
                reviews.append(d)

        listing_sections = [dict(r) for r in con.execute(
            """SELECT section, COUNT(*) AS n FROM listing_item
               WHERE page_url=? GROUP BY section ORDER BY section""", (vurl,)).fetchall()]
        listing_items = []
        for r in con.execute(
            """SELECT section, ordinal, label, href, resolved_node_id, raw
               FROM listing_item WHERE page_url=? ORDER BY section, ordinal""", (vurl,)).fetchall():
            d = dict(r)
            d["raw"] = _decode(d.get("raw"))
            listing_items.append(d)

        counts = {
            "polling_stations": len(polling),
            "health_centres": len(health),
            "nearby_institutions": len(nearby),
            "places": len(places),
            "place_categories": len({p["category"] for p in places}),
            "places_with_detail": sum(1 for p in places if p.get("detail_url")),
            "places_with_coords": sum(1 for p in places if p.get("lat") is not None),
            "edges": len(edges),
            "listing_rows": len(listing_items),
            "tourist_places": len(tourist),
            "nearby_places": len(nearby_places),
            "reach_items": len(reach),
            "wiki_articles": len(wiki),
            "reviews": len(reviews),
            "talks": len(talks),
            "has_weather": 1 if weather else 0,
        }
        return {
            "village": vd,
            "extra": extra,
            "node": node,
            "page": page,
            "canonical_url": vurl,
            "polling_stations": polling,
            "health_centres": health,
            "nearby_institutions": nearby,
            "places": places,
            "edges": edges,
            "listing_sections": listing_sections,
            "listing_items": listing_items,
            "weather": weather,
            "talks": talks,
            "tourist_places": tourist,
            "nearby_places": nearby_places,
            "reach": reach,
            "wiki": wiki,
            "article": article,
            "reviews": reviews,
            "counts": counts,
        }
    finally:
        con.close()


def make_handler(db_path: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                try:
                    self._send(HTTPStatus.OK, UI_FILE.read_bytes(), "text/html; charset=utf-8")
                except OSError as e:
                    self._json({"error": f"UI file missing: {e}"}, 500)
                return
            if u.path == "/api/villages":
                q = (qs.get("q") or [""])[0]
                try:
                    vs = search_villages(db_path, q)
                    total = count_villages(db_path)
                    self._json({"villages": vs, "total": total, "shown": len(vs)})
                except Exception as e:  # noqa: BLE001
                    self._json({"error": str(e)}, 500)
                return
            if u.path == "/api/village":
                vid = (qs.get("id") or [None])[0]
                name = (qs.get("name") or [None])[0]
                try:
                    res = get_village(db_path, vid, name)
                except Exception as e:  # noqa: BLE001
                    self._json({"error": str(e)}, 500)
                    return
                if res.get("error"):
                    self._json(res, 404)
                else:
                    self._json(res)
                return
            self._json({"error": "not found"}, 404)

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description="onefivenine village explorer web app")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    if not Path(args.db).exists():
        print(f"database not found: {args.db}", file=sys.stderr)
        return 2
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(args.db))
    print(f"serving on http://{args.host}:{args.port}/  (db: {args.db})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
