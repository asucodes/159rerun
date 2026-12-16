"""Tier-1 hierarchy parsers: census district, state page, district page.

Pure functions taking (html_text, url) and returning
{"records": [(rid, data), ...], "counts": {...}, "warnings": [...]}.
"""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import unquote

import lxml.html

from .. import ids, records


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _clean(value) -> str:
    if value is None:
        return ""
    return re.sub(r"[\s\u00a0]+", " ", str(value)).strip()


def _document(html_text: str):
    if not html_text or not html_text.strip():
        return None
    try:
        return lxml.html.document_fromstring(html_text)
    except (lxml.etree.ParserError, ValueError):
        return None


def _strip_chrome(root) -> None:
    """Remove scripts/styles/ads/map widgets; never touches content tables/lists."""
    xp = (
        ".//script|.//style|.//noscript|.//iframe|.//ins"
        "|.//*[contains(@class,'smap-box')]"
        "|.//*[contains(@class,'adsbygoogle')]"
    )
    for el in root.xpath(xp):
        if el.getparent() is not None:
            el.drop_tree()


def _content_root(html_text: str):
    doc = _document(html_text)
    if doc is None:
        return None
    found = doc.xpath('//div[@class="wrapperscontainer"]')
    if found:
        root = found[0]
        _strip_chrome(root)
        return root
    root = doc.find("body")
    if root is None:
        root = doc
    for el in root.xpath(
        ".//script|.//style|.//noscript|.//iframe|.//ins|.//svg|.//nav"
        "|.//header|.//footer|.//aside"
        "|.//*[contains(@class,'sitefooter')]"
        "|.//*[contains(@class,'headerwidth')]"
        "|.//*[contains(@class,'smap-box')]"
    ):
        if el.getparent() is not None:
            el.drop_tree()
    return root


def _number_parts(raw):
    """Return (int_or_None, is_bad) from a census-like numeric cell.

    -1 / -1.0 are onefivenine census blanks and become None (flagged bad).
    Blank cells are missing (None, not bad).
    """
    s = _clean(raw).replace(",", "")
    if not s or s in {"-", "--", "NA", "N/A", "null", "None"}:
        return None, False
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", s):
        return None, True
    num = float(s)
    if num == -1 or num == -1.0:
        return None, True
    if not num.is_integer():
        return None, True
    return int(num), False


def _to_int(raw):
    value, _bad = _number_parts(raw)
    return value


def _to_float(raw):
    s = _clean(raw).replace(",", "")
    if not s:
        return None
    m = re.fullmatch(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    num = float(s)
    if num == -1.0:
        return None
    return num


def _first_int(raw):
    m = re.search(r"-?\d[\d,]*", _clean(raw))
    if not m:
        return None
    s = m.group(0).replace(",", "")
    try:
        num = int(s)
    except ValueError:
        return None
    return None if num == -1 else num


def _first_float(raw):
    m = re.search(r"-?\d+(?:\.\d+)?", _clean(raw))
    if not m:
        return None
    num = float(m.group(0))
    return None if num == -1.0 else num


def _search(pattern: str, text: str, flags=re.I):
    return re.search(pattern, text or "", flags)


def _group_int(match, group: int = 1):
    if not match:
        return None
    raw = match.group(group)
    if raw is None:
        return None
    raw = raw.replace(",", "").strip()
    try:
        num = int(float(raw))
    except ValueError:
        return None
    return None if num == -1 else num


def _group_float(match, group: int = 1):
    if not match:
        return None
    raw = match.group(group)
    if raw is None:
        return None
    try:
        num = float(raw.replace(",", "").strip())
    except ValueError:
        return None
    return None if num == -1.0 else num


def _table_rows(table):
    rows = []
    for tr in table.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr"):
        cells = tr.xpath("./td|./th")
        if not cells:
            continue
        rows.append({
            "tr": tr,
            "cells": [_clean(c.text_content()) for c in cells],
            "anchors": tr.xpath(".//a[@href]"),
        })
    return rows


def _dedupe(records_out):
    seen = set()
    result = []
    for rid, data in records_out:
        if rid in seen:
            continue
        seen.add(rid)
        result.append((rid, data))
    return result


def _finish(recs, extra_counts=None, warnings=None):
    recs = _dedupe(recs)
    tables = Counter(data.get("_table") for _rid, data in recs)
    counts = {"records": len(recs)}
    for name in sorted(tables):
        counts[name] = tables[name]
    if extra_counts:
        counts.update(extra_counts)
    return {
        "records": recs,
        "counts": counts,
        "warnings": list(warnings or []),
    }


def _canonical_district_id(district_name: str) -> tuple[str, str]:
    path = "/india/villag/" + ids.clean_segment(district_name)
    url = ids.BASE + path
    return ids.node_id("district", url), url


def _canonical_state_id(state_name: str) -> tuple[str, str]:
    path = "/india/villag/state/" + ids.clean_segment(state_name)
    url = ids.BASE + path
    return ids.node_id("state", url), url


# ---------------------------------------------------------------------------
# Census district page: /india/census/district/<D>
# ---------------------------------------------------------------------------

def parse_census_district(html_text: str, url: str) -> dict:
    root = _content_root(html_text)
    warnings: list[str] = []
    recs: list[tuple[str, dict]] = []

    page_path = ids.canonical_path(url)
    page_url = ids.BASE + page_path
    if root is None:
        warnings.append("census_district: empty or unparseable HTML")
        return _finish(recs, {"census_districts": 0, "subdistricts": 0}, warnings)

    # District name from the H3 "Alappuzha District Population" or URL.
    district_name = None
    for h in root.xpath(".//h3"):
        txt = _clean(h.text_content())
        m = re.match(r"^(.+?)\s+District\s+Population$", txt, re.I)
        if m:
            district_name = _clean(m.group(1))
            break
    if not district_name:
        last = page_path.rstrip("/").split("/")[-1]
        district_name = _clean(unquote(last).replace("-", " "))
    if not district_name:
        warnings.append("census_district: could not determine district name")

    text = _clean(root.text_content())
    m_total_stated = _search(r"Total population is\s+([\d,]+)", text)
    m_rural_stated = _search(r"Rural [Pp]opulation is\s+([\d,]+)", text)
    m_urban_stated = _search(r"Urban [Pp]opulation is\s+([\d,]+)", text)
    m_state = _search(r"District is in\s+(.+?)\s+State\b", text)

    stated = {
        "total_population": _group_int(m_total_stated),
        "rural_population": _group_int(m_rural_stated),
        "urban_population": _group_int(m_urban_stated),
    }
    state_name = _clean(m_state.group(1)) if m_state else None

    # Parse the district totals table (Rural / Urban / Total x Total/Male/Female).
    table_totals = {
        "total_population": None, "total_male": None, "total_female": None,
        "rural_population": None, "rural_male": None, "rural_female": None,
        "urban_population": None, "urban_male": None, "urban_female": None,
    }
    totals_table_found = False
    subdistrict_rows = []

    for tbl in root.xpath(".//table"):
        rows = _table_rows(tbl)
        if not rows:
            continue
        header = [h.lower() for h in rows[0]["cells"]]
        joined_header = " ".join(header)

        if ("total population" in joined_header and "male" in joined_header
                and "female" in joined_header):
            pop_idx = next((i for i, h in enumerate(header) if "population" in h), 1)
            male_idx = next((i for i, h in enumerate(header) if "male" in h), 2)
            female_idx = next((i for i, h in enumerate(header) if "female" in h), 3)
            for row in rows[1:]:
                cells = row["cells"]
                if not cells:
                    continue
                label = cells[0].strip().lower()
                if label not in {"rural", "urban", "total"}:
                    continue
                totals_table_found = True
                vals = {
                    "population": cells[pop_idx] if pop_idx < len(cells) else None,
                    "male": cells[male_idx] if male_idx < len(cells) else None,
                    "female": cells[female_idx] if female_idx < len(cells) else None,
                }
                for field, raw in vals.items():
                    val, bad = _number_parts(raw)
                    key = f"{label}_{field}"
                    table_totals[key] = val
                    if bad:
                        warnings.append(
                            f"district_totals: invalid {key} value {raw!r}"
                        )
            continue

        if any("sub district" in h or "subdistrict" in h for h in header) or (
            "houses" in joined_header and "population" in joined_header
        ):
            name_idx = next(
                (i for i, h in enumerate(header)
                 if "sub district" in h or "subdistrict" in h or "name" in h),
                0,
            )
            pop_idx = next((i for i, h in enumerate(header) if "population" in h), 1)
            house_idx = next((i for i, h in enumerate(header) if "house" in h), 2)
            for idx, row in enumerate(rows[1:], start=1):
                cells = row["cells"]
                if not cells:
                    continue
                name = cells[name_idx] if name_idx < len(cells) else ""
                if not name:
                    continue
                raw_pop = cells[pop_idx] if pop_idx < len(cells) else ""
                raw_houses = cells[house_idx] if house_idx < len(cells) else ""
                pop, bad_pop = _number_parts(raw_pop)
                houses, bad_houses = _number_parts(raw_houses)
                if bad_pop:
                    warnings.append(
                        f"subdistrict_population: invalid population {raw_pop!r} for {name!r}"
                    )
                if bad_houses:
                    warnings.append(
                        f"subdistrict_population: invalid houses {raw_houses!r} for {name!r}"
                    )
                anchor_href = row["anchors"][0].get("href") if row["anchors"] else None
                subdistrict_rows.append({
                    "ordinal": idx,
                    "name": name,
                    "total_population": pop,
                    "houses": houses,
                    "href_raw": anchor_href,
                })

    # Fall back to page-stated totals for population if table omitted them.
    totals = dict(table_totals)
    for key in ("total_population", "rural_population", "urban_population"):
        if totals[key] is None and stated[key] is not None:
            totals[key] = stated[key]

    # Warnings: statement vs table, arithmetic consistency, subdistrict sum.
    for key in ("total_population", "rural_population", "urban_population"):
        stated_val = stated[key]
        table_val = table_totals[key]
        if stated_val is not None and table_val is not None and stated_val != table_val:
            warnings.append(
                f"district_totals: stated {key} {stated_val} != table {table_val}"
            )
    if (totals["total_population"] is not None
            and totals["rural_population"] is not None
            and totals["urban_population"] is not None
            and totals["rural_population"] + totals["urban_population"]
            != totals["total_population"]):
        warnings.append(
            "district_totals: rural+urban "
            f"{totals['rural_population'] + totals['urban_population']} "
            f"!= total {totals['total_population']}"
        )
    for area in ("total", "rural", "urban"):
        pop = totals.get(f"{area}_population")
        male = totals.get(f"{area}_male")
        female = totals.get(f"{area}_female")
        if pop is not None and male is not None and female is not None:
            if male + female != pop:
                warnings.append(
                    f"district_totals: {area} male+female {male + female} != population {pop}"
                )

    if not totals_table_found:
        warnings.append("district_totals: totals table not found")
    if not subdistrict_rows:
        warnings.append("subdistrict_population: subdistrict table not found or empty")

    # Crosswalk nodes (census scheme stays separate; linked by edge).
    state_id = state_url = district_id = district_url = None
    if state_name:
        state_id, state_url = _canonical_state_id(state_name)
        recs.append(records.node(
            "state", state_id, name=state_name, parent_id=None,
            state_id=state_id, canonical_url=state_url,
            attrs={"source": "census_crosswalk"},
        ))
    if district_name:
        district_id, district_url = _canonical_district_id(district_name)
        recs.append(records.node(
            "district", district_id, name=district_name,
            parent_id=state_id, state_id=state_id, district_id=district_id,
            canonical_url=district_url,
            attrs={"source": "census_crosswalk"},
        ))
        if state_id:
            recs.append(records.edge(
                "state", state_id, "district", district_id, "has_district",
                page_url=page_url, ordinal=1,
            ))

    census_district_id = ids.node_id("census_district", url)
    recs.append(records.node(
        "census_district", census_district_id, name=district_name,
        parent_id=None, state_id=None, district_id=None,
        canonical_url=page_url,
        attrs={
            "state_name": state_name,
            "district_name": district_name,
            "crosswalk_state_id": state_id,
            "crosswalk_district_id": district_id,
        },
    ))
    if district_id:
        recs.append(records.edge(
            "census_district", census_district_id, "district", district_id,
            "census_of", page_url=page_url, ordinal=1,
        ))

    totals_rid = f"district_totals:{page_path}"
    totals_fields = {
        "district_name": district_name,
        "state_name": state_name,
        "census_district_id": census_district_id,
        "node_id": census_district_id,
        **totals,
        "source_url": page_url,
    }
    recs.append(records.domain_record("district_totals", totals_rid, **totals_fields))

    for row in subdistrict_rows:
        ordinal = row["ordinal"]
        name = row["name"]
        href_raw = row["href_raw"]
        if href_raw:
            abs_url = ids.absolute_url(page_url, href_raw)
            sub_path = ids.canonical_path(abs_url)
            sub_url = ids.BASE + sub_path
            sub_id = ids.node_id("census_subdistrict", abs_url)
        else:
            sub_path = f"{page_path}/{ids.clean_segment(name)}"
            sub_url = ids.BASE + sub_path
            sub_id = f"census_subdistrict:{sub_path}"
            warnings.append(
                f"subdistrict_population: no link for subdistrict {name!r}"
            )
        recs.append(records.node(
            "census_subdistrict", sub_id, name=name,
            parent_id=census_district_id, state_id=None, district_id=None,
            canonical_url=sub_url,
            attrs={
                "district_name": district_name,
                "state_name": state_name,
                "census_district_id": census_district_id,
            },
        ))
        recs.append(records.edge(
            "census_district", census_district_id,
            "census_subdistrict", sub_id, "has_subdistrict",
            page_url=page_url, ordinal=ordinal,
        ))
        sub_rid = f"subdistrict_population:{sub_path}"
        recs.append(records.domain_record(
            "subdistrict_population", sub_rid,
            name=name,
            district_name=district_name,
            state_name=state_name,
            total_population=row["total_population"],
            houses=row["houses"],
            census_district_id=census_district_id,
            node_id=sub_id,
            source_url=sub_url,
        ))
        recs.append(records.listing_item(
            page_url, "subdistricts", ordinal, name, sub_url,
            resolved_id=sub_id,
            raw={
                "total_population": row["total_population"],
                "houses": row["houses"],
                "href_raw": href_raw,
            },
        ))

    if subdistrict_rows and totals["total_population"] is not None:
        pops = [r["total_population"] for r in subdistrict_rows
                if r["total_population"] is not None]
        if len(pops) == len(subdistrict_rows):
            pop_sum = sum(pops)
            if pop_sum != totals["total_population"]:
                warnings.append(
                    f"subdistrict_population: population sum {pop_sum} "
                    f"!= district total {totals['total_population']}"
                )

    return _finish(
        recs,
        {"census_districts": 1, "subdistricts": len(subdistrict_rows)},
        warnings,
    )


# ---------------------------------------------------------------------------
# State page: /india/villag/state/<State>
# ---------------------------------------------------------------------------

def parse_state_page(html_text: str, url: str) -> dict:
    root = _content_root(html_text)
    warnings: list[str] = []
    recs: list[tuple[str, dict]] = []

    page_path = ids.canonical_path(url)
    page_url = ids.BASE + page_path
    if root is None:
        warnings.append("state_page: empty or unparseable HTML")
        return _finish(recs, {"districts": 0}, warnings)

    # State name from the "List Of Districts in <State>" heading, fallback URL.
    state_name = None
    for h in root.xpath(".//h3|.//h2"):
        txt = _clean(h.text_content())
        m = re.match(r"^List Of Districts in\s+(.+)$", txt, re.I)
        if m:
            state_name = _clean(m.group(1))
            break
    if not state_name:
        last = page_path.rstrip("/").split("/")[-1]
        state_name = _clean(unquote(last).replace("-", " "))
    if not state_name:
        warnings.append("state_page: could not determine state name")

    state_id = ids.node_id("state", url)

    # District list container.
    containers = root.xpath('.//div[contains(@class,"state-districts")]')
    items = []
    if containers:
        items = containers[0].xpath(
            './/div[contains(@class,"villageListmenubar")]'
        )
    if not containers or not items:
        warnings.append("districts: district list section not found or empty")

    districts = []
    for item in items:
        anchors = item.xpath("./a[@href]")
        if not anchors:
            anchors = item.xpath(".//a[@href]")
        if not anchors:
            continue
        a = anchors[0]
        href_raw = a.get("href")
        abs_url = ids.absolute_url(page_url, href_raw)
        path = ids.canonical_path(abs_url)
        if not path.startswith("/india/villag/") or path.startswith("/india/villag/state/"):
            continue
        if path == page_path:
            continue
        label = _clean(a.text_content())
        if not label:
            label = _clean(unquote(path.rstrip("/").split("/")[-1]).replace("-", " "))
        node_id = ids.node_id("district", abs_url)
        canonical_href = ids.BASE + path
        capital_el = item.xpath('.//span[contains(@class,"dist-capital")]')
        is_capital = bool(capital_el)
        capital_title = _clean(capital_el[0].get("title")) if capital_el else None
        districts.append({
            "id": node_id,
            "name": label,
            "href": canonical_href,
            "href_raw": href_raw,
            "path": path,
            "is_capital": is_capital,
            "capital_title": capital_title,
        })

    capital = next((d for d in districts if d["is_capital"]), None)
    state_attrs = {}
    if capital:
        state_attrs["capital"] = capital["name"]
        state_attrs["capital_district_id"] = capital["id"]
    recs.append(records.node(
        "state", state_id, name=state_name, parent_id=None,
        state_id=state_id, canonical_url=page_url, attrs=state_attrs,
    ))

    for ordinal, d in enumerate(districts, start=1):
        dist_attrs = {}
        if d["is_capital"]:
            dist_attrs["is_capital"] = True
            if d["capital_title"]:
                dist_attrs["capital_title"] = d["capital_title"]
        recs.append(records.node(
            "district", d["id"], name=d["name"], parent_id=state_id,
            state_id=state_id, district_id=d["id"],
            canonical_url=d["href"], attrs=dist_attrs,
        ))
        recs.append(records.edge(
            "state", state_id, "district", d["id"], "has_district",
            attrs=({"is_capital": True} if d["is_capital"] else {}),
            page_url=page_url, ordinal=ordinal,
        ))
        recs.append(records.listing_item(
            page_url, "districts", ordinal, d["name"], d["href"],
            resolved_id=d["id"],
            raw={
                "href_raw": d["href_raw"],
                "is_capital": d["is_capital"],
            },
        ))

    return _finish(recs, {"districts": len(districts)}, warnings)


# ---------------------------------------------------------------------------
# District page: /india/villag/<District>
# ---------------------------------------------------------------------------

def _parse_nearby_boxes(root, canonical_page_url, district_id, canonical_district_url,
                        recs, section_counts, warnings):
    """Parse .boxinside3 widgets for nearby cities/airports/districts/stations."""
    box_map = {
        "nearcities": ("nearby_cities", "city"),
        "nearbycities": ("nearby_cities", "city"),
        "nearbyairports": ("nearby_airports", "airport"),
        "nearairports": ("nearby_airports", "airport"),
        "nearbydistricts": ("nearby_districts", "district"),
        "neardistricts": ("nearby_districts", "district"),
        "nearbyrailwaystation": ("nearby_rail_stations", "station"),
        "nearbyrailwaystations": ("nearby_rail_stations", "station"),
        "nearrailwaystation": ("nearby_rail_stations", "station"),
    }
    ordinals = Counter()

    for box in root.xpath('.//div[contains(@class,"boxinside3")]'):
        hs = box.xpath("./h2")
        if not hs:
            continue
        key = re.sub(r"[^a-z]", "", _clean(hs[0].text_content()).lower())
        mapped = box_map.get(key)
        if not mapped:
            continue
        section, kind = mapped
        for el in box.xpath(
            './/span[contains(@class,"fklink")]|.//a[contains(@class,"fklink")]'
        ):
            href_raw = _clean(el.get("title") or el.get("href") or "")
            if not href_raw:
                continue
            label = _clean(el.text_content())
            if not label:
                label = _clean(el.tail or "")
            if not label:
                continue
            distance = None
            nxt = el.getnext()
            if nxt is not None and nxt.tag == "small":
                m = _search(r"([\d.]+)\s*KM", _clean(nxt.text_content()))
                if m:
                    val = float(m.group(1))
                    distance = int(val) if val.is_integer() else val
            abs_url = ids.absolute_url(canonical_page_url, href_raw)
            path = ids.canonical_path(abs_url)
            canonical_href = ids.BASE + path
            resolved_id = None
            if kind == "city" and path.startswith("/india/city/"):
                resolved_id = ids.node_id("city", abs_url)
            elif kind == "district" and path.startswith("/india/villag/"):
                if not path.startswith("/india/villag/state/"):
                    resolved_id = ids.node_id("district", abs_url)
            elif kind == "station" and "/Rail/RailwayStation/" in path:
                resolved_id = ids.rail_station_id(abs_url)
            # airports have no geo_node type in the v1 model -> unresolved NULL
            ordinals[section] += 1
            ordinal = ordinals[section]
            recs.append(records.listing_item(
                canonical_page_url, section, ordinal, label, canonical_href,
                resolved_id=resolved_id,
                raw={"href_raw": href_raw, "distance_km": distance},
            ))
            if section == "nearby_districts":
                if (resolved_id and resolved_id != district_id
                        and path.startswith("/india/villag/")
                        and not path.startswith("/india/villag/state/")):
                    recs.append(records.edge(
                        "district", district_id, "district", resolved_id,
                        "nearby_district",
                        attrs={"distance_km": distance},
                        page_url=canonical_page_url, ordinal=ordinal,
                    ))
        section_counts[section] = ordinals[section]


def parse_district_page(html_text: str, url: str) -> dict:
    root = _content_root(html_text)
    warnings: list[str] = []
    recs: list[tuple[str, dict]] = []

    page_path = ids.canonical_path(url)
    page_url = ids.BASE + page_path
    if root is None:
        warnings.append("district_page: empty or unparseable HTML")
        return _finish(recs, {"taluks": 0, "villages": 0}, warnings)

    # District name from the header "Alappuzha District." or URL.
    district_name = None
    for el in root.xpath('.//div[contains(@class,"bodytextGreenBig1")]'):
        txt = _clean(el.text_content())
        if "district" in txt.lower():
            district_name = re.sub(r"\s*District\.?\s*$", "", txt, flags=re.I).strip()
            break
    if not district_name:
        last = page_path.rstrip("/").split("/")[-1]
        district_name = _clean(unquote(last).replace("-", " "))
    if not district_name:
        warnings.append("district_page: could not determine district name")

    # State from breadcrumb.
    state_name = None
    state_href_raw = None
    state_abs = None
    for a in root.xpath('.//div[contains(@class,"bcrumb_item_arr")]//a[@href]'):
        href = a.get("href") or ""
        if "/india/villag/state/" in href:
            state_name = _clean(a.text_content())
            state_href_raw = href
            state_abs = ids.absolute_url(page_url, href)
            break
    state_id = None
    state_url = None
    if state_abs:
        state_path = ids.canonical_path(state_abs)
        state_url = ids.BASE + state_path
        state_id = ids.node_id("state", state_abs)
    if not state_name:
        warnings.append("district_page: state breadcrumb not found")

    district_id = ids.node_id("district", url)

    # Strip content page down to parseable sections.
    district_attrs = {
        "state": state_name,
        "division": None,
        "head_quarters": None,
        "language": None,
        "area_sq_km": None,
        "population": None,
        "sex_ratio": None,
        "density_per_sq_km": None,
        "literacy_rate": None,
        "elevation_min_m": None,
        "elevation_max_m": None,
        "elevation_text": None,
        "pin_code_index": None,
        "vehicle_registration_numbers": None,
        "rto_offices": None,
        "timezone": None,
        "latitude": None,
        "longitude": None,
        "capital": None,
        "capital_direction": None,
        "distance_to_capital_km": None,
        "population_rank_in_state": None,
        "stated_districts_in_state": None,
        "stated_taluks": None,
        "stated_panchayats": None,
        "stated_villages": None,
        "census_2011_population": None,
        "census_2011_males": None,
        "census_2011_females": None,
        "census_2011_literates": None,
        "census_2011_area_sq_km": None,
        "census_2011_literacy_rate": None,
    }

    # Info box: <b>Label :</b> value <br> ...
    info = {}
    info_box = None
    for box in root.xpath('.//div[contains(@class,"boxinside2")]'):
        labels = [_clean(b.text_content()).rstrip(":").strip().lower()
                  for b in box.xpath("./b")]
        if any(lbl == "division" for lbl in labels):
            info_box = box
            break
    if info_box is not None:
        for b in info_box.xpath("./b"):
            label = _clean(b.text_content()).rstrip(":").strip().lower()
            label = re.sub(r"\s+", " ", label)
            value = _clean(b.tail or "")
            if label and label not in info:
                info[label] = value
        district_attrs["division"] = info.get("division") or None
        district_attrs["head_quarters"] = info.get("head quarters") or None
        district_attrs["language"] = info.get("language") or None
        district_attrs["area_sq_km"] = _first_int(info.get("area"))
        district_attrs["population"] = _first_int(info.get("population"))
        district_attrs["sex_ratio"] = _first_int(info.get("sex ratio"))
        district_attrs["density_per_sq_km"] = _first_int(info.get("density"))
        district_attrs["literacy_rate"] = _first_float(info.get("literacy"))
        elev_raw = info.get("elevation / altitude")
        if elev_raw:
            district_attrs["elevation_text"] = elev_raw
            m = re.search(r"(\d+)\s*-\s*(\d+)", elev_raw)
            if m:
                district_attrs["elevation_min_m"] = int(m.group(1))
                district_attrs["elevation_max_m"] = int(m.group(2))
            else:
                m = re.search(r"(\d+)", elev_raw)
                if m:
                    district_attrs["elevation_min_m"] = int(m.group(1))
        pin_index_raw = info.get("district pin code index")
        if pin_index_raw:
            district_attrs["pin_code_index"] = [
                x.strip() for x in pin_index_raw.split(",") if x.strip()
            ]
        veh_raw = info.get("vehicle registration number")
        if veh_raw:
            district_attrs["vehicle_registration_numbers"] = [
                x.strip() for x in veh_raw.split(",") if x.strip()
            ]
        rto_raw = info.get("rto office")
        if rto_raw:
            district_attrs["rto_offices"] = [
                x.strip() for x in rto_raw.split(",") if x.strip()
            ]
        district_attrs["timezone"] = info.get("time zone") or None

    # About / Geography / DemoGraphics / Census 2011 prose.
    about_text = ""
    for h in root.xpath(".//h2"):
        if _clean(h.text_content()).lower().startswith("about "):
            wraps = h.xpath('ancestor::div[contains(@class,"wrapper")][1]')
            about_text = _clean(wraps[0].text_content() if wraps else h.getparent().text_content())
            break
    if not about_text:
        about_text = _clean(root.text_content())

    m = _search(r"is one\s+among\s+(\d+)\s+Districts of\s+(.+?)\s+State\b", about_text)
    if m:
        district_attrs["stated_districts_in_state"] = _group_int(m, 1)
        if not district_attrs.get("state"):
            district_attrs["state"] = _clean(m.group(2))
    m = _search(r"Administrative head quarter is\s+(.+?)\.", about_text)
    if m and not district_attrs["head_quarters"]:
        district_attrs["head_quarters"] = _clean(m.group(1))
    m = _search(
        r"Located\s+(\d+)\s+KM\s+(.+?)\s+towards\s+State capital\s+(.+?)\s*\.",
        about_text,
    )
    if m:
        district_attrs["distance_to_capital_km"] = _group_int(m, 1)
        district_attrs["capital_direction"] = _clean(m.group(2))
        district_attrs["capital"] = _clean(m.group(3))
    m = _search(r"District population is\s+([\d,]+)", about_text)
    if m and district_attrs["population"] is None:
        district_attrs["population"] = _group_int(m, 1)
    m = _search(
        r"It is\s+(\d+)\s*th\s+Largest District in the\s+State by population",
        about_text,
    )
    if m:
        district_attrs["population_rank_in_state"] = _group_int(m, 1)
    m = _search(
        r"Latitude\s*[-:]?\s*(-?\d+(?:\.\d+)?)\s*,\s*Longitude\s*[-:]?\s*(-?\d+(?:\.\d+)?)",
        about_text,
    )
    if m:
        district_attrs["latitude"] = float(m.group(1))
        district_attrs["longitude"] = float(m.group(2))
    m = _search(r"occupies an area of approximately\s+([\d,.]+)\s+square", about_text)
    if m and district_attrs["area_sq_km"] is None:
        district_attrs["area_sq_km"] = _group_int(m, 1)
    m = _search(r"in the\s+(\d+)\s+meters to\s+(\d+)\s+meters elevation", about_text)
    if m:
        district_attrs["elevation_min_m"] = _group_int(m, 1)
        district_attrs["elevation_max_m"] = _group_int(m, 2)
    m = _search(
        r"divided into\s+(\d+)\s+Taluks\s*,\s*(\d+)\s+Panchayats\s*,\s*(\d+)\s+Villages",
        about_text,
    )
    if m:
        district_attrs["stated_taluks"] = _group_int(m, 1)
        district_attrs["stated_panchayats"] = _group_int(m, 2)
        district_attrs["stated_villages"] = _group_int(m, 3)

    m = _search(
        r"district Total population is\s+([\d,]+)\s+according to census 2011",
        about_text,
    )
    if m:
        district_attrs["census_2011_population"] = _group_int(m, 1)
    m = _search(r"Males are\s+([\d,]+)\s+and Females are\s+([\d,]+)", about_text)
    if m:
        district_attrs["census_2011_males"] = _group_int(m, 1)
        district_attrs["census_2011_females"] = _group_int(m, 2)
    m = _search(r"Literate people are\s+([\d,]+)", about_text)
    if m:
        district_attrs["census_2011_literates"] = _group_int(m, 1)
    m = _search(r"Its total area is\s+([\d,.]+)\s*sq\.?km", about_text)
    if m:
        district_attrs["census_2011_area_sq_km"] = _group_int(m, 1)
    m = _search(r"literacy Rate is\s+([\d.]+)", about_text)
    if m:
        district_attrs["census_2011_literacy_rate"] = _group_float(m, 1)

    # Emit state + district nodes.
    if state_id:
        recs.append(records.node(
            "state", state_id, name=state_name, parent_id=None,
            state_id=state_id, canonical_url=state_url,
        ))
    recs.append(records.node(
        "district", district_id, name=district_name, parent_id=state_id,
        state_id=state_id, district_id=district_id,
        canonical_url=page_url, attrs=district_attrs,
    ))
    if state_id:
        recs.append(records.edge(
            "state", state_id, "district", district_id, "has_district",
            page_url=page_url, ordinal=1,
        ))

    # Taluks list (inside a form on the real page).
    taluk_containers = root.xpath('.//div[contains(@class,"dist-talukas")]')
    taluk_items = []
    if taluk_containers:
        taluk_items = taluk_containers[0].xpath(
            './/div[contains(@class,"villageListmenubar")]'
        )
        if not taluk_items:
            taluk_items = taluk_containers[0].xpath(".//a[@href]")
    if not taluk_containers or not taluk_items:
        warnings.append("taluks: taluk list section not found or empty")

    taluks = []
    taluk_by_path = {}
    for item in taluk_items:
        if item.tag == "a":
            a = item
            item_el = item.getparent()
        else:
            anchors = item.xpath("./a[@href]")
            if not anchors:
                anchors = item.xpath(".//a[@href]")
            if not anchors:
                continue
            a = anchors[0]
            item_el = item
        href_raw = a.get("href")
        abs_url = ids.absolute_url(page_url, href_raw)
        path = ids.canonical_path(abs_url)
        if not path.startswith("/india/villag/") or path.startswith("/india/villag/state/"):
            continue
        if path.count("/") < 4:
            continue
        label = _clean(a.text_content())
        if not label:
            label = _clean(unquote(path.rstrip("/").split("/")[-1]).replace("-", " "))
        taluk_id = ids.node_id("taluk", abs_url)
        canonical_href = ids.BASE + path
        capital_el = item_el.xpath('.//span[contains(@class,"dist-capital")]') if item_el is not None else []
        is_capital = bool(capital_el)
        capital_title = _clean(capital_el[0].get("title")) if capital_el else None
        taluk = {
            "id": taluk_id,
            "name": label,
            "href": canonical_href,
            "href_raw": href_raw,
            "path": path,
            "is_capital": is_capital,
            "capital_title": capital_title,
        }
        taluks.append(taluk)
        taluk_by_path[path] = taluk

    for ordinal, t in enumerate(taluks, start=1):
        attrs = {}
        if t["is_capital"]:
            attrs["is_capital"] = True
            if t["capital_title"]:
                attrs["capital_title"] = t["capital_title"]
        recs.append(records.node(
            "taluk", t["id"], name=t["name"], parent_id=district_id,
            state_id=state_id, district_id=district_id, taluk_id=t["id"],
            canonical_url=t["href"], attrs=attrs,
        ))
        recs.append(records.edge(
            "district", district_id, "taluk", t["id"], "has_taluk",
            attrs=({"is_capital": True} if t["is_capital"] else {}),
            page_url=page_url, ordinal=ordinal,
        ))
        recs.append(records.listing_item(
            page_url, "taluks", ordinal, t["name"], t["href"],
            resolved_id=t["id"],
            raw={
                "href_raw": t["href_raw"],
                "is_capital": t["is_capital"],
            },
        ))

    if (district_attrs["stated_taluks"] is not None
            and district_attrs["stated_taluks"] != len(taluks)):
        warnings.append(
            f"taluks: stated {district_attrs['stated_taluks']} != parsed {len(taluks)}"
        )

    # Content links: district census page and villages list page.
    census_items = []
    village_list_items = []
    for a in root.xpath('.//a[@href]'):
        href_raw = a.get("href") or ""
        if not href_raw or href_raw.startswith(("javascript:", "#")):
            continue
        abs_url = ids.absolute_url(page_url, href_raw)
        path = ids.canonical_path(abs_url)
        canonical_href = ids.BASE + path
        label = _clean(a.text_content())
        if "/census/district/" in path:
            resolved = ids.node_id("census_district", abs_url)
            census_items.append({
                "label": label,
                "href": canonical_href,
                "href_raw": href_raw,
                "resolved_id": resolved,
            })
        elif ("/VillagesInDistrict/" in path
              or label.lower().startswith("list of villages")):
            village_list_items.append({
                "label": label,
                "href": canonical_href,
                "href_raw": href_raw,
                "resolved_id": None,
            })

    # Dedupe by href for the singleton link sections.
    census_items = list({x["href"]: x for x in census_items}.values())
    village_list_items = list({x["href"]: x for x in village_list_items}.values())
    for ordinal, item in enumerate(census_items, start=1):
        recs.append(records.listing_item(
            page_url, "district_census", ordinal, item["label"], item["href"],
            resolved_id=item["resolved_id"],
            raw={"href_raw": item["href_raw"]},
        ))
    for ordinal, item in enumerate(village_list_items, start=1):
        recs.append(records.listing_item(
            page_url, "village_list", ordinal, item["label"], item["href"],
            resolved_id=item["resolved_id"],
            raw={"href_raw": item["href_raw"]},
        ))

    # Pin codes section (content list, not nav/ads).
    pin_items = []
    for h in root.xpath(".//h3"):
        if _clean(h.text_content()).lower().startswith("pin codes"):
            wraps = h.xpath('ancestor::div[contains(@class,"wrapper")][1]')
            section = wraps[0] if wraps else h.getparent()
            if section is None:
                continue
            for a in section.xpath('.//a[@href]'):
                href_raw = a.get("href") or ""
                abs_url = ids.absolute_url(page_url, href_raw)
                path = ids.canonical_path(abs_url)
                if not path.startswith("/india/pincode/"):
                    continue
                label = _clean(a.text_content())
                pin = label if re.fullmatch(r"\d{6}", label) else path.rstrip("/").split("/")[-1]
                locality = None
                m = re.search(r"\(\s*([^)]+?)\s*\)", a.tail or "")
                if m:
                    locality = _clean(m.group(1))
                pin_items.append({
                    "label": label,
                    "href": ids.BASE + path,
                    "href_raw": href_raw,
                    "resolved_id": ids.pin_id(pin) if pin else None,
                    "locality": locality,
                })
            break
    for ordinal, item in enumerate(pin_items, start=1):
        recs.append(records.listing_item(
            page_url, "pin_codes", ordinal, item["label"], item["href"],
            resolved_id=item["resolved_id"],
            raw={"href_raw": item["href_raw"], "locality": item["locality"]},
        ))

    # Nearby boxes.
    section_counts = Counter()
    _parse_nearby_boxes(
        root, page_url, district_id, page_url, recs, section_counts, warnings
    )

    # Optional village anchors deeper than taluk (future district pages).
    villages = []
    district_seg = page_path.rstrip("/").split("/")[-1]
    for a in root.xpath('.//a[@href]'):
        href_raw = a.get("href") or ""
        if "/india/villag/" not in href_raw:
            continue
        abs_url = ids.absolute_url(page_url, href_raw)
        path = ids.canonical_path(abs_url)
        segs = [s for s in path.split("/") if s]
        if len(segs) != 5 or segs[:2] != ["india", "villag"]:
            continue
        if segs[2].lower() != district_seg.lower():
            continue
        if path in taluk_by_path:
            continue
        label = _clean(a.text_content())
        if not label:
            label = _clean(unquote(segs[-1]).replace("-", " "))
        village_id = ids.node_id("village", abs_url)
        taluk_path = "/india/villag/" + segs[2] + "/" + segs[3]
        taluk = taluk_by_path.get(taluk_path)
        taluk_id = taluk["id"] if taluk else ids.node_id("taluk", ids.BASE + taluk_path)
        villages.append({
            "id": village_id,
            "name": label,
            "href": ids.BASE + path,
            "path": path,
            "taluk_id": taluk_id,
            "parent_taluk_exists": taluk is not None,
        })
    # dedupe by id
    seen_v = set()
    unique_villages = []
    for v in villages:
        if v["id"] in seen_v:
            continue
        seen_v.add(v["id"])
        unique_villages.append(v)
    villages = unique_villages
    for ordinal, v in enumerate(villages, start=1):
        recs.append(records.node(
            "village", v["id"], name=v["name"], parent_id=v["taluk_id"],
            state_id=state_id, district_id=district_id, taluk_id=v["taluk_id"],
            canonical_url=v["href"],
        ))
        recs.append(records.edge(
            "taluk", v["taluk_id"], "village", v["id"], "has_village",
            page_url=page_url, ordinal=ordinal,
        ))
        recs.append(records.listing_item(
            page_url, "villages", ordinal, v["name"], v["href"],
            resolved_id=v["id"],
            raw={"href_raw": v["href"]},
        ))

    extra_counts = {
        "districts": 1,
        "taluks": len(taluks),
        "villages": len(villages),
        "village_list_links": len(village_list_items),
        "district_census_links": len(census_items),
        "pins": len(pin_items),
        "nearby_districts": section_counts.get("nearby_districts", 0),
        "nearby_cities": section_counts.get("nearby_cities", 0),
        "nearby_airports": section_counts.get("nearby_airports", 0),
        "nearby_rail_stations": section_counts.get("nearby_rail_stations", 0),
    }
    return _finish(recs, extra_counts, warnings)
