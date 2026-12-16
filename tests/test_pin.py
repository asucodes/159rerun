"""Tests for the PIN code page parser (onefivenine.parsers.pin)."""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from onefivenine.parsers.pin import parse_pin  # noqa: E402

PAGES = Path(__file__).parent / "pages"

URLS = {
    "110013": "https://www.onefivenine.com/india/pincode/110013",
    "682553": "https://www.onefivenine.com/india/pincode/682553",
    "452041": "https://www.onefivenine.com/india/pincode/452041",
}


def _parse(pin: str, html: str | None = None) -> dict:
    if html is None:
        html = (PAGES / f"pin_{pin}.html").read_text(encoding="utf-8")
    return parse_pin(html, URLS[pin])


def _by_table(result: dict) -> dict[str, list[dict]]:
    out: defaultdict[str, list[dict]] = defaultdict(list)
    for _rid, data in result["records"]:
        out[data["_table"]].append(data)
    return out


def _by_id(result: dict) -> dict[str, dict]:
    return {rid: data for rid, data in result["records"]}


def _edges(result: dict, rel: str | None = None) -> list[dict]:
    rows = [d for d in _by_table(result)["geo_edge"]
            if rel is None or d["rel"] == rel]
    return rows


def _listing(result: dict, section: str | None = None) -> list[dict]:
    rows = [d for d in _by_table(result)["listing_item"]
            if section is None or d["section"] == section]
    return sorted(rows, key=lambda d: d["ordinal"])


# ---------------------------------------------------------------------------
# 110013 — large urban PIN (2 villages, 66 localities, 2 post offices, 6 neighbors,
# 31 India Post areas, 30 companies, 4 foreign companies/LLPs)
# ---------------------------------------------------------------------------

def test_110013_pin_node_and_counts():
    result = _parse("110013")
    tables = _by_table(result)
    by_id = _by_id(result)

    assert result["warnings"] == []
    assert result["counts"]["n_villages"] == 2
    assert result["counts"]["n_localities"] == 66
    assert result["counts"]["n_villages_localities"] == 68
    assert result["counts"]["n_post_offices"] == 2
    assert result["counts"]["n_neighbors"] == 6
    assert result["counts"]["n_india_post_areas"] == 31
    assert result["counts"]["n_companies"] == 30
    assert result["counts"]["n_llps_foreign_companies"] == 4
    assert result["counts"]["n_edges"] == 74
    assert result["counts"]["n_listing_items"] == 141
    assert result["counts"]["n_mandals"] == 3
    assert result["counts"]["stated_villages"] == 2
    assert result["counts"]["stated_localities"] == 66
    assert result["counts"]["stated_post_offices"] == 2
    assert result["counts"]["count_mismatch"] is False
    assert result["counts"]["count_mismatches"] == []
    assert result["counts"]["stated_counts_match"] is True

    # Exact table inventory.
    assert Counter(d["_table"] for _rid, d in result["records"]) == {
        "listing_item": 141,
        "geo_edge": 74,
        "geo_node": 69,  # 1 pin + 68 villages/localities
        "pin_company": 34,
        "post_office": 2,
    }

    pin = by_id["pin:110013"]
    assert pin["_table"] == "geo_node"
    assert pin["type"] == "pin"
    assert pin["name"] == "Hazrat Nizamuddin"
    assert pin["canonical_url"] == URLS["110013"]
    assert pin["parent_id"] == "district:/india/villag/North-East"
    assert pin["state_id"] == "state:/india/villag/state/Delhi"
    assert pin["district_id"] == "district:/india/villag/North-East"
    assert pin["attrs"]["pin"] == "110013"
    assert pin["attrs"]["post_office"] == "Hazrat Nizamuddin"
    assert pin["attrs"]["district"] == "North East"
    assert pin["attrs"]["state"] == "Delhi"
    assert [m["name"] for m in pin["attrs"]["mandals"]] == [
        "Delhi", "Narela", "Kalkaji",
    ]
    assert [m["path"] for m in pin["attrs"]["mandals"]] == [
        "/india/villag/Delhi/Delhi",
        "/india/villag/Outer-North/Narela",
        "/india/villag/South-East/Kalkaji",
    ]
    assert pin["attrs"]["stated"] == {
        "villages": 2,
        "localities": 66,
        "post_offices": 2,
        "post_office_breakdown": {},
    }

    post_offices = tables["post_office"]
    assert [(p["id"], p["name"], p["type"]) for p in post_offices] == [
        ("post_office:110013:dargah-sharif", "Dargah Sharif", "Sub office"),
        ("post_office:110013:hazrat-nizamuddin", "Hazrat Nizamuddin", "Sub office"),
    ]
    assert all(p["pin"] == "110013" for p in post_offices)
    assert all(p["state"] == "Delhi" for p in post_offices)
    assert all(p["district"] == "North East" for p in post_offices)
    assert "post_office:110013:dargah-sharif" in by_id


def test_110013_villages_localities_and_edges():
    result = _parse("110013")
    tables = _by_table(result)
    by_id = _by_id(result)

    covers = _edges(result, "pin_covers")
    assert len(covers) == 68
    assert all(e["src_type"] == "pin" and e["src_id"] == "pin:110013" for e in covers)
    assert all(e["page_url"] == URLS["110013"] for e in covers)
    assert [e["ordinal"] for e in covers] == list(range(68))

    covered = {(e["dst_type"], e["dst_id"]) for e in covers}
    assert ("village", "village:/india/villages/Delhi/Delhi/Arab-Ki-Sarai-Nizamuddin-East") in covered
    assert ("village", "village:/india/villages/Outer-North/Narela/Sarai-Kale-Khan") in covered
    assert ("village", "village:/india/villages/South-East/Kalkaji/Dargah-Sharif") in covered
    assert ("village", "village:/india/villages/South-East/Kalkaji/Hazrat-Nizamuddin") in covered

    by_dst_type = Counter(e["dst_type"] for e in covers)
    assert by_dst_type == {"village": 68}

    # Geo nodes for the first locality and a village, including URL-as-id and mandal parent.
    first_locality = by_id["village:/india/villages/Delhi/Delhi/Arab-Ki-Sarai-Nizamuddin-East"]
    assert first_locality["type"] == "village"
    assert first_locality["name"] == "Arab Ki Sarai Nizamuddin East"
    assert first_locality["kind"] == "locality"
    assert first_locality["canonical_url"] == (
        "https://www.onefivenine.com/india/villages/Delhi/Delhi/Arab-Ki-Sarai-Nizamuddin-East"
    )
    assert first_locality["taluk_id"] == "taluk:/india/villag/Delhi/Delhi"
    assert first_locality["parent_id"] == "taluk:/india/villag/Delhi/Delhi"
    assert first_locality["state_id"] == "state:/india/villag/state/Delhi"
    assert first_locality["district_id"] == "district:/india/villag/North-East"
    assert first_locality["attrs"]["pin"] == "110013"
    assert first_locality["attrs"]["mandal"] == "Delhi"

    village = by_id["village:/india/villages/South-East/Kalkaji/Hazrat-Nizamuddin"]
    assert village["type"] == "village"
    assert village["kind"] == "village"
    assert village["name"] == "Hazrat Nizamuddin"
    assert village["taluk_id"] == "taluk:/india/villag/South-East/Kalkaji"
    assert village["canonical_url"] == (
        "https://www.onefivenine.com/india/villages/South-East/Kalkaji/Hazrat-Nizamuddin"
    )

    # Listing rows include the hidden <details> items after "Show 35 more".
    rows = _listing(result, "villages_localities")
    assert len(rows) == 68
    assert [r["ordinal"] for r in rows] == list(range(68))
    assert rows[0]["label"] == "Arab Ki Sarai Nizamuddin East"
    assert rows[0]["resolved_node_id"] == (
        "village:/india/villages/Delhi/Delhi/Arab-Ki-Sarai-Nizamuddin-East"
    )
    assert rows[0]["raw"]["kind"] == "locality"
    assert rows[0]["raw"]["mandal"] == "Delhi"
    assert rows[0]["raw"]["mandal_stated_count"] == 55
    assert rows[20]["label"] == "Gurjar Samrat Mihir Bhoj Marg Sant Nagar"
    assert rows[20]["href"] == (
        "https://www.onefivenine.com/india/villages/Delhi/Delhi/"
        "Gurjar-Samrat-Mihir-Bhoj-Marg-Sant-Nagar"
    )
    assert rows[20]["raw"]["mandal"] == "Delhi"
    assert rows[54]["label"] == "Srinagar - Kanyakumari Highway Block A"
    assert rows[55]["label"] == "Behlolpur Bangar Sarai Kale Khan"
    assert rows[55]["raw"]["mandal"] == "Narela"
    assert rows[65]["label"] == "Sarai Kale Khan Village"
    assert rows[66]["label"] == "Dargah Sharif"
    assert rows[66]["raw"]["mandal"] == "Kalkaji"
    assert rows[66]["raw"]["kind"] == "village"
    assert rows[67]["label"] == "Hazrat Nizamuddin"
    assert rows[67]["raw"]["kind"] == "village"
    assert rows[67]["resolved_node_id"] == (
        "village:/india/villages/South-East/Kalkaji/Hazrat-Nizamuddin"
    )


def test_110013_neighbouring_pins():
    result = _parse("110013")

    neighbors = _edges(result, "pin_neighbor")
    assert [(e["dst_type"], e["dst_id"], e["attrs"]["name"]) for e in neighbors] == [
        ("pin", "pin:110002", "Indraprastha"),
        ("pin", "pin:110003", "Lodi Road"),
        ("pin", "pin:110014", "Pratap Market"),
        ("pin", "pin:110024", "Lajpat Nagar (South Delhi)"),
        ("pin", "pin:110091", "Trilok Puri"),
        ("pin", "pin:110092", "Yozna Vihar"),
    ]
    assert all(e["src_type"] == "pin" and e["src_id"] == "pin:110013" for e in neighbors)
    assert [e["ordinal"] for e in neighbors] == list(range(6))

    rows = _listing(result, "neighbouring_pins")
    assert [r["label"] for r in rows] == [
        "110002 Indraprastha",
        "110003 Lodi Road",
        "110014 Pratap Market",
        "110024 Lajpat Nagar (South Delhi)",
        "110091 Trilok Puri",
        "110092 Yozna Vihar",
    ]
    assert rows[3]["href"] == "https://www.onefivenine.com/india/pincode/110024"
    assert rows[3]["resolved_node_id"] == "pin:110024"
    assert rows[3]["raw"] == {"pin": "110024", "name": "Lajpat Nagar (South Delhi)"}


def test_110013_listing_sections_and_companies():
    result = _parse("110013")
    tables = _by_table(result)

    section_counts = Counter(d["section"] for d in tables["listing_item"])
    assert section_counts == {
        "villages_localities": 68,
        "india_post_areas": 31,
        "neighbouring_pins": 6,
        "post_offices": 2,
        "registered_companies": 30,
        "llps_foreign_companies": 4,
    }
    assert set(section_counts) == {
        "villages_localities", "india_post_areas", "neighbouring_pins",
        "post_offices", "registered_companies", "llps_foreign_companies",
    }

    # Per-section ordinals are contiguous and labels don't include chrome/nav/ads.
    for section in section_counts:
        rows = _listing(result, section)
        assert [r["ordinal"] for r in rows] == list(range(len(rows))), section

    all_labels = {d["label"] for d in tables["listing_item"]}
    for unwanted in (
        "Home", "Login | Register", "Contact Us", "About Us", "Privacy Policy",
        "Search registered companies", "Show 35 more", "India", "Pin Codes",
        "Address format: (post office name) Post Office, North East, Delhi, India - 110013.",
    ):
        assert unwanted not in all_labels

    # India Post areas include both visible and hidden rows.
    areas = _listing(result, "india_post_areas")
    assert areas[0]["label"] == "Bsf Police Wireless Hazrat Nizamuddin, New Delhi/ Delhi"
    assert areas[0]["href"] == (
        "https://www.onefivenine.com/india/indianpost/"
        "bsf_police_wireless_hazrat_nizamuddin_new_delhi/_delhi"
    )
    assert areas[0]["resolved_node_id"] is None
    assert areas[19]["label"] == "Dargah Sharif Post Office, New Delhi/ Delhi"
    assert areas[20]["label"] == "Gyaspur Colony Hazrat Nizamuddin, New Delhi/ Delhi"
    assert areas[30]["label"] == "Sunder Nursery Hazrat Nizamuddin, New Delhi/ Delhi"

    # Post office listing rows point at the domain record.
    po_rows = _listing(result, "post_offices")
    assert [(r["label"], r["resolved_node_id"], r["raw"]["type"]) for r in po_rows] == [
        ("Dargah Sharif", "post_office:110013:dargah-sharif", "Sub office"),
        ("Hazrat Nizamuddin", "post_office:110013:hazrat-nizamuddin", "Sub office"),
    ]

    companies = tables["pin_company"]
    assert len([c for c in companies if c["category"] == "registered_company"]) == 30
    assert len([c for c in companies if c["category"] == "llp_foreign_company"]) == 4

    first = next(c for c in companies if c["name"] == "AL-SAQIB EXPORTS PRIVATE LIMITED")
    assert first["id"] == "pin_company:110013:al-saqib-exports-private-limited"
    assert first["pin"] == "110013"
    assert first["kind"] == "Company limited by shares"
    assert first["address"] == (
        "A-4 G/F, B/P,NIZAMUDDIN,New Delhi,South Delhi,Delhi,110013-India"
    )
    assert first["section"] == "registered_companies"

    foreign = next(c for c in companies if c["name"] == "JOINT STOCK COMPANY AEROSPACE EQUIPMENT CORPORATION")
    assert foreign["kind"] == "Foreign"
    assert foreign["category"] == "llp_foreign_company"
    assert foreign["section"] == "llps_foreign_companies"

    reg_rows = _listing(result, "registered_companies")
    assert reg_rows[0]["label"] == "AL-SAQIB EXPORTS PRIVATE LIMITED"
    assert reg_rows[0]["resolved_node_id"] is None
    assert reg_rows[0]["raw"]["kind"] == "Company limited by shares"
    assert reg_rows[0]["raw"]["record_id"] == "pin_company:110013:al-saqib-exports-private-limited"
    llp_rows = _listing(result, "llps_foreign_companies")
    assert [r["label"] for r in llp_rows] == [
        "JOINT STOCK COMPANY AEROSPACE EQUIPMENT CORPORATION",
        "Lynxeo Singapore Pte Ltd",
        "MARINE AND CORRISION ALLOYS LIMITED",
        "PDQ ASIA LIMITED",
    ]


# ---------------------------------------------------------------------------
# 682553 — small island PIN (1 village, 2 post offices with fixed breakdown)
# ---------------------------------------------------------------------------

def test_682553_counts_post_offices_and_edges():
    result = _parse("682553")
    tables = _by_table(result)
    by_id = _by_id(result)

    assert result["warnings"] == []
    assert result["counts"]["n_villages"] == 1
    assert result["counts"]["n_localities"] == 0
    assert result["counts"]["n_villages_localities"] == 1
    assert result["counts"]["n_post_offices"] == 2
    assert result["counts"]["n_neighbors"] == 0
    assert result["counts"]["n_india_post_areas"] == 1
    assert result["counts"]["n_companies"] == 9
    assert result["counts"]["n_llps_foreign_companies"] == 4
    assert result["counts"]["n_edges"] == 1
    assert result["counts"]["n_listing_items"] == 17
    assert result["counts"]["stated_villages"] == 1
    assert result["counts"]["stated_localities"] is None
    assert result["counts"]["stated_post_offices"] == 2
    assert result["counts"]["stated_post_office_breakdown"] == {"sub": 1, "branch": 1}
    assert result["counts"]["count_mismatch"] is False
    assert result["counts"]["stated_counts_match"] is True

    assert Counter(d["_table"] for _rid, d in result["records"]) == {
        "geo_node": 2,  # 1 pin + 1 village
        "geo_edge": 1,
        "post_office": 2,
        "pin_company": 13,
        "listing_item": 17,
    }

    pin = by_id["pin:682553"]
    assert pin["name"] == "Agathi"
    assert pin["canonical_url"] == URLS["682553"]
    assert pin["attrs"]["post_office"] == "Agathi"
    assert pin["attrs"]["district"] is None
    assert pin["attrs"]["state"] is None
    assert [m["name"] for m in pin["attrs"]["mandals"]] == ["Agatti"]
    assert [m["path"] for m in pin["attrs"]["mandals"]] == [
        "/india/villag/Lakshadweep-District/Agatti",
    ]
    assert pin["attrs"]["stated"] == {
        "villages": 1,
        "localities": None,
        "post_offices": 2,
        "post_office_breakdown": {"sub": 1, "branch": 1},
    }

    assert [(p["id"], p["name"], p["type"]) for p in tables["post_office"]] == [
        ("post_office:682553:agathi", "Agathi", "Sub office"),
        ("post_office:682553:veliyannoor", "Veliyannoor", "Branch office"),
    ]

    covers = _edges(result, "pin_covers")
    assert len(covers) == 1
    edge = covers[0]
    assert edge["src_type"] == "pin"
    assert edge["src_id"] == "pin:682553"
    assert edge["dst_type"] == "village"
    assert edge["dst_id"] == "village:/india/villages/Lakshadweep-District/Agatti/Agatti"
    assert edge["rel"] == "pin_covers"
    assert edge["ordinal"] == 0

    village = by_id["village:/india/villages/Lakshadweep-District/Agatti/Agatti"]
    assert village["name"] == "Agatti"
    assert village["type"] == "village"
    assert village["kind"] == "village"
    assert village["canonical_url"] == (
        "https://www.onefivenine.com/india/villages/Lakshadweep-District/Agatti/Agatti"
    )
    assert village["taluk_id"] == "taluk:/india/villag/Lakshadweep-District/Agatti"
    assert village["attrs"]["pin"] == "682553"
    assert village["attrs"]["mandal"] == "Agatti"

    village_row = _listing(result, "villages_localities")
    assert len(village_row) == 1
    assert village_row[0]["label"] == "Agatti"
    assert village_row[0]["resolved_node_id"] == (
        "village:/india/villages/Lakshadweep-District/Agatti/Agatti"
    )

    areas = _listing(result, "india_post_areas")
    assert len(areas) == 1
    assert areas[0]["label"] == "All Localities, Agatti"
    assert areas[0]["href"] == "https://www.onefivenine.com/india/indianpost/all_localities_agatti"

    assert _edges(result, "pin_neighbor") == []


def test_682553_companies_and_llps():
    result = _parse("682553")
    tables = _by_table(result)
    companies = tables["pin_company"]

    assert len([c for c in companies if c["section"] == "registered_companies"]) == 9
    assert len([c for c in companies if c["section"] == "llps_foreign_companies"]) == 4

    foundation = next(c for c in companies if c["name"] == "ISLAND SENSE FOUNDATION")
    assert foundation["id"] == "pin_company:682553:island-sense-foundation"
    assert foundation["kind"] == "Company limited by guarantee"
    assert foundation["category"] == "registered_company"
    assert foundation["address"] == (
        "SHAREEFA STORE, FIRST FLOOR, AIRPORT ROAD, NEAR GOVT SENIOR SCHOOL,"
        "AGATTI,Lakshadweep,Lakshadweep,682553-India"
    )

    llp = next(c for c in companies if c["name"] == "AGATTI GATEWAY RESORT LLP")
    assert llp["id"] == "pin_company:682553:agatti-gateway-resort-llp"
    assert llp["kind"] == "LLP"
    assert llp["category"] == "llp_foreign_company"
    assert llp["section"] == "llps_foreign_companies"
    assert llp["address"] == (
        "KAMAL,ALMIYODA HOUSE,NEAR HILIR PALLY,NORTH SIDE,"
        "Lakshadweep,Lakshadweep,Lakshadweep,India-682553"
    )

    section_counts = Counter(d["section"] for d in tables["listing_item"])
    assert section_counts == {
        "villages_localities": 1,
        "india_post_areas": 1,
        "post_offices": 2,
        "registered_companies": 9,
        "llps_foreign_companies": 4,
    }


# ---------------------------------------------------------------------------
# 452041 — sparse PIN (0 villages, 1 post office, no companies/neighbors)
# ---------------------------------------------------------------------------

def test_452041_sparse_page():
    result = _parse("452041")
    tables = _by_table(result)
    by_id = _by_id(result)

    assert result["warnings"] == []
    assert result["counts"]["n_villages"] == 0
    assert result["counts"]["n_localities"] == 0
    assert result["counts"]["n_villages_localities"] == 0
    assert result["counts"]["n_post_offices"] == 1
    assert result["counts"]["n_neighbors"] == 0
    assert result["counts"]["n_india_post_areas"] == 0
    assert result["counts"]["n_companies"] == 0
    assert result["counts"]["n_llps_foreign_companies"] == 0
    assert result["counts"]["n_edges"] == 0
    assert result["counts"]["n_listing_items"] == 1
    assert result["counts"]["stated_post_offices"] == 1
    assert result["counts"]["count_mismatch"] is False
    assert result["counts"]["stated_counts_match"] is True

    assert Counter(d["_table"] for _rid, d in result["records"]) == {
        "geo_node": 1,
        "post_office": 1,
        "listing_item": 1,
    }

    pin = by_id["pin:452041"]
    assert pin["type"] == "pin"
    assert pin["name"] == "PIN 452041"
    assert pin["canonical_url"] == URLS["452041"]
    assert pin["attrs"]["post_office"] is None
    assert pin["attrs"]["district"] is None
    assert pin["attrs"]["state"] is None
    assert pin["attrs"]["mandals"] == []

    assert [(p["id"], p["name"], p["type"]) for p in tables["post_office"]] == [
        ("post_office:452041:sampadak-swadesh-tilakpath-indore",
         "Sampadak Swadesh Tilakpath Indore", "Post office"),
    ]

    rows = _listing(result)
    assert len(rows) == 1
    row = rows[0]
    assert row["section"] == "post_offices"
    assert row["ordinal"] == 0
    assert row["label"] == "Sampadak Swadesh Tilakpath Indore"
    assert row["href"] is None
    assert row["resolved_node_id"] == "post_office:452041:sampadak-swadesh-tilakpath-indore"
    assert row["raw"]["type"] == "Post office"


# ---------------------------------------------------------------------------
# Count validation: mismatches are warnings, never exceptions
# ---------------------------------------------------------------------------

def test_count_mismatch_is_warning_not_exception():
    html = (PAGES / "pin_110013.html").read_text(encoding="utf-8")
    broken = html.replace(
        "It covers 2 villages and 66 localities in Delhi, Narela and Kalkaji mandals. "
        "It has 2 post offices.",
        "It covers 3 villages and 60 localities in Delhi, Narela and Kalkaji mandals. "
        "It has 5 post offices.",
    )
    assert broken != html

    result = parse_pin(broken, URLS["110013"])
    assert result["warnings"] == [
        "stated villages 3 != parsed 2",
        "stated localities 60 != parsed 66",
        "stated post offices 5 != parsed 2",
    ]
    assert result["counts"]["count_mismatch"] is True
    assert result["counts"]["count_mismatches"] == result["warnings"]
    assert result["counts"]["stated_counts_match"] is False
    assert result["counts"]["n_villages"] == 2
    assert result["counts"]["n_localities"] == 66
    assert result["counts"]["n_post_offices"] == 2
    # Parsed rows are still complete.
    assert result["counts"]["n_listing_items"] == 141
    assert result["counts"]["n_edges"] == 74
    pin = _by_id(result)["pin:110013"]
    assert pin["attrs"]["stated"]["villages"] == 3
    assert pin["attrs"]["stated"]["localities"] == 60
    assert pin["attrs"]["stated"]["post_offices"] == 5


def test_post_office_breakdown_mismatch_is_warning():
    html = (PAGES / "pin_682553.html").read_text(encoding="utf-8")
    broken = html.replace(
        "It has 2 post offices (1 sub and 1 branch).",
        "It has 2 post offices (2 sub and 1 branch).",
    )
    assert broken != html

    result = parse_pin(broken, URLS["682553"])
    assert result["warnings"] == ["stated sub post offices 2 != parsed 1"]
    assert result["counts"]["count_mismatch"] is True
    assert result["counts"]["n_post_offices"] == 2


def test_ids_are_stable_and_parse_is_pure():
    html = (PAGES / "pin_110013.html").read_text(encoding="utf-8")
    first = parse_pin(html, URLS["110013"])
    second = parse_pin(html, URLS["110013"])
    assert first == second
    rids = [rid for rid, _data in first["records"]]
    assert len(rids) == len(set(rids))
    # Same path with query/trailing slash normalizes to the same pin URL.
    third = parse_pin(html, URLS["110013"] + "/?x=1")
    assert third == first
