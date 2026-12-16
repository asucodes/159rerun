"""Parser for onefivenine PIN code pages (/india/pincode/<PIN>)."""
from __future__ import annotations

import copy
import re
from collections import defaultdict

import lxml.html

from .. import ids, records
from . import register


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug or "x"


def _unique_id(base: str, seen: set[str]) -> str:
    rid = base
    n = 2
    while rid in seen:
        rid = f"{base}-{n}"
        n += 1
    seen.add(rid)
    return rid


def _section_key(heading: str) -> str | None:
    h = heading.strip().lower()
    if h.startswith("villages and localities"):
        return "villages_localities"
    if h.startswith("areas listed by india post"):
        return "india_post_areas"
    if h.startswith("neighbouring pin"):
        return "neighbouring_pins"
    if h.startswith("post offices under"):
        return "post_offices"
    if h.startswith("registered companies under"):
        return "registered_companies"
    if h.startswith("llps and foreign companies under"):
        return "llps_foreign_companies"
    return None


def _parse_facts(doc, page_url: str) -> dict:
    """Parse the label/value pairs in div.pin-facts."""
    facts: dict[str, dict] = {}
    containers = doc.xpath('//div[contains(@class,"pin-facts")]')
    if not containers:
        return facts
    container = containers[0]
    for b in container.xpath(".//b"):
        label = _clean(b.text_content()).rstrip(":").strip().lower()
        if not label:
            continue
        plain_parts: list[str] = []
        anchors: list[dict] = []
        if b.tail:
            plain_parts.append(b.tail)
        sib = b.getnext()
        while sib is not None and sib.tag != "b":
            if isinstance(sib.tag, str):
                if sib.tag == "a":
                    href = sib.get("href")
                    anchors.append({
                        "text": _clean(sib.text_content()),
                        "href": ids.absolute_url(page_url, href) if href else None,
                        "raw_href": href,
                    })
                elif sib.tag != "br":
                    plain_parts.append(sib.text_content())
                if sib.tail:
                    plain_parts.append(sib.tail)
            sib = sib.getnext()
        value = _clean(" ".join(plain_parts))
        if not value and anchors:
            value = anchors[0]["text"] or None
        facts[label] = {"value": value or None, "anchors": anchors}
    return facts


def _parse_summary(summary: str) -> dict:
    def first_int(pattern: str) -> int | None:
        m = re.search(pattern, summary, flags=re.IGNORECASE)
        return int(m.group(1)) if m else None

    villages = first_int(r"(\d+)\s+villages?\b")
    localities = first_int(r"(\d+)\s+localit(?:y|ies)\b")
    post_offices = first_int(r"(\d+)\s+post\s+offices?\b")
    breakdown: dict[str, int] = {}
    m = re.search(r"\(([^)]*)\)", summary)
    if m:
        for count, kind in re.findall(r"(\d+)\s+(sub|branch|head)\b", m.group(1), re.IGNORECASE):
            breakdown[kind.lower()] = int(count)
    return {
        "villages": villages,
        "localities": localities,
        "post_offices": post_offices,
        "post_office_breakdown": breakdown,
    }


def parse_pin(html_text: str, url: str) -> dict:
    """Parse a PIN code page.

    Pure function: returns {"records": [(rid, data), ...], "counts": {...},
    "warnings": [...]}. Count mismatches between the page's summary sentence
    and the parsed rows are warnings/count flags, never exceptions.
    """
    doc = lxml.html.fromstring(html_text)
    for el in doc.xpath("//script|//style|//noscript"):
        el.drop_tree()

    page_url = ids.canonical_url(url)
    h1_els = doc.xpath("//h1")
    h1 = _clean(h1_els[0].text_content()) if h1_els else ""

    m = re.search(r"/pincode/(\d{6})(?:\D|$)", url)
    if not m:
        m = re.search(r"\b(\d{6})\b", h1)
    if not m:
        summary_els = doc.xpath('//p[contains(@class,"pin-summary")]')
        if summary_els:
            m = re.search(r"\b(\d{6})\b", summary_els[0].text_content())
    if not m:
        zero = {
            "n_villages": 0, "n_localities": 0, "n_villages_localities": 0,
            "n_post_offices": 0, "n_neighbors": 0, "n_india_post_areas": 0,
            "n_companies": 0, "n_llps_foreign_companies": 0,
            "n_edges": 0, "n_listing_items": 0,
            "count_mismatch": False, "count_mismatches": [],
        }
        return {
            "records": [],
            "counts": zero,
            "warnings": ["could not determine PIN code from URL or page"],
        }

    pin = m.group(1)
    pin_rid = ids.pin_id(pin)
    pin_node_id = pin_rid

    summary_els = doc.xpath('//p[contains(@class,"pin-summary")]')
    summary = _clean(summary_els[0].text_content()) if summary_els else ""
    stated = _parse_summary(summary)
    facts = _parse_facts(doc, url)

    def fact_value(label: str) -> str | None:
        f = facts.get(label)
        return f["value"] if f else None

    def fact_anchors(label: str) -> list[dict]:
        f = facts.get(label)
        return f["anchors"] if f else []

    post_office_primary = fact_value("post office")
    district = fact_value("district")
    state = fact_value("state")
    district_anchors = fact_anchors("district")
    state_anchors = fact_anchors("state")
    district_url = district_anchors[0]["href"] if district_anchors else None
    state_url = state_anchors[0]["href"] if state_anchors else None
    mandals = [
        {
            "name": a["text"],
            "url": a["href"],
            "path": ids.canonical_path(a["href"]) if a["href"] else None,
            "raw_href": a["raw_href"],
        }
        for a in fact_anchors("mandals")
    ]

    state_id = ids.node_id("state", state_url) if state_url else None
    district_id = ids.node_id("district", district_url) if district_url else None

    h1_suffix = ""
    if ":" in h1:
        h1_suffix = _clean(h1.split(":", 1)[1])
    pin_name = post_office_primary or h1_suffix or f"PIN {pin}"

    records_out: list[tuple[str, dict]] = []

    pin_attrs = {
        "pin": pin,
        "post_office": post_office_primary,
        "district": district,
        "district_url": district_url,
        "state": state,
        "state_url": state_url,
        "mandals": mandals,
        "summary": summary or None,
        "stated": {
            "villages": stated["villages"],
            "localities": stated["localities"],
            "post_offices": stated["post_offices"],
            "post_office_breakdown": stated["post_office_breakdown"],
        },
    }
    records_out.append(records.node(
        "pin",
        pin_rid,
        name=pin_name,
        parent_id=district_id,
        state_id=state_id,
        district_id=district_id,
        canonical_url=page_url,
        attrs=pin_attrs,
    ))

    ordinals: defaultdict[str, int] = defaultdict(int)

    def add_listing(section: str, label: str, href: str | None,
                    resolved_id: str | None = None, raw: dict | None = None):
        ordinal = ordinals[section]
        ordinals[section] += 1
        records_out.append(records.listing_item(
            page_url, section, ordinal, label, href, resolved_id, raw or {}
        ))
        return ordinal

    # Trackers for counts / QA.
    village_rows: list[dict] = []
    post_office_rows: list[dict] = []
    neighbor_rows: list[dict] = []
    india_post_rows: list[dict] = []
    company_rows: list[dict] = []
    llp_rows: list[dict] = []
    edge_count = 0
    post_office_seen: set[str] = set()
    company_seen: set[str] = set()

    seen_village_nodes: set[str] = set()

    wrappers = doc.xpath('//div[contains(@class,"pin-page")]')
    for wrapper in wrappers:
        elements = wrapper.xpath(
            './/h2 | .//h3 | .//ul | '
            './/table[contains(@class,"pin-offices")] | '
            './/div[contains(@class,"pin-company")]'
        )
        section: str | None = None
        mandal: dict | None = None
        for el in elements:
            tag = el.tag
            if tag == "h2":
                heading = _clean(el.text_content())
                section = _section_key(heading)
                mandal = None
                continue
            if tag == "h3":
                heading = _clean(el.text_content())
                anchors = el.xpath(".//a")
                if anchors:
                    a = anchors[0]
                    m_name = _clean(a.text_content())
                    m_href_raw = a.get("href")
                    m_url = ids.absolute_url(url, m_href_raw) if m_href_raw else None
                else:
                    m_name = heading
                    m_href_raw = None
                    m_url = None
                mc = re.search(r"\((\d+)\)\s*$", heading)
                mandal = {
                    "heading": heading,
                    "name": m_name,
                    "url": m_url,
                    "path": ids.canonical_path(m_url) if m_url else None,
                    "stated_count": int(mc.group(1)) if mc else None,
                }
                continue

            if tag == "ul":
                if section == "villages_localities":
                    for li in el.xpath("./li"):
                        anchors = li.xpath("./a")
                        if anchors:
                            a = anchors[0]
                            label = _clean(a.text_content())
                            href_raw = a.get("href")
                            href = ids.absolute_url(url, href_raw) if href_raw else None
                        else:
                            label = _clean(li.text_content())
                            href = None
                        kind_els = li.xpath('.//span[contains(@class,"pin-kind")]')
                        kind = _clean(kind_els[0].text_content()).lower() if kind_els else "village"
                        if not kind:
                            kind = "village"
                        if kind not in ("village", "locality", "hamlet"):
                            classification = "locality"
                        else:
                            classification = kind
                        node_type = "village"
                        kind = classification

                        if href:
                            node_rid = ids.node_id(node_type, href)
                            node_canonical = ids.canonical_url(href)
                        else:
                            node_rid = f"{node_type}:{pin}:{_slug(label)}"
                            node_canonical = None

                        if node_rid not in seen_village_nodes:
                            seen_village_nodes.add(node_rid)
                            taluk_id = None
                            parent_id = None
                            if mandal and mandal.get("url"):
                                taluk_id = ids.node_id("taluk", mandal["url"])
                                parent_id = taluk_id
                            records_out.append(records.node(
                                node_type,
                                node_rid,
                                name=label,
                                parent_id=parent_id,
                                state_id=state_id,
                                district_id=district_id,
                                taluk_id=taluk_id,
                                kind=kind,
                                canonical_url=node_canonical,
                                attrs={
                                    "pin": pin,
                                    "mandal": mandal["name"] if mandal else None,
                                    "mandal_path": mandal["path"] if mandal else None,
                                } if mandal else {"pin": pin},
                            ))

                        edge_attrs = {"mandal": mandal["name"] if mandal else None}
                        records_out.append(records.edge(
                            "pin",
                            pin_node_id,
                            node_type,
                            node_rid,
                            "pin_covers",
                            attrs=edge_attrs,
                            page_url=page_url,
                            ordinal=len(village_rows),
                        ))
                        edge_count += 1

                        add_listing(
                            "villages_localities",
                            label,
                            href,
                            node_rid,
                            {
                                "kind": kind,
                                "mandal": mandal["name"] if mandal else None,
                                "mandal_path": mandal["path"] if mandal else None,
                                "mandal_stated_count": mandal["stated_count"] if mandal else None,
                            },
                        )
                        village_rows.append({
                            "label": label,
                            "href": href,
                            "node_id": node_rid,
                            "node_type": node_type,
                            "kind": kind,
                            "mandal": mandal["name"] if mandal else None,
                            "mandal_stated_count": mandal["stated_count"] if mandal else None,
                        })

                elif section == "india_post_areas":
                    for li in el.xpath("./li"):
                        anchors = li.xpath("./a")
                        if anchors:
                            a = anchors[0]
                            label = _clean(a.text_content())
                            href_raw = a.get("href")
                            href = ids.absolute_url(url, href_raw) if href_raw else None
                        else:
                            label = _clean(li.text_content())
                            href = None
                        add_listing("india_post_areas", label, href, None, {})
                        india_post_rows.append({"label": label, "href": href})

                elif section == "neighbouring_pins":
                    for li in el.xpath("./li"):
                        anchors = li.xpath("./a")
                        full_label = _clean(li.text_content())
                        if anchors:
                            a = anchors[0]
                            code = _clean(a.text_content())
                            href_raw = a.get("href")
                            href = ids.absolute_url(url, href_raw) if href_raw else None
                            name = full_label
                            if name.startswith(code):
                                name = _clean(name[len(code):])
                        else:
                            code = full_label.split(" ", 1)[0] if full_label else ""
                            name = full_label[len(code):].strip()
                            href = None
                        if not re.fullmatch(r"\d{6}", code or ""):
                            # Fall back to any six digit token in the row.
                            mc = re.search(r"\b(\d{6})\b", full_label)
                            code = mc.group(1) if mc else code
                        if not code:
                            continue
                        neighbor_rid = ids.pin_id(code)
                        records_out.append(records.edge(
                            "pin",
                            pin_node_id,
                            "pin",
                            neighbor_rid,
                            "pin_neighbor",
                            attrs={"name": name, "label": full_label},
                            page_url=page_url,
                            ordinal=len(neighbor_rows),
                        ))
                        edge_count += 1
                        add_listing(
                            "neighbouring_pins",
                            full_label,
                            href,
                            neighbor_rid,
                            {"pin": code, "name": name},
                        )
                        neighbor_rows.append({
                            "pin": code,
                            "name": name,
                            "label": full_label,
                            "href": href,
                            "node_id": neighbor_rid,
                        })
                continue

            if tag == "table":
                if section != "post_offices":
                    continue
                for tr in el.xpath(".//tr"):
                    tds = tr.xpath("./td")
                    if len(tds) < 2:
                        continue
                    name = _clean(tds[0].text_content())
                    po_type = _clean(tds[1].text_content())
                    if not name:
                        continue
                    rid = _unique_id(
                        f"post_office:{pin}:{_slug(name)}", post_office_seen
                    )
                    records_out.append(records.domain_record(
                        "post_office",
                        rid,
                        pin=pin,
                        name=name,
                        type=po_type,
                        state=state,
                        district=district,
                    ))
                    add_listing(
                        "post_offices",
                        name,
                        None,
                        rid,
                        {"type": po_type, "record_id": rid},
                    )
                    post_office_rows.append({
                        "id": rid,
                        "name": name,
                        "type": po_type,
                    })
                continue

            if tag == "div":
                # div.pin-company
                if section not in ("registered_companies", "llps_foreign_companies"):
                    continue
                b_els = el.xpath("./b | .//b")
                if not b_els:
                    continue
                name = _clean(b_els[0].text_content())
                if not name:
                    continue
                kind_els = el.xpath('.//span[contains(@class,"pin-kind")]')
                kind = _clean(kind_els[0].text_content()) if kind_els else None
                addr_el = copy.deepcopy(el)
                for node in addr_el.xpath("./b | .//b | .//span"):
                    node.drop_tree()
                address = _clean(addr_el.text_content())
                rid = _unique_id(f"pin_company:{pin}:{_slug(name)}", company_seen)
                category = (
                    "registered_company"
                    if section == "registered_companies"
                    else "llp_foreign_company"
                )
                records_out.append(records.domain_record(
                    "pin_company",
                    rid,
                    pin=pin,
                    name=name,
                    kind=kind,
                    address=address or None,
                    category=category,
                    section=section,
                ))
                add_listing(
                    section,
                    name,
                    None,
                    None,
                    {
                        "kind": kind,
                        "address": address or None,
                        "record_id": rid,
                    },
                )
                row = {
                    "id": rid,
                    "name": name,
                    "kind": kind,
                    "address": address or None,
                    "section": section,
                }
                if section == "registered_companies":
                    company_rows.append(row)
                else:
                    llp_rows.append(row)

    # ---- Count validation (never raises on mismatch) ----
    n_villages = sum(1 for r in village_rows if r["kind"] == "village")
    n_localities = sum(1 for r in village_rows if r["kind"] == "locality")
    n_villages_localities = len(village_rows)
    n_post_offices = len(post_office_rows)
    n_neighbors = len(neighbor_rows)

    mismatches: list[str] = []
    if stated["villages"] is not None and stated["villages"] != n_villages:
        mismatches.append(
            f"stated villages {stated['villages']} != parsed {n_villages}"
        )
    if stated["localities"] is not None and stated["localities"] != n_localities:
        mismatches.append(
            f"stated localities {stated['localities']} != parsed {n_localities}"
        )
    if stated["post_offices"] is not None and stated["post_offices"] != n_post_offices:
        mismatches.append(
            f"stated post offices {stated['post_offices']} != parsed {n_post_offices}"
        )
    if stated["post_office_breakdown"]:
        parsed_breakdown: defaultdict[str, int] = defaultdict(int)
        for row in post_office_rows:
            t = (row["type"] or "").lower()
            if "sub" in t:
                parsed_breakdown["sub"] += 1
            elif "branch" in t:
                parsed_breakdown["branch"] += 1
            elif "head" in t:
                parsed_breakdown["head"] += 1
        for kind, count in stated["post_office_breakdown"].items():
            if parsed_breakdown.get(kind, 0) != count:
                mismatches.append(
                    f"stated {kind} post offices {count} != parsed "
                    f"{parsed_breakdown.get(kind, 0)}"
                )

    # Optional mandal-row count check (page prints "(N)" after each h3).
    mandal_groups: defaultdict[tuple, int] = defaultdict(int)
    for row in village_rows:
        mandal_groups[(row["mandal"], row["mandal_stated_count"])] += 1
    for (m_name, m_count), actual in mandal_groups.items():
        if m_count is not None and m_count != actual:
            mismatches.append(
                f"mandal {m_name!r} stated {m_count} != parsed {actual}"
            )

    warnings = list(mismatches)

    n_listing_items = sum(ordinals.values())
    counts = {
        "n_villages": n_villages,
        "n_localities": n_localities,
        "n_villages_localities": n_villages_localities,
        "n_post_offices": n_post_offices,
        "n_neighbors": n_neighbors,
        "n_india_post_areas": len(india_post_rows),
        "n_companies": len(company_rows),
        "n_llps_foreign_companies": len(llp_rows),
        "n_edges": edge_count,
        "n_listing_items": n_listing_items,
        "n_mandals": len({r["mandal"] for r in village_rows if r["mandal"]}),
        "stated_villages": stated["villages"],
        "stated_localities": stated["localities"],
        "stated_post_offices": stated["post_offices"],
        "stated_post_office_breakdown": stated["post_office_breakdown"],
        "stated_counts": {
            "villages": stated["villages"],
            "localities": stated["localities"],
            "post_offices": stated["post_offices"],
        },
        "count_mismatch": bool(mismatches),
        "count_mismatches": mismatches,
        "stated_counts_match": not mismatches,
    }

    return {
        "records": records_out,
        "counts": counts,
        "warnings": warnings,
    }


# Roadmap-friendly alias (pure parse function); registration is also done so
# importing this module (or wiring it in the registry) picks up the parser.
parse = parse_pin
register("pin")(parse_pin)
