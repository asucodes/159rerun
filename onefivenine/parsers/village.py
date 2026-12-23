"""Tier-2 village detail page parser.

Page: /india/villages/<State?>/<District>/<Taluk>/<Village> (pretty URL from
sitemap; allowed by robots.txt). Captures every server-rendered field and every
linked data point: village identity/admin, LGD code, constituencies/MLA/MP,
sarpanch, PIN/post office, languages, highways/rivers, nearby villages/cities/
borders, about/overview, census table, politics, polling stations, rail/road
reach, nearby schools/colleges/health centres, POI preview rows (top 4 per
category) with placeIds and "more .." listing links, and links to sub-villages.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from lxml import html

from .. import ids, records
from ..ids import absolute_url, canonical_path, canonical_url, node_id
from . import register

HEAD_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
SKIP_TAGS = {"script", "style", "noscript"}
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


def _norm(s):
    return " ".join((s or "").split())


def _is_el(x):
    return isinstance(getattr(x, "tag", None), str)


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def _flatten_sections(doc):
    sections = []
    cur = None

    def start(name):
        nonlocal cur
        if cur is not None:
            sections.append(cur)
        cur = {"name": name, "parts": [], "links": []}

    def walk(el):
        if not _is_el(el):
            return
        tag = el.tag.lower()
        if tag in SKIP_TAGS:
            return
        if tag in HEAD_TAGS:
            name = _norm(el.text_content())
            if name:
                start(name)
            return
        if tag == "a" and el.get("href") and cur is not None:
            cur["links"].append((_norm(el.text_content()), el.get("href")))
        if el.text and cur is not None:
            cur["parts"].append(el.text)
        for ch in el:
            if _is_el(ch):
                walk(ch)
                if ch.tail and cur is not None:
                    cur["parts"].append(ch.tail)
            else:
                if ch.tail and cur is not None:
                    cur["parts"].append(ch.tail)

    walk(doc)
    if cur is not None:
        sections.append(cur)
    for s in sections:
        s["text"] = _norm(" ".join(s["parts"]))
    return sections


def _lines_with_breaks(el) -> list[str]:
    """Visible text lines inside an element, splitting on <br> and skipping
    scripts/styles."""
    chunks = []

    def walk(node):
        if not _is_el(node):
            return
        tag = node.tag.lower()
        if tag in SKIP_TAGS:
            return
        if tag == "br":
            chunks.append("\n")
            return
        if node.text:
            chunks.append(node.text)
        for ch in node:
            if _is_el(ch):
                walk(ch)
                if ch.tail:
                    chunks.append(ch.tail)
            else:
                if ch.tail:
                    chunks.append(ch.tail)

    walk(el)
    raw = "".join(chunks)
    return [_norm(x) for x in raw.split("\n") if _norm(x)]


NAME_LABELS = ("Village Name", "Town Name", "Locality Name", "City Name")
# the tehsil level goes by these names depending on the state, most common first
TALUK_LABELS = ("taluk name", "tehsil name", "taluka name", "mandal name", "circle name", "sub-division name")
# identity rows kept as-is under extra.identity
IDENTITY_EXTRA = ("main village name", "alternate village name", "commodities prices",
                  "region", "ward", "urban local body", "municipality", "city name")


def _parse_top_box(doc) -> dict:
    """Label : value lines from the identity box."""
    container = None
    # Some villages no longer show an LGD Code row; the identity box still
    # always starts with "Village Name", so do not require LGD Code here.
    # Circle headquarters and census towns use the same page with "Town Name"
    # (seen in Arunachal: Walong, Hayuliang), and city streets/colonies use it
    # with "Locality Name"; both are read as the name and kept in page_label.
    label = NAME_LABELS[0]
    for el in doc.xpath("//div[contains(@class,'boxinside2')]"):
        txt = el.text_content()
        found = next((lb for lb in NAME_LABELS if lb in txt), None)
        if found:
            container, label = el, found
            break
    if container is None:
        # no identity box div: take whichever label the page uses anywhere
        label = next((lb for lb in NAME_LABELS
                      if doc.xpath(f"//*[contains(normalize-space(),'{lb}')]")), NAME_LABELS[0])
    if container is None:
        # fallback: nearest ancestor of the name label
        sp = doc.xpath(f"//*[contains(normalize-space(),'{label}')]")
        for s in sp:
            p = s
            for _ in range(6):
                p = p.getparent()
                if p is None:
                    break
                if label in p.text_content() and len(p.text_content()) < 8000:
                    container = p
                    break
            if container is not None:
                break
    labels = {}
    if container is None:
        return labels
    KNOWN = ("village name", "town name", "locality name", "city name", "lgd code", "block name", "taluk name", "tehsil name",
             "district", "state", "division", "elevation / altitude",
             "telephone code / std code", "assembly constituency", "assembly mla",
             "lok sabha constituency", "parliament mp", "sarpanch name", "pin code",
             "post office name", "grama panchayat", "gram panchayat",
             # state-specific names for the tehsil level and the panchayat
             "taluka name", "mandal name", "circle name", "sub-division name",
             "village panchayat", "gaon panchayat",
             # extra identity rows seen in the 2026 layout
             "main village name", "alternate village name", "commodities prices",
             "region", "ward", "urban local body", "municipality")
    ACTION_NOISE = re.compile(
        r"^(?:update sarpanch name|enter sarpanch name|update|correct the location.*|"
        r"correct pin code.*|enter pin code.*|retrieve|map of .*|confirm)$", re.I)
    lines = _lines_with_breaks(container)
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^\s*([A-Za-z /()]+?)\s*:\s*(.*)$", line)
        if not m:
            i += 1
            continue
        key = _norm(m.group(1)).lower()
        val = _norm(m.group(2))
        if key in ("town name", "locality name", "city name") and "village name" not in labels:
            # the first name row is the page's own name; a later "City Name" row
            # on a locality page names its parent city and is kept as city_name
            labels["_page_label"] = key.split()[0]
            key = "village name"
        if key in KNOWN:
            if not val:
                # value may be on following line(s) until the next label/action line
                extra = []
                j = i + 1
                while j < len(lines):
                    nxt = lines[j]
                    nm = re.match(r"^\s*([A-Za-z /()]+?)\s*:", nxt)
                    nkey = _norm(nm.group(1)).lower() if nm else ""
                    if ACTION_NOISE.match(nxt) or nkey.startswith(("enter", "update")):
                        j += 1
                        continue
                    if nm:
                        # any other "Label :" line ends the value; a blank Sarpanch row used
                        # to swallow the form's "PinCode :" label as the sarpanch's name
                        break
                    # local-script continuation for village name, otherwise stop at first value line
                    extra.append(nxt)
                    if key not in ("village name",):
                        break
                    if len(extra) >= 2:
                        break
                    j += 1
                val = _norm(" ".join(extra))
                i = j if val else i + 1
            else:
                i += 1
            if key not in labels or val:
                labels[key] = val
            # no early stop at Post Office Name: rows like "Alternate Village Name"
            # come after the PIN lookup form in the 2026 layout
        else:
            i += 1
    return labels


def _parse_languages(sections):
    sec = next((s for s in sections if s["name"].startswith("Languages spoken in ")), None)
    if not sec:
        return [], None
    t = re.sub(r"Mother tongue.*$", "", sec["text"]).strip()
    out = []
    for part in t.split(","):
        m = re.match(r"\s*(.+?)\s+([0-9]+(?:\.[0-9]+)?)%", part)
        if m:
            out.append({"language": _norm(m.group(1)), "pct": float(m.group(2))})
    return out, sec["name"]


def _parse_census(doc):
    out = {}
    for tb in doc.xpath("//table"):
        rows = []
        for tr in tb.xpath(".//tr"):
            cells = [_norm(td.text_content()) for td in tr.xpath("./td|./th")]
            cells = [c for c in cells if c]
            if cells:
                rows.append(cells)
        if rows and rows[0] and rows[0][0].lower() == "census parameter":
            for r in rows[1:]:
                if len(r) >= 2:
                    out[r[0]] = r[1]
            if out:
                break
    return out


def _parse_numbered(text):
    out = []
    for m in re.finditer(r"(\d+)\)\s*(.*?)(?=\s*\d+\)|$)", text):
        val = _norm(m.group(2)).strip(" ,")
        if val:
            out.append(val)
    return out


def _parse_directory(doc, prefix):
    entries = []
    for h in doc.xpath("//h3"):
        t = _norm(h.text_content())
        if not t.lower().startswith(prefix):
            continue
        parent = h.getparent()
        if parent is None:
            continue
        kids = [c for c in parent if _is_el(c)]
        if h not in kids:
            continue
        if not any(c.tag == "b" for c in kids[kids.index(h) + 1:]):
            continue
        pending = None
        for c in kids[kids.index(h) + 1:]:
            if c.tag in HEAD_TAGS:
                break
            if c.tag == "b":
                pending = _norm(c.text_content())
            elif c.tag == "div" and "list_item" in (c.get("class") or "") and pending:
                addr = _norm(c.text_content())
                addr = re.sub(r"^Address\s*:\s*", "", addr).strip()
                entries.append((pending, addr or None))
                pending = None
    return entries


def _parse_poi_blocks(doc, village_rid, page_url, add_edge):
    """POI category blocks: <h3>Category in Village</h3> + div.list_row rows +
    a 'more ..' link to /india/Listing/Town/<cat>/<district>/<taluk>."""
    listing = []
    place_recs = []
    place_listing_recs = []
    cat_summary = []
    seen_place = set()

    # Walk in document order: h3 headings start/end blocks; list_row events and
    # "more .." links belong to the most recent heading if it is a POI category.
    events = []

    def walk(el):
        if not _is_el(el):
            return
        tag = el.tag.lower()
        if tag in SKIP_TAGS:
            return
        if tag == "h3":
            events.append(("h3", _norm(el.text_content())))
            return
        if tag == "div" and "list_row" in (el.get("class") or ""):
            events.append(("row", el))
            return  # don't walk inside row for category events
        if tag == "a" and el.get("href"):
            href = ids.absolute_url(page_url, el.get("href"))
            if "/india/Listing/Town/" in href:
                events.append(("more", href, _norm(el.text_content())))
        for ch in el:
            walk(ch)

    walk(doc)
    blocks = []
    cur = None
    for ev in events:
        if ev[0] == "h3":
            if cur is not None:
                blocks.append(cur)
            title = ev[1]
            cur = {"heading": title, "rows": [], "more": None, "more_text": None}
        elif cur is None:
            continue
        elif ev[0] == "row":
            cur["rows"].append(ev[1])
        elif ev[0] == "more" and cur["more"] is None:
            cur["more"] = ev[1]
            cur["more_text"] = ev[2]
    if cur is not None:
        blocks.append(cur)

    for blk in blocks:
        rows = blk["rows"]
        if not rows:
            continue
        title = blk["heading"]
        more = blk["more"]
        more_slug = None
        if more:
            parts = [p for p in urlsplit(more).path.split("/") if p]
            if "Town" in parts and parts.index("Town") + 1 < len(parts):
                more_slug = parts[parts.index("Town") + 1]
        prefix = _norm(re.sub(r"\s+(?:in|near)\s+.*$", "", title)).lower()
        CAT_SLUGS = {
            "bus stops": "busstops", "atms": "atms", "cinema theaters": "movies",
            "temples": "temples", "mosques": "mosques", "hotels ,lodges": "hotels",
            "hotels , lodges": "hotels", "restaurants": "restaurants", "hospitals": "hospitals",
            "petrol bunks": "petrolpumps", "colleges": "colleges", "schools": "schools",
            "electronic shops": "electronics", "super markets": "supermarkets",
            "local parks": "parks", "police stations": "police",
            "governement offices": "govtoffices", "government offices": "govtoffices",
        }
        cat_key = CAT_SLUGS.get(prefix) or _slug(prefix) or more_slug
        cat_summary.append({"heading": title, "category": cat_key, "more_url": more,
                            "more_category": more_slug, "n": len(rows)})

        if more:
            more_canon = canonical_url(more)
            add_edge("village", village_rid, "place_listing", more_canon, "more_listing",
                     attrs={"category": cat_key, "more_category": more_slug, "heading": title},
                     page_url=page_url, ordinal=len(cat_summary))
            lr, ld = records.listing_item(page_url, f"poi_more:{cat_key}", 1,
                                          blk["more_text"] or "more ..", more_canon,
                                          None, {"heading": title, "category": more_slug})
            listing.append((lr, ld))

        for idx, row in enumerate(rows, 1):
            h2 = row.xpath(".//h2")
            name = _norm(h2[0].text_content()) if h2 else ""
            if not name:
                continue
            href = None
            place_id = None
            action = None
            for a in row.xpath(".//a[@href]"):
                abs_href = ids.absolute_url(page_url, a.get("href"))
                if "viewGGPlace" in abs_href:
                    href = abs_href
                    q = parse_qs(urlsplit(abs_href).query)
                    place_id = (q.get("placeId") or [None])[0]
                    action = _norm(a.text_content())
                    break
            text = _norm(row.text_content())
            if text.startswith(name):
                text = text[len(name):].strip()
            if action and text.endswith(action):
                text = text[: -len(action)].strip()
            dist = None
            m = re.search(r"([\d.]+)\s*KM\s*distance", text, re.I)
            if m:
                dist = float(m.group(1))
                text = (text[:m.start()] + text[m.end():]).strip()
            address = text or None
            if not place_id:
                continue
            place_rid = f"place:{place_id}"
            raw_place = {"category": cat_key, "more_category": more_slug, "heading": title,
                         "address": address, "distance_km": dist, "action": action}
            place_listing_recs.append(records.domain_record(
                "place_listing",
                f"place_listing:{_slug(canonical_path(page_url))}:{cat_key}:{idx}",
                page_url=page_url, category=cat_key, ordinal=idx, place_id=place_id,
                name=name, address=address, phone=None, distance_km=dist, raw=raw_place,
            ))
            if place_rid not in seen_place:
                seen_place.add(place_rid)
                place_recs.append(records.domain_record(
                    "place", place_rid, place_id=place_id, name=name, address=address,
                    phone=None, category=cat_key, source_url=page_url,
                ))
            lr, ld = records.listing_item(page_url, f"poi:{cat_key}", idx, name, href,
                                          place_rid, raw_place)
            listing.append((lr, ld))
            add_edge("village", village_rid, "place", place_rid, "has_poi",
                     attrs={"category": cat_key, "more_category": more_slug, "name": name,
                            "address": address, "distance_km": dist}, page_url=page_url, ordinal=idx)
    return listing, place_recs, place_listing_recs, cat_summary


@register("village_detail")
def parse_village_detail(html_text: str, url: str) -> dict:
    doc = html.document_fromstring(html_text)
    for bad in doc.xpath("//script|//style|//noscript"):
        bad.drop_tree()
    warnings = []
    nodes = {}
    edges = {}
    listing = []
    extra = {}

    def add_node(node_type, rid, **kw):
        if rid in nodes:
            d = nodes[rid][1]
            for k, v in kw.items():
                if v is not None and (k not in d or d[k] is None):
                    d[k] = v
            return
        nodes[rid] = records.node(node_type, rid, **kw)

    def add_edge(src_type, src_id, dst_type, dst_id, rel, **kw):
        rid, data = records.edge(src_type, src_id, dst_type, dst_id, rel, **kw)
        if rid not in edges:
            edges[rid] = (rid, data)
        return rid

    base_url = url
    page_url = canonical_url(url)
    path = canonical_path(url)
    village_rid = node_id("village", page_url)

    # hidden site village id
    site_village_id = None
    for inp in doc.xpath("//input[@name='villageId']"):
        v = (inp.get("value") or "").strip()
        if v:
            site_village_id = v
            break
    if not site_village_id:
        warnings.append("villageId hidden field missing")

    # breadcrumb state/district/taluk
    state_url = district_url = taluk_url = None
    state_name = district_name = taluk_name = None
    for a in doc.xpath("//a[@href]"):
        href = ids.absolute_url(base_url, a.get("href"))
        p = canonical_path(href)
        if p.startswith("/india/villag/state/"):
            state_url = canonical_url(href)
            state_name = _norm(a.text_content()) or state_name
        elif re.match(r"^/india/villag/[^/]+$", p):
            district_url = canonical_url(href)
            district_name = _norm(a.text_content()) or district_name
        elif re.match(r"^/india/villag/[^/]+/[^/]+$", p):
            # taluk breadcrumb (same 3-segment pattern as a district/taluk page)
            if p.split("/")[3] not in ("state",):
                taluk_url = canonical_url(href)
                taluk_name = _norm(a.text_content()) or taluk_name
    state_id = node_id("state", state_url) if state_url else None
    district_id = node_id("district", district_url) if district_url else None
    taluk_id = node_id("taluk", taluk_url) if taluk_url else None

    top = _parse_top_box(doc)
    if not top:
        warnings.append("identity box labels not found")

    # name / local name
    raw_name = top.get("village name", "")
    local_name = None
    village_name = raw_name
    m = re.match(r"^(.+?)\s*\((.+)\)\s*$", raw_name)
    if m:
        village_name = _norm(m.group(1))
        local_name = _norm(m.group(2))
    if not village_name:
        title = _norm(doc.xpath("string(//title)"))
        village_name = title.split(" Village")[0].strip() or taluk_name or ""
    taluk_name = taluk_name or top.get("taluk name") or top.get("block name")
    if not taluk_url and taluk_name:
        # page gives Taluk/Block name; link might not exist; keep name only
        pass

    lgd_code = top.get("lgd code") or None
    block_name = top.get("block name") or None
    taluk_label = next((k for k in TALUK_LABELS if top.get(k)), None)
    taluk_name_field = top.get(taluk_label) if taluk_label else None
    identity = {k.replace(" ", "_"): top[k] for k in IDENTITY_EXTRA if top.get(k)}
    if taluk_label:
        identity["taluk_label"] = taluk_label
    if block_name and not taluk_name:
        taluk_name = block_name
    if taluk_name_field and not taluk_name:
        taluk_name = taluk_name_field

    elevation_m = None
    m = re.search(r"([\d.]+)", top.get("elevation / altitude", ""))
    if m:
        elevation_m = float(m.group(1))
        if elevation_m.is_integer():
            elevation_m = int(elevation_m)

    def strip_suffix(v, suffix):
        # A blank field on the page still carries the suffix ("parliamentary
        # constituency" with no name in front), so the suffix may be the whole value.
        v = _norm(v)
        return re.sub(rf"(?:^|\s+){re.escape(suffix)}\s*$", "", v, flags=re.I).strip()

    assembly = strip_suffix(top.get("assembly constituency", ""), "assembly constituency") or None
    parliament = strip_suffix(top.get("lok sabha constituency", ""), "parliamentary constituency") or None
    mla = top.get("assembly mla") or None
    mp = top.get("parliament mp") or None
    sarpanch = top.get("sarpanch name") or None
    pin_code = top.get("pin code") or None
    post_office = top.get("post office name") or None
    gram_panchayat = (top.get("grama panchayat") or top.get("gram panchayat")
                      or top.get("village panchayat") or top.get("gaon panchayat") or None)
    if gram_panchayat:
        gram_panchayat = re.sub(r"\s+GRAMA?\s+PANCHAYAT\s*$", "", gram_panchayat, flags=re.I).strip() or gram_panchayat
    std_code = top.get("telephone code / std code") or None
    division = top.get("division") or None
    district_txt = top.get("district") or district_name
    state_txt = top.get("state") or state_name

    # emit minimal hierarchy nodes if present so standalone village graph is connected
    if state_url:
        add_node("state", state_id, name=state_name or state_txt or "", canonical_url=state_url)
    if district_url:
        add_node("district", district_id, name=district_name or district_txt or "",
                 parent_id=state_id, state_id=state_id, canonical_url=district_url)
    if taluk_url:
        add_node("taluk", taluk_id, name=taluk_name or "", parent_id=district_id,
                 state_id=state_id, district_id=district_id, canonical_url=taluk_url)

    sections = _flatten_sections(doc)
    full_text = _norm(" ".join(s["text"] for s in sections))

    # languages, census, politics, polling, health, directories
    languages, lang_heading = _parse_languages(sections)
    census = _parse_census(doc)
    census_summary = next((s["text"] for s in sections if "Census Details" in s["name"]), None)

    politics_parties = []
    pol_sec = next((s for s in sections if s["name"].startswith("Politics in ")), None)
    if pol_sec:
        t = pol_sec["text"]
        head = re.split(r"are the major political parties", t)[0]
        politics_parties = [_norm(x) for x in head.split(",") if _norm(x)]

    polling = []
    ps_sec = next((s for s in sections if s["name"].lower().startswith("polling stations")), None)
    if ps_sec:
        polling = _parse_numbered(ps_sec["text"])

    health = []
    hc_sec = next((s for s in sections if "Health Center" in s["name"] or "Health Centre" in s["name"]), None)
    if hc_sec:
        health = _parse_numbered(hc_sec["text"])

    schools_near = _parse_directory(doc, "schools near")
    colleges_near = _parse_directory(doc, "colleges near")

    about_text = None
    overview_text = None
    for s in sections:
        if s["name"].startswith("About ") and about_text is None:
            about_text = s["text"]
        if s["name"].lower().startswith("overview of ") and overview_text is None:
            overview_text = s["text"]

    # administration fields from about text
    admin = {}
    at = about_text or ""
    def grab(pattern, key, conv=int):
        m = re.search(pattern, at, re.I | re.S)
        if m:
            val = _norm(m.group(1))
            if conv:
                try:
                    val = conv(val.replace(",", ""))
                except Exception:
                    pass
            admin[key] = val
    m = re.search(r"Revenue Block\s+([A-Za-z0-9 .'-]+?)\s+code\s+(\d+)", at, re.I)
    if m:
        admin["revenue_block"] = _norm(m.group(1))
        admin["revenue_block_code"] = m.group(2)
    m = re.search(r"Development block\s+([A-Za-z0-9 .'-]+?)\s+code\s+(\d+)", at, re.I)
    if m:
        admin["development_block"] = _norm(m.group(1))
        admin["development_block_code"] = m.group(2)
    m = re.search(r"Revenue village code\s+(\d+)", at, re.I)
    if m:
        admin["revenue_village_code"] = m.group(1)
    m = re.search(r"Gram Panchayat\s+([A-Za-z0-9 .'-]+?)(?=\s+(?:local body|Panchayat|Zilla|[0-9]+\s+wards|This|$))", at, re.I)
    if m:
        admin["gram_panchayat"] = _norm(m.group(1))
    m = re.search(r"local body code\s+(\d+)", at, re.I)
    if m:
        admin["local_body_code"] = m.group(1)
    m = re.search(r"Panchayat Samiti\s+([A-Za-z0-9 .'-]+?)(?=\s+(?:Zilla|[0-9]+\s+wards|This|$))", at, re.I)
    if m:
        admin["panchayat_samiti"] = _norm(m.group(1))
    m = re.search(r"Zilla Parishad\s+([A-Za-z0-9 .'-]+?)(?=\s+(?:[0-9]+\s+wards|This|$))", at, re.I)
    if m:
        admin["zilla_parishad"] = _norm(m.group(1))
    m = re.search(r"(\d+)\s+wards", at, re.I)
    if m:
        admin["wards"] = int(m.group(1))
    m = re.search(r"This panchayat covers\s+(.+?)(?=\.|Alalpur Pin code|Pin code is|$)", at, re.I)
    if m:
        admin["panchayat_villages_text"] = _norm(m.group(1))
    if gram_panchayat and "gram_panchayat" not in admin:
        admin["gram_panchayat"] = gram_panchayat

    # Highways / rivers / nearby / borders / reach
    highways = []
    rivers = []
    nearby_villages = []
    nearby_cities = []
    borders = []
    surrounded = None
    rail_stations = []
    road_towns = []

    def parse_name_dist(chunk, pat=None):
        items = []
        rx = pat or r"([A-Za-z0-9][A-Za-z0-9 .'&()\-/]*?)\s*,\s*([0-9]+(?:\.[0-9]+)?)\s*KM"
        for mm in re.finditer(rx, chunk):
            name = _norm(mm.group(1))
            if name:
                items.append({"name": name, "distance_km": float(mm.group(2))})
        return items

    ih = full_text.find("National Highways Reachable To")
    if ih >= 0:
        chunk = full_text[ih:ih + 700]
        ir = chunk.find("Rivers Near")
        if ir > 0:
            chunk = chunk[:ir]
        chunk = re.sub(r"^National Highways Reachable To\s+.*?\s+", "", chunk, count=1, flags=re.I)
        highways = parse_name_dist(chunk)

    ir = full_text.find("Rivers Near")
    if ir >= 0:
        chunk = full_text[ir:ir + 900]
        for stop in ["About ", "is a Village in ", "nearby Villages", "near by Cities",
                     "Correct below Info", "Demographics", "Politics"]:
            j = chunk.find(stop, 20)
            if j > 0:
                chunk = chunk[:j]
        chunk = re.sub(r"^Rivers Near\s+.*?\s+", "", chunk, count=1, flags=re.I)
        rivers = parse_name_dist(chunk)

    # nearby villages sentence: items right before "are the nearby Villages to"
    nv_idx = full_text.find("are the nearby Villages to")
    if nv_idx > 0:
        before = re.split(r"\.\s+", full_text[:nv_idx])[-1]
        for mm in re.finditer(r"([A-Za-z0-9][A-Za-z0-9 .'&()\-/]*?)\s*\(\s*([0-9]+(?:\.[0-9]+)?)\s*KM\s*\)", before):
            nm = _norm(mm.group(1)).strip(" ,")
            if nm:
                nearby_villages.append({"name": nm, "distance_km": float(mm.group(2))})

    # nearby cities sentence: comma list right before "are the near by Cities to"
    nc_idx = full_text.find("are the near by Cities to")
    if nc_idx > 0:
        before = re.split(r"\.\s+", full_text[:nc_idx])[-1]
        for part in before.split(","):
            nm = _norm(part).strip(" .")
            if nm and len(nm) < 60:
                nearby_cities.append(nm)

    m = re.search(r"is surrounded by\s+(.+?)\.", full_text, re.I)
    if m:
        surrounded = _norm(m.group(1))
        parts = re.split(r"\s*,\s*", surrounded)
        structured = []
        for p in parts:
            mm = re.match(r"(.+?)\s+towards?\s+(East|West|North|South)\b", p, re.I)
            if mm:
                structured.append({"name": _norm(mm.group(1)), "direction": mm.group(2).lower()})
        if structured:
            surrounded = structured

    m = re.search(r"This Place is in the border of the\s+(.+?)\.", full_text, re.I)
    if m:
        for part in re.split(r"\s+and\s+", m.group(1)):
            nm = re.sub(r"\s+District$", "", _norm(part), flags=re.I)
            if nm:
                borders.append(nm)
    m = re.search(r"in the Border of other district\s+([A-Za-z ]+?)\s*\.", full_text, re.I)
    if m:
        nm = _norm(m.group(1))
        if nm and nm not in borders:
            borders.append(nm)

    rail_sec = next((s for s in sections if s["name"].lower().startswith("by rail")), None)
    if rail_sec:
        t = rail_sec["text"]
        seen_rail = set()
        for mm in re.finditer(r"(?:^|[.,]\s+)([A-Z][A-Za-z0-9.'&()\-/ ]*?)\s*Railway Station(?:\s*\(near to\s+([^)]+)\))?", t):
            nm = _norm(mm.group(1)).strip(" ,") + " Railway Station"
            near = _norm(mm.group(2)) if mm.group(2) else None
            key = (nm, near)
            if key not in seen_rail:
                seen_rail.add(key)
                rail_stations.append({"name": nm, "near": near})
    road_sec = next((s for s in sections if s["name"].lower().startswith("by road")), None)
    if road_sec:
        t = road_sec["text"]
        before = re.split(r"are the nearby by towns|are the nearby towns", t)[0]
        for part in before.replace("  ", " ").split(","):
            nm = _norm(part)
            if nm and len(nm) < 60:
                road_towns.append(nm)

    # content links in the "boxinside3" link block (About/History, how to reach, tourist, ...)
    content_links = []
    for a in doc.xpath("//div[contains(@class,'boxinside3')]//a[@href]"):
        label = _norm(a.text_content())
        if not label:
            continue
        href = ids.absolute_url(base_url, a.get("href"))
        if href.startswith("javascript"):
            continue
        content_links.append({"label": label, "href": href})

    # village node + village_detail record
    attrs = {
        "site_village_id": site_village_id,
        "local_name": local_name,
        "block_name": block_name,
        "taluk_name": taluk_name_field,
        "division": division,
        "elevation_m": elevation_m,
        "std_code": std_code,
        "assembly_constituency": assembly,
        "mla": mla,
        "parliament_constituency": parliament,
        "mp": mp,
        "sarpanch": sarpanch,
        "pin_code": pin_code,
        "post_office": post_office,
        "gram_panchayat": gram_panchayat,
        "admin": admin or None,
        "languages": languages or None,
        "politics_parties": politics_parties or None,
        "highways": highways or None,
        "rivers": rivers or None,
        "nearby_villages": nearby_villages or None,
        "nearby_cities": nearby_cities or None,
        "borders": borders or None,
        "surrounded_by": surrounded,
        "rail_stations": rail_stations or None,
        "road_towns": road_towns or None,
        "content_links": content_links or None,
    }
    add_node("village", village_rid, name=village_name, parent_id=taluk_id,
             state_id=state_id, district_id=district_id, taluk_id=taluk_id,
             kind="village", canonical_url=page_url, lgd_code=lgd_code,
             attrs=attrs)

    vd_id = f"village_detail:{path}"
    extra["village_detail"] = [records.domain_record(
        "village_detail", vd_id,
        village_id=village_rid, site_village_id=site_village_id, name=village_name,
        local_name=local_name, lgd_code=lgd_code, block_name=block_name,
        taluk_name=taluk_name_field, district=district_txt, state=state_txt,
        division=division, elevation_m=elevation_m, std_code=std_code,
        assembly_constituency=assembly, mla=mla,
        parliament_constituency=parliament, mp=mp, sarpanch=sarpanch,
        pin_code=pin_code, post_office=post_office,
        gram_panchayat=gram_panchayat, admin=admin or {},
        page_label=top.get("_page_label", "village"),
        identity=identity,
        about=about_text, overview=overview_text,
        census_summary=census_summary, census=census or {},
        languages=languages, politics_parties=politics_parties,
        highways=highways, rivers=rivers, nearby_villages=nearby_villages,
        nearby_cities=nearby_cities, borders=borders, surrounded_by=surrounded,
        rail_stations=rail_stations, road_towns=road_towns,
        polling_stations=polling, health_centres=health,
        content_links=content_links, source_url=page_url,
    )]

    # polling stations / health centres / nearby institutions (listing rows + domain records)
    polling_recs = []
    for i, name in enumerate(polling, 1):
        pid = f"polling_station:{site_village_id or _slug(path)}:{i}"
        polling_recs.append(records.domain_record(
            "polling_station", pid, village_id=village_rid, ordinal=i, name=name,
            raw=name, source_url=page_url))
        lr, ld = records.listing_item(page_url, "polling_stations", i, name, None, None,
                                      {"raw": name})
        listing.append((lr, ld))
        add_edge("village", village_rid, "polling_station", pid, "has_polling_booth",
                 attrs={"name": name}, page_url=page_url, ordinal=i)
    extra["polling_station"] = polling_recs

    health_recs = []
    for i, raw in enumerate(health, 1):
        hid = f"health_centre:{site_village_id or _slug(path)}:{i}"
        nm = raw.split(",")[0].strip()
        health_recs.append(records.domain_record(
            "health_centre", hid, village_id=village_rid, ordinal=i, name=nm,
            raw=raw, source_url=page_url))
        lr, ld = records.listing_item(page_url, "health_centres", i, nm, None, None,
                                      {"raw": raw})
        listing.append((lr, ld))
    extra["health_centre"] = health_recs

    near_recs = []
    for kind, entries, section in (("school", schools_near, "schools_near"),
                                   ("college", colleges_near, "colleges_near")):
        for i, (nm, addr) in enumerate(entries, 1):
            pin = None
            post = None
            if addr:
                mp_ = re.search(r"PIN\s*-\s*(\d{6})", addr, re.I)
                if mp_:
                    pin = mp_.group(1)
                mpo = re.search(r"Post\s*-\s*(.+)$", addr, re.I)
                if mpo:
                    post = _norm(mpo.group(1))
            rid = f"nearby_institution:{site_village_id or _slug(path)}:{kind}:{i}"
            near_recs.append(records.domain_record(
                "nearby_institution", rid, village_id=village_rid, kind=kind, ordinal=i,
                name=nm, address=addr, pin=pin, post_office=post, source_url=page_url))
            lr, ld = records.listing_item(page_url, section, i, nm, None, None,
                                          {"kind": kind, "address": addr, "pin": pin,
                                           "post_office": post})
            listing.append((lr, ld))
    extra["nearby_institution"] = near_recs

    # sub-villages / linked village anchors
    seen_v = {village_rid}
    linked_idx = 0
    sub_idx = 0
    sub_sec = next((s for s in sections if s["name"].startswith("Sub Villages in ")), None)
    sub_links = set()
    if sub_sec:
        for label, href in sub_sec["links"]:
            abs_u = ids.absolute_url(base_url, href)
            if canonical_path(abs_u).startswith("/india/villages/"):
                sub_links.add((label, abs_u))
    for a in doc.xpath("//a[@href]"):
        href = ids.absolute_url(base_url, a.get("href"))
        p = canonical_path(href)
        if not p.startswith("/india/villages/"):
            continue
        cu = canonical_url(href)
        vrid = node_id("village", cu)
        if vrid in seen_v:
            continue
        seen_v.add(vrid)
        label = _norm(a.text_content())
        if not label:
            continue
        is_sub = any(abs_u == cu for _, abs_u in sub_links)
        if is_sub:
            sub_idx += 1
            rel = "sub_village"
            section = "sub_villages"
            ordinal = sub_idx
        else:
            linked_idx += 1
            rel = "linked_village"
            section = "linked_villages"
            ordinal = linked_idx
        add_edge("village", village_rid, "village", vrid, rel,
                 attrs={"name": label}, page_url=page_url, ordinal=ordinal)
        lr, ld = records.listing_item(page_url, section, ordinal, label, cu, vrid, {})
        listing.append((lr, ld))

    # POI blocks
    poi_listing, place_recs, place_listing_recs, cat_summary = _parse_poi_blocks(
        doc, village_rid, page_url, add_edge)
    listing.extend(poi_listing)

    # geo_edges for village facts
    def ord_edge(dst_type, dst_id, rel, attrs_, ordinal):
        add_edge("village", village_rid, dst_type, dst_id, rel, attrs=attrs_,
                 page_url=page_url, ordinal=ordinal)

    for i, h in enumerate(highways, 1):
        ord_edge("highway", f"highway:{_slug(h['name'])}", "nearby_highway",
                 {"name": h["name"], "distance_km": h["distance_km"]}, i)
    for i, r in enumerate(rivers, 1):
        ord_edge("river", f"river:{_slug(r['name'])}", "nearby_river",
                 {"name": r["name"], "distance_km": r["distance_km"]}, i)
    for i, v in enumerate(nearby_villages, 1):
        ord_edge("place", f"nearby_village:{_slug(v['name'])}", "nearby_village",
                 {"name": v["name"], "distance_km": v["distance_km"]}, i)
    for i, c in enumerate(nearby_cities, 1):
        ord_edge("city", f"city:{_slug(c)}", "nearby_city", {"name": c}, i)
    for i, b in enumerate(borders, 1):
        ord_edge("district", f"district:{_slug(b)}", "border_district", {"name": b}, i)
    for i, s in enumerate(rail_stations, 1):
        ord_edge("rail_station", f"station:{_slug(s['name'])}", "nearby_rail_station",
                 {"name": s["name"], "near": s["near"]}, i)
    for i, t in enumerate(road_towns, 1):
        ord_edge("city", f"city:{_slug(t)}", "road_connect", {"name": t}, i)

    # all records
    out = list(nodes.values()) + list(edges.values()) + listing
    for rows in extra.values():
        out.extend(rows)
    out.extend(place_recs)
    out.extend(place_listing_recs)

    counts = {
        "geo_node": len(nodes), "geo_edge": len(edges), "listing_item": len(listing),
        "places": len(place_recs), "place_listing": len(place_listing_recs),
        "poi_categories": len(cat_summary),
        "polling_stations": len(polling), "health_centres": len(health),
        "schools_near": len(schools_near), "colleges_near": len(colleges_near),
        "nearby_villages": len(nearby_villages), "nearby_cities": len(nearby_cities),
        "highways": len(highways), "rivers": len(rivers),
        "rail_stations": len(rail_stations), "road_towns": len(road_towns),
        "records": len(out),
    }
    return {"records": out, "counts": counts, "warnings": warnings, "status": "ok"}


parse = parse_village_detail
