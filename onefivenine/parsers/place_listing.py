"""Parser for onefivenine town/category place listing pages.

URL shape: /india/Listing/Town/<category>/<district>/<town>

The site caps these listings at 20 items and has no pagination.  Rows become
``place_listing`` domain rows, first-seen ``place`` stubs (deduped by placeId)
and ``listing_item`` rows for the page content.
"""
from __future__ import annotations

import copy
import re
from urllib.parse import urlsplit

import lxml.html

from .. import ids, records

_WS_RE = re.compile(r"\s+")
_PLACE_ID_RE = re.compile(r"[?&]placeId=(\d+)")
_TOWN_PATH_RE = re.compile(
    r"/india/Listing/Town/([^/]+)/([^/]+)/([^/]+)", re.I
)
_DISTANCE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*KM\s+distance\b", re.I)
_HEADING_RE = re.compile(r"^(.*?)\s+in\s+(.+?)$", re.I)

_EXCLUDED_TAGS = {"nav", "header", "footer", "aside"}
_EXCLUDED_CLASS_RE = re.compile(
    r"(?:^|\s)(?:menu|submenu|nav|header|footer|sidebar|ad|ads|advert|"
    r"adsbygoogle|bcrumb|breadcrumb)(?:\s|$)",
    re.I,
)
_SKIP_LINE_RE = re.compile(
    r"^(?:details|cash\s*status|phone\s*:?)$", re.I
)


def _norm(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").replace("\xa0", " ")).strip()


def _is_excluded(el) -> bool:
    if el.tag in _EXCLUDED_TAGS:
        return True
    classes = el.get("class") or ""
    return bool(_EXCLUDED_CLASS_RE.search(classes))


def _parse_breadcrumb(doc, page_url: str) -> dict:
    out = {
        "state": None,
        "district": None,
        "town": None,
        "state_href": None,
        "district_href": None,
        "town_href": None,
    }
    anchors = doc.xpath('//div[contains(@class, "bcrumb")]//a')
    if not anchors:
        anchors = doc.xpath('//div[contains(@class, "breadcrumb")]//a')

    for a in anchors:
        href = (a.get("href") or "").strip()
        name = _norm(a.text_content()) or None
        if not href or "displayCountry" in href:
            continue
        if "/india/villag/state/" in href:
            out["state"] = name
            out["state_href"] = ids.absolute_url(page_url or ids.BASE, href)
            continue
        if "/india/villag/" not in href:
            continue
        abs_url = ids.absolute_url(page_url or ids.BASE, href)
        cp = ids.canonical_path(abs_url)
        rest = cp[len("/india/villag/"):].strip("/").split("/")
        if len(rest) == 1 and rest[0]:
            out["district"] = name
            out["district_href"] = abs_url
        elif len(rest) >= 2 and rest[0] and rest[1]:
            out["town"] = name
            out["town_href"] = abs_url
    return out


def _category_from_url(url: str) -> tuple[str | None, dict]:
    path = urlsplit(url or "").path
    m = _TOWN_PATH_RE.search(path)
    if not m:
        return None, {}
    return m.group(1).lower(), {
        "district": m.group(2),
        "town": m.group(3),
    }


def _category_from_heading(doc) -> str | None:
    for el in doc.xpath("//h1|//h2|//h3"):
        text = _norm(el.text_content())
        if not text:
            continue
        m = _HEADING_RE.match(text)
        if m:
            heading = _norm(m.group(1)).lower()
            return re.sub(r"[^a-z0-9]+", "_", heading).strip("_") or None
    return None


def _row_lines(item) -> list[str]:
    """Split a .list_item into normalized visible lines at <br> boundaries."""
    node = copy.deepcopy(item)
    for br in node.xpath(".//br"):
        br.tail = "\n" + (br.tail or "")
    lines = []
    for raw_line in node.text_content().split("\n"):
        line = _norm(raw_line)
        if line:
            lines.append(line)
    return lines


def _parse_row(item) -> dict:
    h2 = item.xpath(".//h2")
    name = _norm(h2[0].text_content()) if h2 else None
    if not name:
        h2 = item.xpath(".//h3")
        name = _norm(h2[0].text_content()) if h2 else None

    lines = _row_lines(item)
    if not name and lines:
        name = lines[0]
    if name and lines and lines[0] == name:
        lines = lines[1:]

    address_parts: list[str] = []
    phone = None
    distance_km = None
    after_phone = False

    for line in lines:
        low = line.lower()
        dm = _DISTANCE_RE.search(line)
        if dm:
            try:
                distance_km = float(dm.group(1))
            except ValueError:
                distance_km = None
            continue
        if low.startswith("phone:"):
            after_phone = True
            rest = line[len("phone:"):].strip()
            if rest and not _DISTANCE_RE.search(rest):
                phone = rest
            continue
        if _SKIP_LINE_RE.match(line):
            if low.startswith("phone"):
                after_phone = True
            continue
        if after_phone:
            if phone is None:
                phone = line
        else:
            address_parts.append(line)

    address = _norm(" ".join(address_parts)) or None
    return {
        "name": name,
        "address": address,
        "phone": phone,
        "distance_km": distance_km,
    }


def _find_detail_anchor(item):
    for a in item.xpath(".//a[@href]"):
        href = (a.get("href") or "").strip()
        if not href:
            continue
        if "viewGGPlace" in href or _PLACE_ID_RE.search(href):
            m = _PLACE_ID_RE.search(href)
            if m:
                return a, href, m.group(1)
    return None, None, None


def _content_rows(doc):
    rows = []
    for row in doc.xpath(
        '//div[contains(concat(" ", normalize-space(@class), " "), " list_row ")]'
    ):
        if _is_excluded(row) or any(_is_excluded(a) for a in row.iterancestors()):
            continue
        items = row.xpath(
            './/div[contains(concat(" ", normalize-space(@class), " "), " list_item ")]'
        )
        if not items:
            continue
        rows.append((row, items[0]))
    return rows


def parse_place_listing(html_text: str, url: str) -> dict:
    """Parse a town/category place listing page.

    Returns {"records": [(rid, data), ...], "counts": {...},
    "warnings": [...], "status": "ok"}.
    """
    warnings: list[str] = []
    counts = {
        "rows": 0,
        "records": 0,
        "place_listings": 0,
        "places": 0,
        "listing_items": 0,
        "duplicates": 0,
    }

    if not html_text or not html_text.strip():
        warnings.append("empty html")
        return {
            "records": [],
            "counts": counts,
            "warnings": warnings,
            "status": "ok",
        }

    try:
        doc = lxml.html.fromstring(html_text)
    except Exception as exc:  # malformed HTML
        warnings.append(f"html parse error: {exc}")
        return {
            "records": [],
            "counts": counts,
            "warnings": warnings,
            "status": "ok",
        }

    for el in doc.xpath("//script|//style|//noscript"):
        el.drop_tree()

    page_url = ids.canonical_url(url) if url else ""
    page_path = ids.canonical_path(url) if url else "/"
    category, url_parts = _category_from_url(url)
    heading_category = _category_from_heading(doc)
    if category is None:
        category = heading_category
        if category:
            warnings.append(
                f"category not found in URL; using heading category {category!r}"
            )
        else:
            category = "unknown"
            warnings.append("category not identified; using 'unknown'")

    bc = _parse_breadcrumb(doc, page_url or url)
    district = bc.get("district") or url_parts.get("district")
    town = bc.get("town") or url_parts.get("town")
    state = bc.get("state")

    rows = _content_rows(doc)
    counts["rows"] = len(rows)
    if not rows:
        warnings.append("no listing rows found")

    listing_rows: list[tuple[str, dict]] = []
    place_rows: list[tuple[str, dict]] = []
    item_rows: list[tuple[str, dict]] = []
    seen_places: set[str] = set()

    for ordinal, (row, item) in enumerate(rows):
        parsed = _parse_row(item)
        anchor, href, place_id = _find_detail_anchor(item)
        name = parsed["name"]
        address = parsed["address"]
        phone = parsed["phone"]
        distance_km = parsed["distance_km"]

        if not name and not place_id:
            warnings.append(f"row {ordinal}: empty listing row skipped")
            continue

        detail_url = None
        if href:
            detail_url = ids.absolute_url(page_url or url or ids.BASE, href)
        if not place_id:
            warnings.append(f"row {ordinal}: missing placeId ({name or 'unknown'})")
        if not name:
            warnings.append(f"row {ordinal}: missing name (place {place_id})")

        flat_row_text = _norm(item.text_content())
        base_raw = {
            "detail_url": detail_url,
            "row_text": flat_row_text,
        }

        rid = f"place_listing:{page_path}:{ordinal}"
        listing_rows.append(records.domain_record(
            "place_listing",
            rid,
            page_url=page_url,
            category=category,
            ordinal=ordinal,
            place_id=place_id,
            name=name,
            address=address,
            phone=phone,
            distance_km=distance_km,
            raw=base_raw,
        ))

        if place_id:
            if place_id in seen_places:
                warnings.append(f"row {ordinal}: duplicate placeId: {place_id}")
                counts["duplicates"] += 1
            else:
                seen_places.add(place_id)
                place_rows.append(records.domain_record(
                    "place",
                    f"place:{place_id}",
                    place_id=place_id,
                    name=name,
                    address=address,
                    phone=phone,
                    category=category,
                    town=town,
                    district=district,
                    state=state,
                    source_url=page_url,
                ))

        item_rows.append(records.listing_item(
            page_url,
            f"listing:{category}",
            ordinal,
            name or "",
            detail_url,
            f"place:{place_id}" if place_id else None,
            raw={
                "place_id": place_id,
                "address": address,
                "phone": phone,
                "distance_km": distance_km,
            },
        ))

    all_records = listing_rows + place_rows + item_rows
    counts["place_listings"] = len(listing_rows)
    counts["places"] = len(place_rows)
    counts["listing_items"] = len(item_rows)
    counts["records"] = len(all_records)

    return {
        "records": all_records,
        "counts": counts,
        "warnings": warnings,
        "status": "ok",
    }
