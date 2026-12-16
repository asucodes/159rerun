"""Parser for onefivenine mandal/district school and college list pages."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

import lxml.html

from .. import ids, records

_WS_RE = re.compile(r"\s+")
_PIN_RE = re.compile(r"\bPin\s*[-:\u2013\u2014]?\s*(\d{6})\b", re.I)
_POST_RE = re.compile(r"\bPost\s*-\s*(.+?)(?=\s*(?:[,.;]|$))", re.I)
_DETAIL_ANCHOR_RE = re.compile(
    r"(?:/india/(?:school|college)/|_(?:School|College)\.html(?:[?#].*)?$)",
    re.I,
)
_EMPTY_MSG_RE = re.compile(r"\bno\s+(?:schools?|colleges?)\s+added\b", re.I)

_EXCLUDED_TAGS = {"nav", "header", "footer", "aside"}
_EXCLUDED_CLASS_RE = re.compile(
    r"(?:^|\s)(?:menu|submenu|nav|header|footer|sidebar|ad|ads|advert|"
    r"adsbygoogle|bcrumb|breadcrumb)(?:\s|$)",
    re.I,
)


def _norm(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").replace("\xa0", " ")).strip()


def _is_excluded(el) -> bool:
    if el.tag in _EXCLUDED_TAGS:
        return True
    classes = el.get("class") or ""
    return bool(_EXCLUDED_CLASS_RE.search(classes))


def _detect_kind(url: str, doc) -> tuple[str, list[str]]:
    warnings: list[str] = []
    path = urlsplit(url or "").path.lower()

    from_url = None
    if "college" in path:
        from_url = "college"
    elif "school" in path:
        from_url = "school"

    headings = " ".join(
        _norm(el.text_content()).lower()
        for el in doc.xpath("//h1|//h2|//h3|//h5")
    )
    from_heading = None
    if re.search(r"\bcolleges?\b", headings):
        from_heading = "college"
    elif re.search(r"\bschools?\b", headings):
        from_heading = "school"

    if from_url and from_heading and from_url != from_heading:
        warnings.append(
            f"kind mismatch: url suggests {from_url}, heading suggests "
            f"{from_heading}; using {from_url}"
        )
    kind = from_url or from_heading
    if kind is None:
        warnings.append("could not determine school vs college; defaulting to school")
        kind = "school"
    return kind, warnings


def _parse_breadcrumb(doc, page_url: str) -> dict:
    out = {"state": None, "district": None, "taluk": None}
    anchors = doc.xpath('//div[contains(@class, "bcrumb")]//a')
    if not anchors:
        anchors = doc.xpath('//div[contains(@class, "breadcrumb")]//a')

    for a in anchors:
        href = (a.get("href") or "").strip()
        name = _norm(a.text_content()) or None
        if not href or "displayCountry" in href:
            continue
        if "/india/villag/state/" in href:
            out["state"] = {"name": name, "href": ids.absolute_url(page_url, href)}
            continue
        if "/india/villag/" not in href:
            continue
        abs_url = ids.absolute_url(page_url, href)
        cp = ids.canonical_path(abs_url)
        rest = cp[len("/india/villag/"):].strip("/").split("/")
        if len(rest) == 1 and rest[0]:
            out["district"] = {"name": name, "href": abs_url, "path": cp}
        elif len(rest) >= 2 and rest[0] and rest[1]:
            out["taluk"] = {"name": name, "href": abs_url, "path": cp}
    return out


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
        item = items[0] if items else row
        anchors = [
            a for a in item.xpath(".//a[@href]")
            if _DETAIL_ANCHOR_RE.search((a.get("href") or "").strip())
        ]
        if not anchors:
            continue
        rows.append((row, item, anchors))
    return rows


def _pick_anchor(anchors, kind: str):
    suffix = "school" if kind == "school" else "college"
    heading_anchors = [a for a in anchors if a.xpath("ancestor::h2")]
    for pool in (heading_anchors, anchors):
        for a in pool:
            href = (a.get("href") or "").lower()
            if f"/india/{suffix}/" in href or f"_{suffix}.html" in href:
                return a
    return anchors[0] if anchors else None


def _parse_hierarchy(text: str | None) -> tuple[str | None, str | None, str | None]:
    if not text:
        return None, None, None
    segs = [s.strip() for s in text.split("/")]
    segs = [s for s in segs if s]
    state = segs[0] if len(segs) >= 1 else None
    district = segs[1] if len(segs) >= 2 else None
    village = "/".join(segs[2:]) if len(segs) >= 3 else None
    return state, district, village


def parse_school_list(html_text: str, url: str) -> dict:
    """Parse a mandal/district school or college list page.

    Returns {"records": [(rid, data), ...], "counts": {...}, "warnings": [...]}.
    Records are school/college domain rows, taluk -> institution geo_edges and
    listing_item rows for the content listing only.
    """
    warnings: list[str] = []
    counts = {
        "rows": 0,
        "records": 0,
        "schools": 0,
        "colleges": 0,
        "edges": 0,
        "listing_items": 0,
        "duplicates": 0,
    }

    if not html_text or not html_text.strip():
        warnings.append("empty html")
        return {"records": [], "counts": counts, "warnings": warnings}

    try:
        doc = lxml.html.fromstring(html_text)
    except Exception as exc:  # malformed HTML
        warnings.append(f"html parse error: {exc}")
        return {"records": [], "counts": counts, "warnings": warnings}

    for el in doc.xpath("//script|//style|//noscript"):
        el.drop_tree()

    kind, kind_warnings = _detect_kind(url, doc)
    warnings.extend(kind_warnings)
    section = "schools" if kind == "school" else "colleges"
    page_url = ids.canonical_url(url) if url else ""
    bc = _parse_breadcrumb(doc, page_url or url)

    rows = _content_rows(doc)
    counts["rows"] = len(rows)

    if not rows:
        page_text = _norm(doc.text_content())
        if not _EMPTY_MSG_RE.search(page_text):
            warnings.append("no institution rows found")
        return {"records": [], "counts": counts, "warnings": warnings}

    domain_rows: list[tuple[str, dict]] = []
    edge_rows: list[tuple[str, dict]] = []
    listing_rows: list[tuple[str, dict]] = []
    seen_ids: set[str] = set()

    taluk = bc.get("taluk")
    if not taluk:
        warnings.append("taluk not identified; geo_edge skipped")

    for ordinal, (_row, item, anchors) in enumerate(rows):
        anchor = _pick_anchor(anchors, kind)
        if anchor is None:
            warnings.append(f"row {ordinal}: missing detail anchor")
            continue

        href = (anchor.get("href") or "").strip()
        detail_url = ids.absolute_url(url, href)
        rid = ids.school_id(detail_url) if kind == "school" else ids.college_id(detail_url)

        name = _norm(anchor.text_content()) or None
        if name is None:
            warnings.append(f"row {ordinal}: missing name ({rid})")

        chunks = [_norm(t) for t in item.itertext()]
        chunks = [c for c in chunks if c]
        hierarchy_text = None
        for c in chunks:
            if c == name:
                continue
            if "/" in c and not _PIN_RE.search(c) and not _POST_RE.search(c):
                hierarchy_text = c
                break

        row_text = _norm(item.text_content())
        pin_match = _PIN_RE.search(row_text)
        pin = pin_match.group(1) if pin_match else None
        post_match = _POST_RE.search(row_text)
        post_office = _norm(post_match.group(1)) if post_match else None

        rest = [c for c in chunks if c != name and c != hierarchy_text]
        address = _norm(" ".join(rest)) or None
        if address is None:
            address = None

        state, district, village = _parse_hierarchy(hierarchy_text)
        if state is None and bc.get("state"):
            state = bc["state"]["name"]
        if district is None and bc.get("district"):
            district = bc["district"]["name"]
        taluk_name = taluk["name"] if taluk else None

        if rid in seen_ids:
            warnings.append(f"duplicate id: {rid}")
            counts["duplicates"] += 1
        else:
            seen_ids.add(rid)
            domain_rows.append(records.domain_record(
                kind,
                rid,
                name=name,
                state=state,
                district=district,
                taluk=taluk_name,
                village=village,
                pin=pin,
                post_office=post_office,
                address=address,
                url=detail_url,
                page_url=page_url,
            ))
            if taluk:
                taluk_node_id = ids.node_id("taluk", taluk["href"])
                rel = "has_school" if kind == "school" else "has_college"
                edge_rows.append(records.edge(
                    "taluk",
                    taluk_node_id,
                    kind,
                    rid,
                    rel,
                    page_url=page_url,
                    ordinal=ordinal,
                ))

        listing_rows.append(records.listing_item(
            page_url,
            section,
            ordinal,
            name or "",
            detail_url,
            rid,
            raw={
                "kind": kind,
                "pin": pin,
                "post_office": post_office,
            },
        ))

    counts["records"] = len(domain_rows)
    if kind == "school":
        counts["schools"] = len(domain_rows)
    else:
        counts["colleges"] = len(domain_rows)
    counts["edges"] = len(edge_rows)
    counts["listing_items"] = len(listing_rows)

    return {
        "records": domain_rows + edge_rows + listing_rows,
        "counts": counts,
        "warnings": warnings,
    }
