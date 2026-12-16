"""Parser for onefivenine bus route pages.

Page shape: /india/BusRouteStage/bus_<operator>_<id>_Route.htm

The route hero gives route number, endpoints, operator, city, distance and a
stated stop count. Stops are ``div.br-stop`` rows in route order, each with a
stage id and (when present) a link to the stage page. "Other ... routes
between ..." is a content section of alternative route links.
"""
from __future__ import annotations

import re

from lxml import html as lxml_html

from .. import ids, records


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", value).strip()
    return text or None


def _int_or_none(text: str | None) -> int | None:
    if not text:
        return None
    m = re.search(r"\d+", text)
    return int(m.group(0)) if m else None


def _float_or_int(text: str | None):
    if not text:
        return None
    m = re.search(r"\d+(?:\.\d+)?", text)
    if not m:
        return None
    value = float(m.group(0))
    return int(value) if value.is_integer() else value


def _has_class(node, cls: str) -> bool:
    classes = (node.get("class") or "").split()
    return cls in classes


def _first(nodes):
    return nodes[0] if nodes else None


def _xpath_text(node, expr: str) -> str | None:
    if node is None:
        return None
    value = node.xpath(expr)
    if isinstance(value, list):
        value = "".join(
            v if isinstance(v, str) else (v.text_content() if v is not None else "")
            for v in value
        )
    return _clean(value if isinstance(value, str) else str(value))


def parse_bus_route(html_text: str, url: str) -> dict:
    """Parse a bus route page into bus_route, bus_stop, and listing records."""
    page_url = ids.canonical_url(url)
    route_id = ids.bus_route_id(url)
    warnings: list[str] = []

    if html_text and html_text.strip():
        doc = lxml_html.fromstring(html_text)
    else:
        doc = lxml_html.fromstring("<html><body></body></html>")
    for bad in doc.xpath("//script|//style|//noscript"):
        bad.drop_tree()

    hero = _first(
        doc.xpath(
            "//*[contains(concat(' ', normalize-space(@class), ' '), ' br-hero ')]"
        )
    )
    hero_badge = _first(
        hero.xpath(".//*[contains(@class, 'br-hero-badge')]")
        if hero is not None
        else []
    )
    hero_title = _first(
        hero.xpath(".//*[contains(@class, 'br-hero-title')]")
        if hero is not None
        else []
    )

    selected_option = _xpath_text(
        doc, "string(//select[@id='routeId']/option[@selected])"
    )

    # Route number: hero badge, then selected route picker option, then title.
    route_no = _clean(hero_badge.text_content()) if hero_badge is not None else None
    if not route_no and selected_option:
        route_no = _clean(selected_option.split("|", 1)[0])
    if not route_no:
        title_text = _xpath_text(doc, "string(//title)")
        if title_text:
            m = re.match(r"([^\s]+)\s+bus route", title_text)
            if m:
                route_no = _clean(m.group(1))

    # Endpoints: h1 hero title split on the arrow; fallback to selected option.
    from_stage = None
    to_stage = None
    if hero_title is not None:
        title_text = _clean(hero_title.text_content())
        if title_text:
            parts = re.split(r"\s*(?:→|->)\s*", title_text, maxsplit=1)
            if len(parts) == 2:
                from_stage = _clean(parts[0])
                to_stage = _clean(parts[1])
    if (not from_stage or not to_stage) and selected_option and "|" in selected_option:
        label = _clean(selected_option.split("|", 1)[1]) or ""
        if " to " in label:
            a, b = label.split(" to ", 1)
            from_stage = from_stage or _clean(a)
            to_stage = to_stage or _clean(b)
    if not from_stage or not to_stage:
        title_text = _xpath_text(doc, "string(//title)")
        if title_text and "|" in title_text:
            label = _clean(title_text.split("|", 1)[1]) or ""
            if " to " in label:
                a, b = label.split(" to ", 1)
                from_stage = from_stage or _clean(a)
                to_stage = to_stage or _clean(b)

    # City and operator from the city line, e.g. "Coimbatore local TNSTC buses".
    city = None
    operator = None
    city_line = _xpath_text(
        doc, "string(//*[contains(@class, 'br-city-line')])"
    )
    if city_line:
        m = re.match(r"(.+?)\s+local\s+(.+?)\s+buses?$", city_line, re.I)
        if m:
            city = _clean(m.group(1))
            operator = _clean(m.group(2))

    # Hero chips: operator, city, distance, stated stop count (order varies).
    distance_km = None
    stated_stops = None
    other_chips: list[str] = []
    if hero is not None:
        for chip in hero.xpath(".//*[contains(@class, 'br-chip')]"):
            text = _clean(chip.text_content())
            if not text:
                continue
            m = re.fullmatch(r"([\d.]+)\s*km", text, re.I)
            if m:
                distance_km = _float_or_int(m.group(1))
                continue
            m = re.fullmatch(r"(\d+)\s+stops?", text, re.I)
            if m:
                stated_stops = int(m.group(1))
                continue
            other_chips.append(text)
    if city is None and other_chips:
        # In the chip layout operator comes before city.
        if operator is not None:
            city = other_chips[0]
        elif len(other_chips) >= 2:
            operator, city = other_chips[0], other_chips[1]
        else:
            city = other_chips[0]
    elif operator is None:
        remaining = [c for c in other_chips if c != city]
        if remaining:
            operator = remaining[0]

    # Intro sentence fallbacks and stated stage count.
    intro = _xpath_text(doc, "string(//*[contains(@class, 'br-intro')])")
    intro_stated_stops = None
    if intro:
        m = re.search(r"stops at\s+(\d+)\s+stages?", intro, re.I)
        if m:
            intro_stated_stops = int(m.group(1))
        if route_no is None:
            m = re.search(r"Bus no\.\s*([^\s]+)", intro, re.I)
            if m:
                route_no = _clean(m.group(1))
        if operator is None:
            m = re.search(r"operated by\s+(.+?)\s+between", intro, re.I)
            if m:
                operator = _clean(m.group(1))
        if not from_stage or not to_stage:
            m = re.search(r"between\s+(.+?)\s+and\s+(.+?)\s+in\s+", intro, re.I)
            if m:
                from_stage = from_stage or _clean(m.group(1))
                to_stage = to_stage or _clean(m.group(2))
        if city is None:
            m = re.search(r"\bin\s+([^.]+?)\.", intro)
            if m:
                city = _clean(m.group(1))
    if stated_stops is None:
        stated_stops = intro_stated_stops
    elif intro_stated_stops is not None and intro_stated_stops != stated_stops:
        warnings.append(
            f"hero stated stops {stated_stops} != intro stages {intro_stated_stops}"
        )

    # Stops in page order.
    stop_records: list[tuple[str, dict]] = []
    stop_nodes = doc.xpath(
        "//*[contains(concat(' ', normalize-space(@class), ' '), ' br-stop ')]"
    )
    for position, stop in enumerate(stop_nodes, start=1):
        seq = _int_or_none(_xpath_text(stop, "string(.//*[contains(@class, 'br-stop-num')])"))
        if seq is None or seq != position:
            seq = position
        title_link = _first(
            stop.xpath(".//a[contains(@class, 'br-stop-title')]")
        )
        name = _clean(title_link.text_content()) if title_link is not None else None
        if not name:
            name = _xpath_text(stop, "string(.//*[contains(@class, 'br-stop-body')])")
        href = title_link.get("href") if title_link is not None else None
        stage_url = ids.absolute_url(url, href) if href else None

        stage_id = _clean(stop.get("data-stage-id"))
        if not stage_id and stage_url:
            m = re.search(r"bus_([A-Za-z0-9]+)_(\d+)_Stage\.htm", stage_url)
            if m:
                stage_id = m.group(2)
        if not stage_id and stage_url:
            m = re.search(r"_(\d+)_Stage\.htm", stage_url)
            if m:
                stage_id = m.group(1)

        role = _xpath_text(stop, "string(.//*[contains(@class, 'br-stop-role')])")
        if role:
            role = role.lower()
        elif _has_class(stop, "is-start"):
            role = "start"
        elif _has_class(stop, "is-end"):
            role = "end"

        stop_rid = f"{route_id}:stop:{seq}"
        stop_records.append(
            records.domain_record(
                "bus_stop",
                stop_rid,
                route_id=route_id,
                seq=seq,
                name=name,
                stage_id=stage_id,
                stage_url=stage_url,
                role=role,
            )
        )

    # Other routes content section (skip route picker/nav/ads/footer).
    other_records: list[tuple[str, dict]] = []
    edge_records: list[tuple[str, dict]] = []
    other_section_heading = _xpath_text(
        doc,
        "string(//h3[contains(translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'routes between')])",
    )
    alt_anchors = doc.xpath(
        "//*[contains(concat(' ', normalize-space(@class), ' '), ' br-alts ')]"
        "//a[contains(concat(' ', normalize-space(@class), ' '), ' br-pill ')]"
    )
    for ordinal, anchor in enumerate(alt_anchors, start=1):
        label = _clean(anchor.text_content())
        href = anchor.get("href")
        abs_href = ids.absolute_url(url, href) if href else None
        resolved = ids.bus_route_id(abs_href) if abs_href else None
        if abs_href or label:
            other_records.append(
                records.listing_item(
                    page_url,
                    "other_routes",
                    ordinal,
                    label or "",
                    abs_href,
                    resolved,
                    raw={"heading": other_section_heading} if other_section_heading else {},
                )
            )
        if resolved:
            edge_records.append(
                records.edge(
                    "bus_route",
                    route_id,
                    "bus_route",
                    resolved,
                    "other_route",
                    attrs={"label": label, "heading": other_section_heading},
                    page_url=page_url,
                    ordinal=ordinal,
                )
            )

    # Validate and collect warnings (never fail the parse for missing fields).
    if route_no is None:
        warnings.append("missing route number")
    if from_stage is None or to_stage is None:
        warnings.append("missing route endpoints")
    if city is None:
        warnings.append("missing city")
    if operator is None:
        warnings.append("missing operator")
    if not stop_records:
        warnings.append("no stops parsed")
    if stated_stops is not None and stated_stops != len(stop_records):
        warnings.append(
            f"stated stop count {stated_stops} != parsed stops {len(stop_records)}"
        )

    route_name = (
        f"{from_stage} to {to_stage}" if from_stage and to_stage else None
    )
    route_record = records.domain_record(
        "bus_route",
        route_id,
        route_no=route_no,
        route_name=route_name,
        from_stage=from_stage,
        to_stage=to_stage,
        city=city,
        operator=operator,
        distance_km=distance_km,
        stated_stops=stated_stops,
        source_url=page_url,
    )

    all_records = [route_record, *stop_records, *other_records, *edge_records]
    counts = {
        "bus_route": 1,
        "bus_stop": len(stop_records),
        "listing_item": len(other_records),
        "geo_edge": len(edge_records),
        "records": len(all_records),
    }
    return {"records": all_records, "counts": counts, "warnings": warnings}
