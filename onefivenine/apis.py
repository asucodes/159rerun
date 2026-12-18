"""Parsers + endpoint builders for per-village AJAX data endpoints.

These are the dynamic data points loaded on onefivenine village/place pages:
weather, village talk, tourist places, nearby places (full list), how-to-reach
(airports + rail stations), Wikipedia snippets, About-History article and place
reviews. Endpoints are called manually (robots ignored per project decision).
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit, urlencode

from lxml import html

BASE = "https://www.onefivenine.com"


def _norm(s):
    return " ".join((s or "").split())


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def _doc(html_text: str):
    doc = html.document_fromstring(html_text)
    for bad in doc.xpath("//script|//style|//noscript"):
        bad.drop_tree()
    return doc


def _lines_with_breaks(el) -> list[str]:
    chunks = []

    def walk(node):
        if not isinstance(node.tag, str):
            if node.tail:
                chunks.append(node.tail)
            return
        tag = node.tag.lower()
        if tag in ("script", "style", "noscript"):
            return
        if tag == "br":
            chunks.append("\n")
            return
        if node.text:
            chunks.append(node.text)
        for ch in node:
            walk(ch)
            if ch.tail:
                chunks.append(ch.tail)

    walk(el)
    return [_norm(x) for x in "".join(chunks).split("\n") if _norm(x)]


def _village_id(doc, url: str | None, village_id=None):
    if village_id not in (None, ""):
        return str(village_id)
    if url:
        q = parse_qs(urlsplit(url).query)
        if q.get("villageId"):
            return q["villageId"][0]
    for inp in doc.xpath("//input[@name='villageId']"):
        v = (inp.get("value") or "").strip()
        if v:
            return v
    return None


def _place_id(url: str, place_id=None):
    if place_id not in (None, ""):
        return str(place_id)
    q = parse_qs(urlsplit(url).query)
    return (q.get("productId") or [None])[0]


# ---------------------------------------------------------------- weather
def parse_weather(html_text: str, url: str, village_id=None) -> dict:
    doc = _doc(html_text)
    warnings = []
    wx = doc.xpath("//section[contains(@class,'wx')]")
    root = wx[0] if wx else doc
    name = None
    h2 = root.xpath(".//h2")
    if h2:
        m = re.search(r"Weather in\s+(.+)$", _norm(h2[0].text_content()), re.I)
        if m:
            name = _norm(m.group(1))
    temp_text = _norm((root.xpath(".//span[contains(@class,'wx-temp')]") or [None])[0].text_content()) if root.xpath(".//span[contains(@class,'wx-temp')]") else None
    temp_c = None
    if temp_text:
        m = re.search(r"(-?\d+(?:\.\d+)?)", temp_text)
        if m:
            temp_c = float(m.group(1))
    desc = _norm((root.xpath(".//span[contains(@class,'wx-desc')]") or [None])[0].text_content()) if root.xpath(".//span[contains(@class,'wx-desc')]") else None
    humidity = None
    wind = None
    for li in root.xpath(".//ul[contains(@class,'wx-facts')]//li"):
        t = _norm(li.text_content())
        m = re.search(r"Humidity\s+(\d+)%", t, re.I)
        if m:
            humidity = int(m.group(1))
        m = re.search(r"Wind\s+(.+)$", t, re.I)
        if m:
            wind = _norm(m.group(1))
    note = _norm(" ".join(x.text_content() for x in root.xpath(".//p[contains(@class,'wx-note')]")))
    updated_text = None
    m = re.search(r"(Updated\s+[^.]+\.)", note)
    if m:
        updated_text = _norm(m.group(1))
    nearest = None
    m = re.search(r"Nearest weather station:\s*(.+?)\.", note)
    if m:
        nearest = _norm(m.group(1))
    forecast = []
    for tr in root.xpath(".//table//tr"):
        day = _norm(" ".join(x.text_content() for x in tr.xpath(".//td[contains(@class,'wx-day')]")))
        if not day:
            continue
        cond = _norm(" ".join(x.text_content() for x in tr.xpath(".//td[contains(@class,'wx-cond')]")))
        rng = _norm(" ".join(x.text_content() for x in tr.xpath(".//td[contains(@class,'wx-range')]")))
        low = high = None
        m = re.search(r"(-?\d+)\s*°?\s*to\s*(-?\d+)\s*°?C", rng)
        if m:
            low, high = int(m.group(1)), int(m.group(2))
        img = tr.xpath(".//img/@alt")
        if not cond and img:
            cond = _norm(img[0])
        forecast.append({"day": day, "low_c": low, "high_c": high, "range": rng, "condition": cond})
    vid = _village_id(doc, url, village_id) or _slug(name)
    rid = f"village_weather:{vid}"
    rec = {
        "_table": "village_weather", "id": rid, "village_id": vid, "name": name,
        "temp_c": temp_c, "temp_text": temp_text, "description": desc,
        "humidity_pct": humidity, "wind": wind, "updated_text": updated_text,
        "nearest_station": nearest, "forecast": forecast, "source_url": url,
    }
    if not wx:
        warnings.append("weather section not found")
    return {"status": "ok", "records": [(rid, rec)],
            "counts": {"forecast_days": len(forecast), "records": 1}, "warnings": warnings}


# ---------------------------------------------------------------- village talk
_TALK_NOISE = ("Talk", "Post News or Events about this")
_TALK_BREAK = re.compile(r"<br\s*/?>\s*<br\s*/?>", re.I)


def _talk_comments(box, split_markup: bool) -> list:
    """One string per comment, author included ("... by someone").

    villageTalksHtml separates comments with <br><br> and puts line breaks inside
    a comment (before the author link, or in the user's own text), so it is split
    on the markup. villageTalks has no <br>; there comments are separated by a
    blank line.
    """
    if split_markup:
        raw = html.tostring(box, encoding="unicode", with_tail=False)
        chunks = [html.fragment_fromstring(c, create_parent="div").text_content()
                  for c in _TALK_BREAK.split(raw)]
    else:
        chunks = re.split(r"\n\s*\n", box.text_content())
    out = []
    for c in chunks:
        t = _norm(c)
        if t and t not in _TALK_NOISE:
            out.append(t)
    return out


def parse_talk(html_text: str, url: str, village_id=None) -> dict:
    doc = _doc(html_text)
    vid = _village_id(doc, url, village_id)
    # The page carries the same comments twice, in sibling divs villageTalks and
    # villageTalksHtml. Reading both stored every comment twice, so use the first
    # one that has any.
    comments = []
    for sel, split_markup in (("//div[@id='villageTalksHtml']", True),
                              ("//div[@id='villageTalks']", False)):
        for box in doc.xpath(sel):
            comments += _talk_comments(box, split_markup)
        if comments:
            break
    # de-dup consecutive
    dedup = []
    for c in comments:
        if not dedup or dedup[-1] != c:
            dedup.append(c)
    recs = []
    for i, text in enumerate(dedup, 1):
        rid = f"village_talk:{vid or 'unknown'}:{i}"
        recs.append((rid, {
            "_table": "village_talk", "id": rid, "village_id": vid, "ordinal": i,
            "text": text, "source_url": url,
        }))
    return {"status": "ok", "records": recs, "counts": {"talks": len(recs)}, "warnings": []}


# ---------------------------------------------------------------- tourist places
def parse_tourist_places(html_text: str, url: str, village_id=None) -> dict:
    doc = _doc(html_text)
    vid = _village_id(doc, url, village_id)
    recs = []
    seen = set()
    ordn = 0
    for sp in doc.xpath("//span[@title]"):
        path = (sp.get("title") or "").strip()
        if not path.startswith("/india/Travel/Place/"):
            continue
        name = _norm(sp.text_content())
        if not name or path in seen:
            continue
        seen.add(path)
        ordn += 1
        rid = f"village_tourist_place:{vid or 'unknown'}:{ordn}"
        full = path if path.startswith("http") else BASE + path
        recs.append((rid, {
            "_table": "village_tourist_place", "id": rid, "village_id": vid,
            "ordinal": ordn, "name": name, "path": path, "url": full, "source_url": url,
        }))
    return {"status": "ok", "records": recs, "counts": {"places": len(recs)}, "warnings": []}


# ---------------------------------------------------------------- nearby places (full)
def parse_nearby_places(html_text: str, url: str, village_id=None) -> dict:
    doc = _doc(html_text)
    vid = _village_id(doc, url, village_id)
    recs = []
    for sp in doc.xpath("//span[contains(@class,'fklink1')]"):
        lines = _lines_with_breaks(sp)
        if not lines:
            continue
        head = lines[0]
        name, typ = (head.rsplit(",", 1) + [None])[:2] if "," in head else (head, None)
        name = _norm(name)
        typ = _norm(typ) if typ else None
        address = _norm(lines[1]) if len(lines) > 1 else None
        td = sp.getparent()
        td_text = _norm(td.text_content())
        m = re.search(r"(\d+(?:\.\d+)?)\s*K\.\s*M\.", td_text)
        dist = float(m.group(1)) if m else None
        detail = None
        for a in td.xpath(".//a[@href]"):
            h = a.get("href") or ""
            if "/india/MyPlace/" in h:
                detail = h if h.startswith("http") else BASE + h
                break
        if not name:
            continue
        ordn = len(recs) + 1
        rid = f"village_nearby_place:{vid or 'unknown'}:{ordn}"
        recs.append((rid, {
            "_table": "village_nearby_place", "id": rid, "village_id": vid,
            "ordinal": ordn, "name": name, "type": typ, "address": address,
            "distance_km": dist, "detail_url": detail, "source_url": url,
        }))
    return {"status": "ok", "records": recs, "counts": {"places": len(recs)}, "warnings": []}


# ---------------------------------------------------------------- how to reach
def parse_how_to_reach(html_text: str, url: str, village_id=None) -> dict:
    doc = _doc(html_text)
    vid = _village_id(doc, url, village_id)
    events = []

    def walk(el):
        if not isinstance(el.tag, str):
            return
        tag = el.tag.lower()
        if tag in ("script", "style", "noscript"):
            return
        if tag == "h3":
            events.append(("h3", _norm(el.text_content())))
            return
        if tag == "div" and "list_row" in (el.get("class") or ""):
            events.append(("row", el))
            return
        for ch in el:
            walk(ch)

    walk(doc)
    current_kind = None
    counters = {"airport": 0, "rail": 0}
    recs = []
    for ev in events:
        if ev[0] == "h3":
            t = ev[1].lower()
            if "airports" in t or "air port" in t:
                current_kind = "airport"
            elif "railway" in t and "station" in t:
                current_kind = "rail"
            else:
                current_kind = None
            continue
        if not current_kind:
            continue
        row = ev[1]
        h2 = row.xpath(".//h2")
        name = _norm(h2[0].text_content()) if h2 else ""
        if not name:
            continue  # skip empty placeholder rows
        link = None
        code = None
        if h2:
            for a in h2[0].xpath(".//a[@href]"):
                h = a.get("href") or ""
                if "/india/Rail/RailwayStation/" in h:
                    link = BASE + h if not h.startswith("http") else h
                    code = h.rstrip("/").split("/")[-1]
                    break
        lines = _lines_with_breaks(row)
        # drop the name line(s)
        rest = [ln for ln in lines if ln and ln != name]
        dist = None
        m = re.search(r"([\d.]+)\s*KM\s*near", " ".join(rest), re.I)
        if m:
            dist = float(m.group(1))
        region = None
        for ln in rest:
            if "," in ln and "KM" not in ln and "near" not in ln:
                region = ln.strip(" ,")
        counters[current_kind] += 1
        idx = counters[current_kind]
        rid = f"village_reach:{vid or 'unknown'}:{current_kind}:{idx}"
        recs.append((rid, {
            "_table": "village_reach", "id": rid, "village_id": vid,
            "kind": current_kind, "ordinal": idx, "name": name, "region": region,
            "distance_km": dist, "station_code": code, "url": link, "source_url": url,
        }))
    return {"status": "ok", "records": recs,
            "counts": {"airports": counters["airport"], "rail_stations": counters["rail"]},
            "warnings": []}


# ---------------------------------------------------------------- wiki articles
def parse_wiki(html_text: str, url: str, village_id=None) -> dict:
    doc = _doc(html_text)
    vid = _village_id(doc, url, village_id)
    recs = []
    ordn = 0
    for sp in doc.xpath("//span[contains(@class,'fklink')][@title]"):
        link = (sp.get("title") or "").strip()
        if not link.startswith("http") or "wikipedia.org" not in link:
            continue
        title = _norm(sp.text_content())
        if not title:
            continue
        snippet = None
        sib = sp.getnext()
        while sib is not None:
            if isinstance(sib.tag, str) and "articDisp" in (sib.get("class") or ""):
                snippet = _norm(sib.text_content())
                break
            if isinstance(sib.tag, str) and sib.tag in ("div", "span") and sib.text_content().strip():
                # stop if another article starts
                if "fklink" in (sib.get("class") or ""):
                    break
            sib = sib.getnext()
        ordn += 1
        rid = f"village_wiki:{vid or 'unknown'}:{ordn}"
        recs.append((rid, {
            "_table": "village_wiki", "id": rid, "village_id": vid, "ordinal": ordn,
            "title": title, "url": link, "snippet": snippet, "source_url": url,
        }))
    return {"status": "ok", "records": recs, "counts": {"articles": len(recs)}, "warnings": []}


# ---------------------------------------------------------------- about/history article
def parse_about_history(html_text: str, url: str, village_id=None) -> dict:
    doc = _doc(html_text)
    vid = _village_id(doc, url, village_id)
    boxes = doc.xpath("//div[contains(@class,'articDisp')]")
    text = _norm(" ".join(b.text_content() for b in boxes))
    has_content = bool(text) and "There is No Information" not in text
    rid = f"village_article:{vid or 'unknown'}:about_history"
    rec = {
        "_table": "village_article", "id": rid, "village_id": vid,
        "section": "about_history", "text": text or None,
        "has_content": 1 if has_content else 0, "source_url": url,
    }
    return {"status": "ok", "records": [(rid, rec)],
            "counts": {"has_content": 1 if has_content else 0}, "warnings": []}


# ---------------------------------------------------------------- place reviews
RATING_MAP = {"poor": 1, "fair": 2, "good": 3, "very good": 4, "excellent": 5}


def parse_reviews(html_text: str, url: str, place_id=None) -> dict:
    doc = _doc(html_text)
    pid = _place_id(url, place_id)
    recs = []
    for table in doc.xpath("//div[@id='reviewId']//table"):
        rows = table.xpath(".//tr")
        started = False
        for tr in rows:
            cells = [_norm(td.text_content()) for td in tr.xpath("./td")]
            cells = [c for c in cells if c] if False else cells
            joined = " ".join(cells)
            if not started:
                if "Review" in joined and "Rating" in joined:
                    started = True
                continue
            if not any(cells):
                continue
            # skip empty spacer rows
            vals = [_norm(c) for c in cells]
            if len(vals) < 3:
                continue
            text, rating_text, author = vals[0], vals[1], vals[2]
            if not (text or rating_text or author):
                continue
            rating = RATING_MAP.get(rating_text.lower())
            ordn = len(recs) + 1
            rid = f"review:{pid or 'unknown'}:{ordn}"
            recs.append((rid, {
                "_table": "review", "id": rid, "entity_type": "place",
                "entity_id": f"place:{pid}", "rating": rating,
                "rating_text": rating_text or None, "text": text or None,
                "author": author or None, "raw_text": joined, "source_url": url,
            }))
    return {"status": "ok", "records": recs, "counts": {"reviews": len(recs)}, "warnings": []}


# ---------------------------------------------------------------- endpoint builders
def village_api_urls(village_id: str, canonical_url: str) -> list[tuple[str, str, callable]]:
    """Return (page_type, url, parser) for a village's dynamic endpoints."""
    vid = str(village_id)
    path = urlsplit(canonical_url).path.rstrip("/")
    q = urlencode({"villageId": vid})
    about = path.replace("/india/villages/", "/india/dont/articles/villages/") + "/About-History"
    return [
        ("village_talk", f"{BASE}/talk.dont?method=listVillageTalk&{q}", parse_talk),
        ("village_tourist", f"{BASE}/travel.dont?method=nearByVillageTravelPlace&{q}", parse_tourist_places),
        ("village_nearby", f"{BASE}/place.dont?method=nearByPlacesByPlace&{q}", parse_nearby_places),
        ("village_reach", f"{BASE}/rail.dont?method=howtoReachVillage&{q}", parse_how_to_reach),
        ("village_wiki", f"{BASE}/villageOps.dont?method=moreInfoFromWiki&{q}", parse_wiki),
        ("village_article", f"{BASE}{about}", parse_about_history),
    ]


def review_url(place_id: str) -> str:
    return f"{BASE}/review.dont?method=loadReviews&productId={place_id}&productType=GPlace"
