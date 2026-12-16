"""Parser for onefivenine place detail pages.

URL shape: /listing.do?method=viewGGPlace&placeId=<numeric id>

The page header carries name/address/phone, the wrapper comment carries the
site category slug (e.g. ``atm``, ``movie_theater``) and map coordinates are
present in a static ``refreshMap(lat, lng, zoom)`` call.  Reviews are normally
loaded via an AJAX endpoint (/review.dont, robots-disallowed); parse them only
when they are actually present in the static HTML.
"""
from __future__ import annotations

import copy
import re
from urllib.parse import parse_qs, urlsplit

import lxml.html

from .. import ids, records

_WS_RE = re.compile(r"\s+")
_PLACE_ID_QUERY_RE = re.compile(r"[?&]placeId=(\d+)")
_PLACE_ID_FALLBACK_RE = re.compile(
    r"(?:productId|prodId1)\s*(?:=|==)\s*['\"]?(\d+)"
)
_PLACE_ID_JS_RE = re.compile(r"productId=(\d+)")
_CATEGORY_COMMENT_RE = re.compile(
    r'<div\s+[^>]*class="wrapper"[^>]*>[ \t]*<!--[ \t]*([A-Za-z0-9_]+)[ \t]*-->'
)
_LATLNG_RE = re.compile(
    r"refreshMap\s*\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)"
)
_DISTANCE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*KM\s+distance\b", re.I)
_RATING_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:/\s*5|out\s+of\s+5)", re.I)
_SKIP_LINE_RE = re.compile(r"^(?:details|cash\s*status|phone\s*:?)$", re.I)

_EXCLUDED_TAGS = {"nav", "header", "footer", "aside"}
_EXCLUDED_CLASS_RE = re.compile(
    r"(?:^|\s)(?:menu|submenu|nav|header|footer|sidebar|ad|ads|advert|"
    r"adsbygoogle|bcrumb|breadcrumb|mobilenodispaly|mobileonlydispaly)(?:\s|$)",
    re.I,
)


def _norm(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").replace("\xa0", " ")).strip()


def _is_excluded(el) -> bool:
    if el.tag in _EXCLUDED_TAGS:
        return True
    classes = el.get("class") or ""
    if _EXCLUDED_CLASS_RE.search(classes):
        return True
    el_id = (el.get("id") or "").lower()
    return el_id in {"referextdiv", "postreviewtd", "postreviewlinktd"}


def _in_excluded(el) -> bool:
    return _is_excluded(el) or any(_is_excluded(a) for a in el.iterancestors())


def _detail_page_url(url: str) -> str:
    parts = urlsplit(url or "")
    path = parts.path or "/listing.do"
    query = parts.query
    return f"{ids.BASE}{path}" + (f"?{query}" if query else "")


def _extract_place_id(url: str, html_text: str) -> str | None:
    query = urlsplit(url or "").query
    vals = parse_qs(query).get("placeId")
    if vals and vals[0].strip():
        m = re.search(r"\d+", vals[0])
        if m:
            return m.group(0)
    m = _PLACE_ID_QUERY_RE.search(url or "")
    if m:
        return m.group(1)
    m = _PLACE_ID_FALLBACK_RE.search(html_text or "")
    if m:
        return m.group(1)
    m = _PLACE_ID_JS_RE.search(html_text or "")
    if m:
        return m.group(1)
    return None


def _extract_category(html_text: str) -> tuple[str | None, str | None]:
    m = _CATEGORY_COMMENT_RE.search(html_text or "")
    if m:
        return m.group(1), "wrapper_comment"
    return None, None


def _row_lines(item) -> list[str]:
    node = copy.deepcopy(item)
    for br in node.xpath(".//br"):
        br.tail = "\n" + (br.tail or "")
    lines = []
    for raw_line in node.text_content().split("\n"):
        line = _norm(raw_line)
        if line:
            lines.append(line)
    return lines


def _parse_header(item, fallback_name: str | None) -> dict:
    h2 = item.xpath(".//h2")
    heading = _norm(h2[0].text_content()) if h2 else None
    name = heading or fallback_name
    lines = _row_lines(item)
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
        "heading": heading,
        "name": name,
        "address": address,
        "phone": phone,
        "distance_km": distance_km,
        "raw_text": _norm(item.text_content()),
    }


def _parse_breadcrumb(doc) -> dict:
    out = {"state": None, "district": None, "taluk": None, "village": None}
    anchors = doc.xpath('//div[contains(@class, "bcrumb")]//a')
    if not anchors:
        anchors = doc.xpath('//div[contains(@class, "breadcrumb")]//a')

    for a in anchors:
        href = (a.get("href") or "").strip()
        label = _norm(a.text_content()) or None
        if "displayCountry" in href or not label:
            continue
        if "/india/villag/state/" in href:
            out["state"] = label
            continue
        if "/india/villag/" in href:
            cp = ids.canonical_path(ids.absolute_url(ids.BASE, href))
            rest = cp[len("/india/villag/"):].strip("/").split("/")
            if len(rest) == 1:
                out["district"] = label
            elif len(rest) >= 2:
                out["taluk"] = label
            continue
        if "/india/villages/" in href or "clickLink(" in href:
            out["village"] = label
    return out


def _main_content_item(doc):
    candidates = []
    for item in doc.xpath(
        '//div[contains(concat(" ", normalize-space(@class), " "), " list_item ")]'
    ):
        if _in_excluded(item):
            continue
        if any(a.tag in {"form", "dialog"} for a in item.iterancestors()):
            continue
        candidates.append(item)
    if not candidates:
        return None
    # Prefer the item inside the content table background block.
    for item in candidates:
        if any(
            "tablegraybackground" in (a.get("class") or "")
            for a in item.iterancestors()
        ):
            return item
    return candidates[0]


def _page_name(doc, content_item) -> str | None:
    title = doc.xpath("//title")
    if title:
        text = _norm(title[0].text_content())
        if text:
            return text
    for h1 in doc.xpath("//h1"):
        if _in_excluded(h1):
            continue
        text = _norm(h1.text_content())
        if text:
            return text
    if content_item is not None:
        h2 = content_item.xpath(".//h2")
        if h2:
            text = _norm(h2[0].text_content())
            if text:
                return text
    return None


def _parse_latlng(html_text: str) -> tuple[float | None, float | None]:
    m = _LATLNG_RE.search(html_text or "")
    if not m:
        return None, None
    try:
        return float(m.group(1)), float(m.group(2))
    except ValueError:
        return None, None


def _extract_reviews(doc) -> list[dict]:
    roots = doc.xpath('//*[@id="reviewId"]')
    if not roots:
        roots = doc.xpath(
            '//*[contains(concat(" ", normalize-space(@class), " "), " reviews ")]'
        )
    if not roots:
        return []

    candidates = []
    review_class_re = re.compile(
        r"(?:^|\s)(?:review|review_item|reviewitem|review-block|"
        r"user_review|comment_item)(?:\s|$)",
        re.I,
    )
    for root in roots:
        for el in root.xpath(".//*"):
            if el.tag in {"script", "style", "form", "textarea", "input"}:
                continue
            classes = el.get("class") or ""
            if review_class_re.search(classes):
                candidates.append(el)
    if not candidates:
        # Static children of #reviewId are treated as reviews only when they
        # actually carry text (the live page loads an empty container).
        for root in roots:
            for child in root:
                if child.tag in {"script", "style", "form", "textarea", "input"}:
                    continue
                if _norm(child.text_content()):
                    candidates.append(child)

    # Keep outermost candidates only to avoid double counting nested markup.
    selected = []
    seen = set()
    for el in candidates:
        if id(el) in seen:
            continue
        if any(
            anc in candidates for anc in el.iterancestors()
        ):
            continue
        seen.add(id(el))
        selected.append(el)

    reviews = []
    for el in selected:
        text = _norm(el.text_content())
        if not text:
            continue
        rating = None
        author = None
        created_at = None
        rating_nodes = el.xpath(
            './/*[contains(@class, "rating") or contains(@class, "star")]'
        )
        if rating_nodes:
            rtext = _norm(rating_nodes[0].text_content())
            rm = re.search(r"\d+(?:\.\d+)?", rtext)
            if rm:
                try:
                    rating = float(rm.group(0))
                except ValueError:
                    rating = None
        if rating is None:
            rm = _RATING_RE.search(text)
            if rm:
                try:
                    rating = float(rm.group(1))
                except ValueError:
                    rating = None
        author_nodes = el.xpath(
            './/*[contains(@class, "author") or contains(@class, "user") '
            'or contains(@class, "name")]'
        )
        if author_nodes:
            author = _norm(author_nodes[0].text_content()) or None
        date_nodes = el.xpath(
            './/*[contains(@class, "date") or contains(@class, "time")]'
        )
        if date_nodes:
            created_at = _norm(date_nodes[0].text_content()) or None

        # Prefer the main text node (<p>/body) when available.
        text_nodes = el.xpath('.//p|.//*[contains(@class, "text")]')
        if text_nodes:
            body = _norm(text_nodes[0].text_content())
            if body:
                text = body

        reviews.append({
            "rating": rating,
            "text": text,
            "author": author,
            "created_at": created_at,
        })
    return reviews


def _content_listing_items(doc, detail_url: str, place_id: str | None,
                           main_item, main_name: str | None) -> list[dict]:
    items = []
    for item in doc.xpath(
        '//div[contains(concat(" ", normalize-space(@class), " "), " list_item ")]'
    ):
        if _in_excluded(item):
            continue
        if any(a.tag in {"form", "dialog"} for a in item.iterancestors()):
            continue
        if main_item is not None and item is not main_item:
            # Only keep clearly content-located items; the detail fixture has a
            # single main place item inside the content table block.
            if not any(
                "tablegraybackground" in (a.get("class") or "")
                or "wrapperscontainer" in (a.get("class") or "")
                for a in item.iterancestors()
            ):
                continue
        h2 = item.xpath(".//h2")
        label = _norm(h2[0].text_content()) if h2 else ""
        if not label:
            lines = _row_lines(item)
            label = lines[0] if lines else ""
        if not label:
            continue

        href = None
        resolved = None
        for a in item.xpath(".//a[@href]"):
            raw_href = (a.get("href") or "").strip()
            if not raw_href or raw_href.lower().startswith(("javascript:", "#")):
                continue
            if "viewGGPlace" in raw_href or _PLACE_ID_QUERY_RE.search(raw_href):
                m = _PLACE_ID_QUERY_RE.search(raw_href)
                if m:
                    href = ids.absolute_url(detail_url, raw_href)
                    resolved = f"place:{m.group(1)}"
                    break

        parsed = _parse_header(item, label)
        is_main = (
            main_item is not None and item is main_item
        ) or (main_name is not None and label == main_name)
        if is_main and href is None:
            href = detail_url
            if place_id:
                resolved = f"place:{place_id}"

        items.append({
            "label": label,
            "href": href,
            "resolved_id": resolved,
            "raw": {
                "main_place": bool(is_main),
                "address": parsed["address"],
                "phone": parsed["phone"],
                "distance_km": parsed["distance_km"],
            },
        })
    return items


def parse_place_detail(html_text: str, url: str) -> dict:
    """Parse a place detail page.

    Returns {"records": [(rid, data), ...], "counts": {...},
    "warnings": [...], "status": "ok"}.
    """
    warnings: list[str] = []
    counts = {
        "records": 0,
        "places": 0,
        "reviews": 0,
        "listing_items": 0,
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

    # Keep a copy of raw HTML for comment/category and script extraction before
    # dropping scripts.
    raw_html = html_text
    for el in doc.xpath("//script|//noscript"):
        el.drop_tree()
    for el in doc.xpath("//style"):
        el.drop_tree()

    detail_url = _detail_page_url(url)
    place_id = _extract_place_id(url, raw_html)
    if not place_id:
        warnings.append("placeId not found in URL or page")
    elif not urlsplit(url or "").query:
        warnings.append("placeId not found in URL query; fallback used")

    content_item = _main_content_item(doc)
    name = _page_name(doc, content_item)
    if name is None:
        warnings.append("place name not found")

    header = _parse_header(content_item, name) if content_item is not None else {
        "heading": None,
        "name": name,
        "address": None,
        "phone": None,
        "distance_km": None,
        "raw_text": None,
    }
    address = header["address"]
    phone = header["phone"]
    if address is None and not content_item:
        warnings.append("address not found (no content item)")

    category, category_source = _extract_category(raw_html)
    if category is None:
        warnings.append("category not inferable")

    lat, lng = _parse_latlng(raw_html)
    breadcrumb = _parse_breadcrumb(doc)
    reviews = _extract_reviews(doc)

    attrs = {
        "breadcrumb": breadcrumb,
        "lat": lat,
        "lng": lng,
        "reviews": reviews,
        "category_source": category_source,
        "raw_fields": {
            "title": name,
            "heading": header.get("heading"),
            "content_text": header.get("raw_text"),
            "distance_km": header.get("distance_km"),
        },
    }

    place_rows: list[tuple[str, dict]] = []
    review_rows: list[tuple[str, dict]] = []
    listing_rows: list[tuple[str, dict]] = []

    if place_id:
        rid = f"place:{place_id}"
        place_rows.append(records.domain_record(
            "place",
            rid,
            place_id=place_id,
            name=name,
            address=address,
            phone=phone,
            category=category,
            detail_url=detail_url,
            attrs=attrs,
            source_url=detail_url,
        ))

        for ordinal, rev in enumerate(reviews):
            review_rid = f"review:place:{place_id}:{ordinal}"
            review_rows.append(records.domain_record(
                "review",
                review_rid,
                entity_type="place",
                entity_id=rid,
                rating=rev.get("rating"),
                text=rev.get("text"),
                author=rev.get("author"),
                created_at=rev.get("created_at"),
                source_url=detail_url,
                ordinal=ordinal,
            ))

    content_items = _content_listing_items(
        doc, detail_url, place_id, content_item, name
    )
    for ordinal, item in enumerate(content_items):
        listing_rows.append(records.listing_item(
            detail_url,
            "place_detail",
            ordinal,
            item["label"],
            item["href"],
            item["resolved_id"],
            raw=item["raw"],
        ))

    all_records = place_rows + review_rows + listing_rows
    counts["places"] = len(place_rows)
    counts["reviews"] = len(review_rows)
    counts["listing_items"] = len(listing_rows)
    counts["records"] = len(all_records)

    return {
        "records": all_records,
        "counts": counts,
        "warnings": warnings,
        "status": "ok",
    }
