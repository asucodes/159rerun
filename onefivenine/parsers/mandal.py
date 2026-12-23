"""Tier-1 taluk/mandal hub page parser.

Page: /india/villag/<District>/<Taluk> (final URL after redirects).
Yields: state/district/taluk nodes, village/locality nodes by kind, pin and
bank cross-edges, nearby edges, listing_item rows for every content entry, and
taluk attributes (demographics, languages, about, politics).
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
    """Document-order sections: each heading starts a section; captures text
    in element tails and HTML comment tails (the site stores content there)."""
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
                # comment: visible content often sits in its tail
                if ch.tail and cur is not None:
                    cur["parts"].append(ch.tail)

    for bad in doc.xpath("//script|//style|//noscript"):
        bad.drop_tree()
    walk(doc)
    if cur is not None:
        sections.append(cur)
    for s in sections:
        s["text"] = _norm(" ".join(s["parts"]))
    return sections


def _first_section(sections, pred):
    for s in sections:
        if pred(s["name"]):
            return s
    return None


def _breadcrumb(doc, base_url):
    state_url = district_url = None
    anchors = doc.xpath("//div[contains(@class,'bcrumb_item_arr')]//a[@href]")
    if not anchors:
        anchors = doc.xpath("//a[@href]")[:200]
    for a in anchors:
        href = ids.absolute_url(base_url, a.get("href"))
        path = canonical_path(href)
        if path.startswith("/india/villag/state/"):
            state_url = state_url or canonical_url(href)
        elif re.match(r"^/india/villag/[^/]+$", path) and path != "/india/villag/state":
            district_url = district_url or canonical_url(href)
    return state_url, district_url


def _balanced_pin_entries(text):
    """Parse '689126 ( Ala (Alappuzha) ) ,' items with nested parentheses."""
    out = []
    i = 0
    while i < len(text):
        m = re.search(r"(\d{6})\s*\(", text[i:])
        if not m:
            break
        start = i + m.end()
        depth = 1
        j = start
        while j < len(text) and depth:
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
            j += 1
        if depth:
            break
        pin = m.group(1)
        place = _norm(text[start:j - 1])
        out.append((pin, place))
        i = j
    return out


def _parse_directory(doc, kind_lower, kind, base_url):
    """Actual colleges/schools list sections: <h3>..</h3><b>Name</b><br>
    <div class=list_item>Address : <i>...</i></div>."""
    entries = []
    for h in doc.xpath("//h3"):
        t = _norm(h.text_content())
        if not t.lower().startswith(kind_lower + " in "):
            continue
        parent = h.getparent()
        if parent is None:
            continue
        kids = [c for c in parent if _is_el(c)]
        if h not in kids:
            continue
        idx = kids.index(h)
        has_b = any(c.tag == "b" for c in kids[idx + 1:])
        if not has_b:
            continue  # POI category heading (no direct <b> entries)
        pending = None
        for c in kids[idx + 1:]:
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


def _parse_blocks(doc, start_pred, section_key):
    """Registered companies / LLPs: blocks with <b>name</b><br><span>cat</span><br>addr."""
    entries = []
    for h in doc.xpath("//h3"):
        t = _norm(h.text_content())
        if not start_pred(t):
            continue
        parent = h.getparent()
        if parent is None:
            continue
        kids = [c for c in parent if _is_el(c)]
        if h not in kids:
            continue
        for c in kids[kids.index(h) + 1:]:
            if c.tag in HEAD_TAGS:
                break
            b = c.xpath(".//b")
            if not b:
                continue
            name = _norm(b[0].text_content())
            if not name:
                continue
            spans = c.xpath(".//span")
            category = _norm(spans[0].text_content()) if spans else None
            full = _norm(c.text_content())
            tail = full
            if tail.startswith(name):
                tail = tail[len(name):].strip(" :")
            if category and tail.startswith(category):
                tail = tail[len(category):].strip(" :")
            entries.append((name, category, tail or None))
    return entries


def _parse_poi_rows(doc, taluk_id, page_url, add_edge):
    """All div.list_row entries (POIs/hotels nearby) grouped by preceding h3."""
    rows = []
    state = {"cat": None, "ord": {}}

    def walk(el):
        if not _is_el(el):
            return
        tag = el.tag.lower()
        if tag in SKIP_TAGS:
            return
        if tag == "h3":
            t = _norm(el.text_content())
            if t:
                state["cat"] = t
        if tag == "div" and "list_row" in (el.get("class") or ""):
            h2 = el.xpath(".//h2")
            name = _norm(h2[0].text_content()) if h2 else _norm(el.text_content())
            if name:
                cat = state["cat"] or "poi"
                state["ord"][cat] = state["ord"].get(cat, 0) + 1
                ordinal = state["ord"][cat]
                a = el.xpath(".//a[@href]")
                href = None
                place_id = None
                for x in a:
                    h = ids.absolute_url(page_url, x.get("href"))
                    if "viewGGPlace" in h or "listing.do" in h:
                        href = h
                        q = parse_qs(urlsplit(h).query)
                        place_id = (q.get("placeId") or [None])[0]
                        break
                link_texts = {_norm(x.text_content()) for x in a}
                text = _norm(el.text_content())
                if text.startswith(name):
                    text = text[len(name):].strip()
                for lt in link_texts:
                    if lt and text.endswith(lt):
                        text = text[: -len(lt)].strip()
                address = text or None
                section_key = "poi:" + re.sub(r"\s+in\s+.*$", "", cat).strip()
                if cat.lower().startswith("hotels near by"):
                    section_key = "hotels_nearby"
                rows.append((section_key, ordinal, name, href, place_id, address, cat))
        for ch in el:
            walk(ch)

    walk(doc)
    out = []
    for section_key, ordinal, name, href, place_id, address, cat in rows:
        raw = {"category": cat, "address": address}
        if place_id:
            raw["place_id"] = place_id
        rid, data = records.listing_item(page_url, section_key, ordinal, name, href, None, raw)
        out.append((rid, data))
        if place_id:
            add_edge("taluk", taluk_id, "poi", f"poi:{place_id}", "has_poi",
                     attrs={"category": cat, "name": name, "address": address},
                     page_url=page_url, ordinal=ordinal)
    return out


def _parse_nearby(all_text, taluk_id, page_url, add_edge):
    markers = [
        ("Near By Cities", "cities"),
        ("Near By Taluks", "taluks"),
        ("Near By Air Ports", "airports"),
        ("Near By Districts", "districts"),
        ("Near By RailWay Station", "rail_stations"),
        ("Near By Bus Station", "bus_stations"),
    ]
    positions = []
    for label, key in markers:
        i = all_text.find(label)
        if i >= 0:
            positions.append((i, label, key))
    positions.sort()
    out = {}
    for n, (pos, label, key) in enumerate(positions):
        start = pos + len(label)
        end = positions[n + 1][0] if n + 1 < len(positions) else min(len(all_text), start + 800)
        chunk = all_text[start:end]
        items = []
        for m in re.finditer(r"([A-Za-z][A-Za-z0-9 .'&()\-/]*?)\s+(\d+(?:\.\d+)?)\s*KM\s+near", chunk):
            name = _norm(m.group(1))
            dist = float(m.group(2))
            if not name or name.lower().startswith("near by"):
                continue
            items.append({"name": name, "distance_km": dist})
            dst_type = {
                "cities": "city", "taluks": "taluk", "airports": "airport",
                "districts": "district", "rail_stations": "rail_station",
                "bus_stations": "bus_station",
            }[key]
            add_edge("taluk", taluk_id, dst_type, f"{dst_type}:{_slug(name)}",
                     f"nearby_{key}", attrs={"name": name, "distance_km": dist},
                     page_url=page_url)
        out[key] = items[:30]
    return out



# SVG map on mandal pages (2026 layout): class "<role> t-<level>" on each path.
MAP_KINDS = {
    ("seg", "village"): "village",
    ("focus", "mandal"): "mandal",
    ("ctx", "mandal"): "neighbour_mandal",
    ("outer", "district"): "district_outline",
    ("outer", "state"): "state_outline",
}


def _parse_map(doc, page_url):
    """One map_shape record per drawn shape, with its label position if any.

    Coordinates stay in the SVG's own viewBox: the map is a projection of real
    boundaries, so they need fitting to geography before use as lat/lng."""
    svg = next(iter(doc.xpath("//svg[contains(concat(' ', @class, ' '), ' smap ')]")), None)
    if svg is None:
        return []
    viewbox = svg.get("viewBox") or svg.get("viewbox")

    def link_of(el):
        for anc in el.iterancestors():
            if anc.tag == "a":
                href = anc.get("href") or anc.get("xlink:href")
                if href:
                    title = anc.find("title")
                    name = _norm(title.text_content()) if title is not None else None
                    return canonical_url(absolute_url(page_url, href)), name
            if anc is svg:
                break
        return None, None

    labels = {}
    for t in svg.iter("text"):
        cls = (t.get("class") or "").split()
        if cls and cls[0] in ("seg-label", "ctx-label"):
            target, _ = link_of(t)
            key = target or _norm(t.text_content())
            try:
                labels.setdefault(key, (float(t.get("x")), float(t.get("y")), _norm(t.text_content())))
            except (TypeError, ValueError):
                pass
    out = []
    seen = set()
    for n, pth in enumerate(svg.iter("path")):
        cls = (pth.get("class") or "").split()
        if len(cls) < 2 or not cls[1].startswith("t-"):
            continue
        kind = MAP_KINDS.get((cls[0], cls[1][2:]))
        if kind is None:
            continue
        target, name = link_of(pth)
        if kind == "mandal":
            target = canonical_url(page_url)
        lab = labels.get(target) or (None, None, None)
        if name:
            name = re.sub(r"\s+(village|mandal|tehsil|taluk|block)$", "", name, flags=re.I)
        name = name or lab[2]
        key = target or f"{kind}#{n}"
        rid = f"map_shape:{canonical_path(page_url)}:{kind}:{key}"
        if rid in seen:
            rid = f"{rid}#{n}"
        seen.add(rid)
        out.append(records.domain_record(
            "map_shape", rid, page_url=canonical_url(page_url), kind=kind, target_url=target,
            name=name, path=pth.get("d"), label_x=lab[0], label_y=lab[1], viewbox=viewbox))
    return out

@register("mandal")
def parse_mandal(html_text: str, url: str) -> dict:
    doc = html.document_fromstring(html_text)
    warnings = []
    counts = {}
    nodes = {}
    edges = {}
    listing = []

    def add_node(node_type, rid, **kw):
        if rid in nodes:
            d = nodes[rid][1]
            if kw.get("kind") and d.get("kind") and d.get("kind") != kw["kind"]:
                kinds = d.setdefault("attrs", {}).setdefault("kinds", [d["kind"]])
                if kw["kind"] not in kinds:
                    kinds.append(kw["kind"])
            for k, v in kw.items():
                if k == "attrs" and v:
                    d.setdefault("attrs", {}).update(v)
                elif v is not None and (k not in d or d[k] is None):
                    d[k] = v
            return
        nodes[rid] = records.node(node_type, rid, **kw)

    def add_edge(src_type, src_id, dst_type, dst_id, rel, **kw):
        rid, data = records.edge(src_type, src_id, dst_type, dst_id, rel, **kw)
        if rid not in edges:
            edges[rid] = (rid, data)
        return rid

    # canonical final URL
    base_url = url
    path = canonical_path(url)
    page_url = canonical_url(url)

    # breadcrumb
    state_url, district_url = _breadcrumb(doc, base_url)
    if not state_url or not district_url:
        warnings.append("incomplete breadcrumb (state/district link missing)")
    state_name = district_name = None
    if state_url:
        state_id = node_id("state", state_url)
        # name from breadcrumb anchor
        for a in doc.xpath("//a[@href]"):
            if canonical_path(ids.absolute_url(base_url, a.get("href"))) == canonical_path(state_url):
                state_name = _norm(a.text_content()) or state_name
                break
        add_node("state", state_id, name=state_name or canonical_path(state_url).rsplit("/", 1)[-1],
                 canonical_url=state_url)
    else:
        state_id = None
    if district_url:
        district_id = node_id("district", district_url)
        for a in doc.xpath("//a[@href]"):
            if canonical_path(ids.absolute_url(base_url, a.get("href"))) == canonical_path(district_url):
                district_name = _norm(a.text_content()) or district_name
                break
        add_node("district", district_id, name=district_name or canonical_path(district_url).rsplit("/", 1)[-1],
                 parent_id=state_id, state_id=state_id, canonical_url=district_url)
    else:
        district_id = None

    sections = _flatten_sections(doc)
    sec_by_name = {}
    for s in sections:
        sec_by_name.setdefault(s["name"], s)

    # taluk name / admin unit
    listing_heading = None
    for s in sections:
        if s["name"].startswith("List Of Villages in "):
            listing_heading = s["name"][len("List Of Villages in "):].strip()
            break
    taluk_name = listing_heading
    if not taluk_name:
        title = _norm(doc.xpath("string(//title)"))
        taluk_name = title.split("|")[0].replace(" Taluk", "").replace(" Mandal", "").replace(" Block", "").strip()
    about_sec = _first_section(sections, lambda n: n.startswith("About "))
    about_text = about_sec["text"] if about_sec else None
    admin_unit = "Taluk"
    if about_text:
        m = re.search(r"\bis a\s+(Taluk|Mandal|Block)\b", about_text)
        if m:
            admin_unit = m.group(1)

    taluk_id = node_id("taluk", page_url)

    # demographics
    demographics = {}
    demo_sec = _first_section(sections, lambda n: n.startswith("Demographics of "))
    if demo_sec:
        t = demo_sec["text"]
        m = re.search(r"Total population of .*? is ([\d,]+) living in ([\d,]+) Houses, Spread across total (\d+) villages and (\d+) panchayats", t)
        if m:
            demographics.update({
                "total_population": int(m.group(1).replace(",", "")),
                "houses": int(m.group(2).replace(",", "")),
                "villages_count": int(m.group(3)),
                "panchayats_count": int(m.group(4)),
            })
        m = re.search(r"Males are ([\d,]+) and Females are ([\d,]+)", t)
        if m:
            demographics.update({"males": int(m.group(1).replace(",", "")), "females": int(m.group(2).replace(",", ""))})
        m = re.search(r"Total ([\d,]+) persons lives in town and ([\d,]+) lives in Rural", t)
        if m:
            demographics.update({"urban_population": int(m.group(1).replace(",", "")), "rural_population": int(m.group(2).replace(",", ""))})
        if demo_sec["text"] and not demographics:
            warnings.append("demographics section present but not parsed")

    # languages
    languages = []
    lang_sec = _first_section(sections, lambda n: n.startswith("Languages spoken in "))
    if lang_sec:
        t = re.sub(r"Census 2011.*$", "", lang_sec["text"]).strip()
        for part in t.split(","):
            m = re.match(r"\s*(.+?)\s+([0-9]+(?:\.[0-9]+)?)%", part)
            if m:
                languages.append({"language": _norm(m.group(1)), "pct": float(m.group(2))})

    # politics
    politics = {}
    pol_sec = _first_section(sections, lambda n: n.startswith("Politics in "))
    if pol_sec:
        t = pol_sec["text"]
        m = re.search(r"comes under\s+([^,]+?)\s+assembly constituency", t)
        if m:
            politics["assembly_constituency"] = _norm(m.group(1))
        m = re.search(r"current sitting MLA is\s+(.+?)\s+contested and won from\s+(.+?)\s+party", t)
        if m:
            politics["mla"] = _norm(m.group(1))
            politics["mla_party"] = _norm(m.group(2))
        m = re.search(r"comes under\s+([^,]+?)\s+parliament constituency", t)
        if m:
            politics["parliament_constituency"] = _norm(m.group(1))
        m = re.search(r"current sitting MP is\s+(.+?)(?=\s+contested|\s+[A-Z][A-Za-z]+\s+(?:Taluk|Mandal|Block)|\s*$)", t)
        if m:
            politics["mp"] = _norm(m.group(1))

    # nearby edges / attrs
    all_text = _norm(doc.text_content())
    nearby = _parse_nearby(all_text, taluk_id, page_url, add_edge)

    taluk_attrs = {
        "admin_unit": admin_unit,
        "site_mandal_id": (doc.xpath("string(//input[@name='mandalId']/@value)") or None),
        "about": about_text,
        "demographics": demographics or None,
        "languages": languages or None,
        "politics": politics or None,
        "nearby": nearby or None,
        "stated_section_links": len([x for x in sections if x["links"]]),
    }
    add_node("taluk", taluk_id, name=taluk_name, parent_id=district_id,
             state_id=state_id, district_id=district_id, kind=admin_unit.lower(),
             canonical_url=page_url, attrs=taluk_attrs)

    # village / locality sections
    village_sections = [
        ("Official villages", "official_village", "villages.official"),
        ("Other villages", "other_village", "villages.other"),
        ("Hamlets", "hamlet", "villages.hamlets"),
        ("Localities and places", "locality", "villages.localities"),
    ]
    for sec_name, kind, section_key in village_sections:
        counts[f"village_links_{kind}"] = 0
        sec = sec_by_name.get(sec_name)
        if not sec:
            continue
        ordn = 0
        for label, href in sec["links"]:
            abs_url = ids.absolute_url(base_url, href)
            apath = canonical_path(abs_url)
            if not apath.startswith("/india/villages/"):
                continue
            ordn += 1
            rid = node_id("village", abs_url)
            add_node("village", rid, name=label, parent_id=taluk_id, state_id=state_id,
                     district_id=district_id, taluk_id=taluk_id, kind=kind,
                     canonical_url=canonical_url(abs_url),
                     attrs={"section": sec_name})
            lr, ld = records.listing_item(page_url, section_key, ordn, label,
                                          canonical_url(abs_url), rid, {"kind": kind, "section": sec_name})
            listing.append((lr, ld))
        counts[f"village_links_{kind}"] = ordn
    if not any(counts.get(f"village_links_{k}", 0) for _, k, _ in village_sections):
        warnings.append("no village/locality links parsed")

    # pin codes
    pin_sec = _first_section(sections, lambda n: n.startswith("Pin codes of "))
    pin_count = 0
    if pin_sec:
        for pin, place in _balanced_pin_entries(pin_sec["text"]):
            pin_count += 1
            dst = ids.pin_id(pin)
            add_edge("taluk", taluk_id, "pin", dst, "has_pin", attrs={"place": place},
                     page_url=page_url, ordinal=pin_count)
            lr, ld = records.listing_item(page_url, "pin_codes", pin_count,
                                          f"{pin} ({place})" if place else pin, None, dst,
                                          {"pin": pin, "place": place})
            listing.append((lr, ld))
    counts["pin_codes"] = pin_count

    # banks section (directory, not POI)
    bank_sec = _first_section(sections, lambda n: n.startswith("Banks in "))
    bank_count = 0
    if bank_sec:
        t = bank_sec["text"]
        pat = re.compile(r"(?P<name>.+?)\s*\(\s*Ifsc Code\s*:\s*(?P<ifsc>[A-Za-z0-9]+)\s*,\s*micrCode\s*:\s*(?P<micr>[0-9]*)\s*\)")
        for m in pat.finditer(t):
            name = _norm(m.group("name"))
            ifsc = m.group("ifsc").upper()
            micr = m.group("micr") or None
            bank_count += 1
            if not IFSC_RE.match(ifsc):
                warnings.append(f"malformed IFSC in bank row: {ifsc!r}")
            dst = ids.bank_id(ifsc)
            add_edge("taluk", taluk_id, "bank", dst, "has_bank",
                     attrs={"branch_name": name, "micr": micr}, page_url=page_url, ordinal=bank_count)
            lr, ld = records.listing_item(page_url, "banks", bank_count, name, None, dst,
                                          {"ifsc": ifsc, "micr": micr})
            listing.append((lr, ld))
        if bank_count == 0 and "Ifsc" not in t:
            # section may be empty on some taluks
            pass
    counts["banks"] = bank_count

    # actual colleges / schools directory sections
    for kind_lower, kind, section_key in (
        ("colleges", "college", "colleges_directory"),
        ("schools", "school", "schools_directory"),
    ):
        entries = _parse_directory(doc, kind_lower, kind, base_url)
        for ordn, (name, addr) in enumerate(entries, 1):
            lr, ld = records.listing_item(page_url, section_key, ordn, name, None, None,
                                          {"address": addr, "kind": kind})
            listing.append((lr, ld))
        counts[f"{kind_lower}_listed"] = len(entries)

    # POI / nearby-hotel list rows
    poi_rows = _parse_poi_rows(doc, taluk_id, page_url, add_edge)
    listing.extend(poi_rows)
    counts["poi_rows"] = len(poi_rows)

    # registered companies and LLPs
    companies = _parse_blocks(doc, lambda t: t.startswith("Registered Companies"), "companies")
    for ordn, (name, cat, addr) in enumerate(companies, 1):
        lr, ld = records.listing_item(page_url, "companies", ordn, name, None, None,
                                      {"category": cat, "address": addr})
        listing.append((lr, ld))
    counts["companies"] = len(companies)
    llps = _parse_blocks(doc, lambda t: t == "LLPs and foreign companies", "llps")
    for ordn, (name, cat, addr) in enumerate(llps, 1):
        lr, ld = records.listing_item(page_url, "llps", ordn, name, None, None,
                                      {"category": cat, "address": addr})
        listing.append((lr, ld))
    counts["llps"] = len(llps)

    # tourist place links
    seen_tour = set()
    for a in doc.xpath("//a[@href]"):
        href = ids.absolute_url(base_url, a.get("href"))
        if "/india/Travel/Place/" not in canonical_path(href):
            continue
        label = _norm(a.text_content())
        if not label:
            continue
        cu = canonical_url(href)
        if cu in seen_tour:
            continue
        seen_tour.add(cu)
        ordinal = len(seen_tour)
        dst = node_id("travel_place", cu)
        add_edge("taluk", taluk_id, "travel_place", dst, "nearby_tourist_place",
                 attrs={"name": label}, page_url=page_url, ordinal=ordinal)
        lr, ld = records.listing_item(page_url, "tourist_places", ordinal, label, cu, dst, {})
        listing.append((lr, ld))
    counts["tourist_places"] = len(seen_tour)

    shapes = _parse_map(doc, page_url)
    counts["map_shapes"] = len(shapes)
    counts["map_village_shapes"] = sum(1 for _, d in shapes if d["kind"] == "village")

    # assemble records: nodes, edges, listing rows, map shapes
    out_records = list(nodes.values()) + list(edges.values()) + listing + shapes
    counts["geo_node"] = len(nodes)
    counts["geo_edge"] = len(edges)
    counts["listing_item"] = len(listing)
    counts["records"] = len(out_records)
    return {"records": out_records, "counts": counts, "warnings": warnings}


parse = parse_mandal
