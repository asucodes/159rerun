"""Tests for Tier-1 hierarchy parsers (census district, state, district)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from onefivenine.parsers.district import (  # noqa: E402
    parse_census_district,
    parse_district_page,
    parse_state_page,
)

PAGES = ROOT / "tests" / "pages"

CENSUS_ALAPPUZHA_URL = "https://www.onefivenine.com/india/census/district/Alappuzha"
CENSUS_MURSHIDABAD_URL = "https://www.onefivenine.com/india/census/district/Murshidabad"
STATE_KERALA_URL = "https://www.onefivenine.com/india/villag/state/Kerala"
DISTRICT_ALAPPUZHA_URL = "https://www.onefivenine.com/india/villag/Alappuzha"


def load(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


def rows(result: dict, table: str) -> list[dict]:
    return [data for _rid, data in result["records"] if data["_table"] == table]


def by_id(result: dict) -> dict[str, dict]:
    return {rid: data for rid, data in result["records"]}


# ---------------------------------------------------------------------------
# Census district
# ---------------------------------------------------------------------------

def test_census_alappuzha_totals_and_subdistricts():
    res = parse_census_district(load("census_district_alappuzha.html"), CENSUS_ALAPPUZHA_URL)

    totals = rows(res, "district_totals")
    assert len(totals) == 1
    t = totals[0]
    assert t["id"] == "district_totals:/india/census/district/Alappuzha"
    assert t["district_name"] == "Alappuzha"
    assert t["state_name"] == "Kerala"
    assert t["census_district_id"] == "census_district:/india/census/district/Alappuzha"
    assert t["total_population"] == 2127789
    assert t["total_male"] == 1013142
    assert t["total_female"] == 1114647
    assert t["rural_population"] == 979643
    assert t["rural_male"] == 464713
    assert t["rural_female"] == 514930
    assert t["urban_population"] == 1148146
    assert t["urban_male"] == 548429
    assert t["urban_female"] == 599717

    subs = rows(res, "subdistrict_population")
    assert [
        (s["name"], s["total_population"], s["houses"], s["node_id"])
        for s in subs
    ] == [
        ("Cherthala", 542657, 132772,
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Cherthala"),
        ("Ambalappuzha", 454864, 109411,
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Ambalappuzha"),
        ("Kuttanad", 193007, 47416,
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Kuttanad"),
        ("Karthikappally", 406524, 104723,
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Karthikappally"),
        ("Chengannur", 197419, 53005,
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Chengannur"),
        ("Mavelikkara", 333318, 88631,
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Mavelikkara"),
    ]

    assert res["warnings"] == []
    assert res["counts"] == {
        "records": 30,
        "district_totals": 1,
        "geo_edge": 8,
        "geo_node": 9,
        "listing_item": 6,
        "subdistrict_population": 6,
        "census_districts": 1,
        "subdistricts": 6,
    }


def test_census_alappuzha_nodes_edges_and_links():
    res = parse_census_district(load("census_district_alappuzha.html"), CENSUS_ALAPPUZHA_URL)
    nodes = rows(res, "geo_node")
    assert [(n["id"], n["type"], n["name"]) for n in nodes] == [
        ("state:/india/villag/state/Kerala", "state", "Kerala"),
        ("district:/india/villag/Alappuzha", "district", "Alappuzha"),
        ("census_district:/india/census/district/Alappuzha",
         "census_district", "Alappuzha"),
        ("census_subdistrict:/india/census/subdistrict/Alappuzha/Cherthala",
         "census_subdistrict", "Cherthala"),
        ("census_subdistrict:/india/census/subdistrict/Alappuzha/Ambalappuzha",
         "census_subdistrict", "Ambalappuzha"),
        ("census_subdistrict:/india/census/subdistrict/Alappuzha/Kuttanad",
         "census_subdistrict", "Kuttanad"),
        ("census_subdistrict:/india/census/subdistrict/Alappuzha/Karthikappally",
         "census_subdistrict", "Karthikappally"),
        ("census_subdistrict:/india/census/subdistrict/Alappuzha/Chengannur",
         "census_subdistrict", "Chengannur"),
        ("census_subdistrict:/india/census/subdistrict/Alappuzha/Mavelikkara",
         "census_subdistrict", "Mavelikkara"),
    ]
    census_node = next(n for n in nodes if n["type"] == "census_district")
    assert census_node["canonical_url"] == CENSUS_ALAPPUZHA_URL
    assert census_node["parent_id"] is None
    assert census_node["attrs"]["crosswalk_district_id"] == "district:/india/villag/Alappuzha"
    assert census_node["attrs"]["crosswalk_state_id"] == "state:/india/villag/state/Kerala"

    edges = rows(res, "geo_edge")
    edge_keys = {(e["src_id"], e["dst_id"], e["rel"]) for e in edges}
    assert edge_keys == {
        ("state:/india/villag/state/Kerala",
         "district:/india/villag/Alappuzha", "has_district"),
        ("census_district:/india/census/district/Alappuzha",
         "district:/india/villag/Alappuzha", "census_of"),
        ("census_district:/india/census/district/Alappuzha",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Cherthala",
         "has_subdistrict"),
        ("census_district:/india/census/district/Alappuzha",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Ambalappuzha",
         "has_subdistrict"),
        ("census_district:/india/census/district/Alappuzha",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Kuttanad",
         "has_subdistrict"),
        ("census_district:/india/census/district/Alappuzha",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Karthikappally",
         "has_subdistrict"),
        ("census_district:/india/census/district/Alappuzha",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Chengannur",
         "has_subdistrict"),
        ("census_district:/india/census/district/Alappuzha",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Mavelikkara",
         "has_subdistrict"),
    }

    items = rows(res, "listing_item")
    assert [(i["section"], i["ordinal"], i["label"], i["href"], i["resolved_node_id"])
            for i in items] == [
        ("subdistricts", 1, "Cherthala",
         "https://www.onefivenine.com/india/census/subdistrict/Alappuzha/Cherthala",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Cherthala"),
        ("subdistricts", 2, "Ambalappuzha",
         "https://www.onefivenine.com/india/census/subdistrict/Alappuzha/Ambalappuzha",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Ambalappuzha"),
        ("subdistricts", 3, "Kuttanad",
         "https://www.onefivenine.com/india/census/subdistrict/Alappuzha/Kuttanad",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Kuttanad"),
        ("subdistricts", 4, "Karthikappally",
         "https://www.onefivenine.com/india/census/subdistrict/Alappuzha/Karthikappally",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Karthikappally"),
        ("subdistricts", 5, "Chengannur",
         "https://www.onefivenine.com/india/census/subdistrict/Alappuzha/Chengannur",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Chengannur"),
        ("subdistricts", 6, "Mavelikkara",
         "https://www.onefivenine.com/india/census/subdistrict/Alappuzha/Mavelikkara",
         "census_subdistrict:/india/census/subdistrict/Alappuzha/Mavelikkara"),
    ]


def test_census_murshidabad_totals_subdistricts_and_warning():
    res = parse_census_district(load("census_district_murshidabad.html"), CENSUS_MURSHIDABAD_URL)

    t = rows(res, "district_totals")[0]
    assert t["district_name"] == "Murshidabad"
    assert t["state_name"] == "West Bengal"
    assert t["total_population"] == 7103807
    assert t["total_male"] == 3627564
    assert t["total_female"] == 3476243
    assert t["rural_population"] == 5703115
    assert t["rural_male"] == 2917822
    assert t["rural_female"] == 2785293
    assert t["urban_population"] == 1400692
    assert t["urban_male"] == 709742
    assert t["urban_female"] == 690950

    subs = rows(res, "subdistrict_population")
    assert len(subs) == 26
    assert [
        (s["name"], s["total_population"], s["houses"], s["node_id"])
        for s in subs
    ] == [
        ("Farakka", 274111, 54005, "census_subdistrict:/india/census/subdistrict/Murshidabad/Farakka"),
        ("Samserganj", 284072, 51412, "census_subdistrict:/india/census/subdistrict/Murshidabad/Samserganj"),
        ("Suti - I", 179908, 36628, "census_subdistrict:/india/census/subdistrict/Murshidabad/Suti-_1a-I"),
        ("Suti - II", 278922, 53619, "census_subdistrict:/india/census/subdistrict/Murshidabad/Suti-_1a-II"),
        ("Raghunathganj - I", 195627, 39021, "census_subdistrict:/india/census/subdistrict/Murshidabad/Raghunathganj-_1a-I"),
        ("Raghunathganj - II", 265336, 50129, "census_subdistrict:/india/census/subdistrict/Murshidabad/Raghunathganj-_1a-II"),
        ("Lalgola", 335831, 70216, "census_subdistrict:/india/census/subdistrict/Murshidabad/Lalgola"),
        ("Sagardighi", 310461, 67889, "census_subdistrict:/india/census/subdistrict/Murshidabad/Sagardighi"),
        ("Bhagawangola - I", 202071, 45336, "census_subdistrict:/india/census/subdistrict/Murshidabad/Bhagawangola-_1a-I"),
        ("Bhagawangola - II", 158024, 37445, "census_subdistrict:/india/census/subdistrict/Murshidabad/Bhagawangola-_1a-II"),
        ("Raninagar - II", 190885, 44505, "census_subdistrict:/india/census/subdistrict/Murshidabad/Raninagar-_1a-II"),
        ("Jalangi", 252477, 60928, "census_subdistrict:/india/census/subdistrict/Murshidabad/Jalangi"),
        ("Domkal", 363976, 88520, "census_subdistrict:/india/census/subdistrict/Murshidabad/Domkal"),
        ("Raninagar - I", 189105, 45147, "census_subdistrict:/india/census/subdistrict/Murshidabad/Raninagar-_1a-I"),
        ("Murshidabad Jiaganj", 234565, 54029, "census_subdistrict:/india/census/subdistrict/Murshidabad/Murshidabad-Jiaganj"),
        ("Nabagram", 227586, 52954, "census_subdistrict:/india/census/subdistrict/Murshidabad/Nabagram"),
        ("Khargram", 273332, 65580, "census_subdistrict:/india/census/subdistrict/Murshidabad/Khargram"),
        ("Kandi", 220145, 48963, "census_subdistrict:/india/census/subdistrict/Murshidabad/Kandi"),
        ("Berhampore", 446887, 105958, "census_subdistrict:/india/census/subdistrict/Murshidabad/Berhampore"),
        ("Hariharpara", 257571, 62609, "census_subdistrict:/india/census/subdistrict/Murshidabad/Hariharpara"),
        ("Nawda", 226859, 53962, "census_subdistrict:/india/census/subdistrict/Murshidabad/Nawda"),
        ("Beldanga - I", 319322, 68499, "census_subdistrict:/india/census/subdistrict/Murshidabad/Beldanga-_1a-I"),
        ("Beldanga - II", 250458, 55268, "census_subdistrict:/india/census/subdistrict/Murshidabad/Beldanga-_1a-II"),
        ("Bharatpur - II", 176368, 39832, "census_subdistrict:/india/census/subdistrict/Murshidabad/Bharatpur-_1a-II"),
        ("Bharatpur - I", 172702, 40102, "census_subdistrict:/india/census/subdistrict/Murshidabad/Bharatpur-_1a-I"),
        ("Burwan", 257466, 60732, "census_subdistrict:/india/census/subdistrict/Murshidabad/Burwan"),
    ]

    # Subdistrict populations in this fixture sum to 6,544,067, not 7,103,807.
    assert res["warnings"] == [
        "subdistrict_population: population sum 6544067 != district total 7103807"
    ]
    assert res["counts"] == {
        "records": 110,
        "district_totals": 1,
        "geo_edge": 28,
        "geo_node": 29,
        "listing_item": 26,
        "subdistrict_population": 26,
        "census_districts": 1,
        "subdistricts": 26,
    }
    nodes = rows(res, "geo_node")
    assert len([n for n in nodes if n["type"] == "census_subdistrict"]) == 26
    assert len([e for e in rows(res, "geo_edge") if e["rel"] == "has_subdistrict"]) == 26


# ---------------------------------------------------------------------------
# State page
# ---------------------------------------------------------------------------

def test_state_kerala_districts_links_and_counts():
    res = parse_state_page(load("state_kerala.html"), STATE_KERALA_URL)

    nodes = rows(res, "geo_node")
    state_nodes = [n for n in nodes if n["type"] == "state"]
    assert len(state_nodes) == 1
    state = state_nodes[0]
    assert state["id"] == "state:/india/villag/state/Kerala"
    assert state["name"] == "Kerala"
    assert state["canonical_url"] == STATE_KERALA_URL
    assert state["parent_id"] is None
    assert state["attrs"] == {
        "capital": "Thiruvananthapuram",
        "capital_district_id": "district:/india/villag/Thiruvananthapuram",
    }

    districts = [n for n in nodes if n["type"] == "district"]
    expected_names = [
        "Alappuzha", "Ernakulam", "Idukki", "Kannur", "Kasaragod", "Kollam",
        "Kottayam", "Kozhikode", "Malappuram", "Palakkad", "Pathanamthitta",
        "Thiruvananthapuram", "Thrissur", "Wayanad",
    ]
    assert [d["name"] for d in districts] == expected_names
    assert [d["id"] for d in districts] == [
        "district:/india/villag/" + name for name in expected_names
    ]
    assert [d["canonical_url"] for d in districts] == [
        "https://www.onefivenine.com/india/villag/" + name
        for name in expected_names
    ]
    assert all(d["parent_id"] == state["id"] for d in districts)
    assert all(d["state_id"] == state["id"] for d in districts)
    assert all(d["district_id"] == d["id"] for d in districts)
    capital_nodes = [d for d in districts if d["attrs"].get("is_capital")]
    assert [(d["name"], d["attrs"]) for d in capital_nodes] == [
        ("Thiruvananthapuram",
         {"is_capital": True, "capital_title": "State capital"})
    ]

    edges = rows(res, "geo_edge")
    assert len(edges) == 14
    assert {(e["src_id"], e["dst_id"], e["rel"]) for e in edges} == {
        (state["id"], "district:/india/villag/" + name, "has_district")
        for name in expected_names
    }
    assert [e["ordinal"] for e in edges] == list(range(1, 15))
    assert edges[11]["attrs"] == {"is_capital": True}  # Thiruvananthapuram

    items = rows(res, "listing_item")
    assert len(items) == 14
    assert all(i["page_url"] == STATE_KERALA_URL for i in items)
    assert all(i["section"] == "districts" for i in items)
    assert [i["ordinal"] for i in items] == list(range(1, 15))
    assert [i["label"] for i in items] == expected_names
    assert [i["href"] for i in items] == [
        "https://www.onefivenine.com/india/villag/" + name
        for name in expected_names
    ]
    assert [i["resolved_node_id"] for i in items] == [
        "district:/india/villag/" + name for name in expected_names
    ]
    assert items[11]["raw"]["is_capital"] is True
    # Nav/header/footer/map links are not listed.
    assert not any("head" in (i["href"] or "") for i in items)
    assert all(i["href"].startswith("https://www.onefivenine.com/india/villag/")
               for i in items)

    assert res["warnings"] == []
    assert res["counts"] == {
        "records": 43,
        "geo_edge": 14,
        "geo_node": 15,
        "listing_item": 14,
        "districts": 14,
    }


# ---------------------------------------------------------------------------
# District page
# ---------------------------------------------------------------------------

def test_district_alappuzha_attrs_taluks_and_links():
    res = parse_district_page(load("district_alappuzha.html"), DISTRICT_ALAPPUZHA_URL)

    nodes = rows(res, "geo_node")
    state = next(n for n in nodes if n["type"] == "state")
    assert state["id"] == "state:/india/villag/state/Kerala"
    assert state["name"] == "Kerala"
    assert state["canonical_url"] == STATE_KERALA_URL

    district = next(n for n in nodes if n["type"] == "district")
    assert district["id"] == "district:/india/villag/Alappuzha"
    assert district["name"] == "Alappuzha"
    assert district["parent_id"] == "state:/india/villag/state/Kerala"
    assert district["state_id"] == "state:/india/villag/state/Kerala"
    assert district["district_id"] == "district:/india/villag/Alappuzha"
    assert district["canonical_url"] == DISTRICT_ALAPPUZHA_URL
    assert district["attrs"] == {
        "state": "Kerala",
        "division": "South Kerala",
        "head_quarters": "Alappuzha",
        "language": "Malayalam and Hindi, English,tamil, Konkani",
        "area_sq_km": 1414,
        "population": 2121943,
        "sex_ratio": 1100,
        "density_per_sq_km": 1501,
        "literacy_rate": 96.26,
        "elevation_min_m": 9,
        "elevation_max_m": 11,
        "elevation_text": "9 - 11 meters. Above Seal level",
        "pin_code_index": ["686XXX", "688XXX", "689XXX", "690XXX"],
        "vehicle_registration_numbers": ["KL-04", "KL-29", "KL-30", "KL-31", "KL-32"],
        "rto_offices": [
            "Alappuzha", "Chengannur", "Cherthala", "Kayamkulam", "Mavelikara",
        ],
        "timezone": "IST (UTC+5:30)",
        "latitude": 9.5,
        "longitude": 76.3,
        "capital": "Thiruvananthapuram",
        "capital_direction": "South",
        "distance_to_capital_km": 153,
        "population_rank_in_state": 9,
        "stated_districts_in_state": 14,
        "stated_taluks": 14,
        "stated_panchayats": 29,
        "stated_villages": 1014,
        "census_2011_population": 2121943,
        "census_2011_males": 1010449,
        "census_2011_females": 1111494,
        "census_2011_literates": 1403877,
        "census_2011_area_sq_km": 1414,
        "census_2011_literacy_rate": 96.26,
    }

    taluks = [n for n in nodes if n["type"] == "taluk"]
    expected_taluks = [
        "Alappuzha", "Ambalappuzha", "Aryad", "Bharanicavu", "Champakulam",
        "Chengannur", "Cherthala", "Harippad", "Kanjikkuzhy", "Karthikappally",
        "Kuttanad", "Mavelikkara", "Muthukulam", "Pattanakkad",
        "Thycattussery", "Veliyanad",
    ]
    assert [t["name"] for t in taluks] == expected_taluks
    assert [t["id"] for t in taluks] == [
        "taluk:/india/villag/Alappuzha/" + name for name in expected_taluks
    ]
    assert [t["canonical_url"] for t in taluks] == [
        "https://www.onefivenine.com/india/villag/Alappuzha/" + name
        for name in expected_taluks
    ]
    assert all(t["parent_id"] == district["id"] for t in taluks)
    assert all(t["district_id"] == district["id"] for t in taluks)
    assert all(t["state_id"] == state["id"] for t in taluks)
    assert all(t["taluk_id"] == t["id"] for t in taluks)
    assert taluks[0]["attrs"] == {
        "is_capital": True,
        "capital_title": "District capital",
    }
    assert all(t["attrs"] == {} for t in taluks[1:])

    edges = rows(res, "geo_edge")
    assert len(edges) == 20
    has_taluk = [e for e in edges if e["rel"] == "has_taluk"]
    assert len(has_taluk) == 16
    assert {(e["src_id"], e["dst_id"]) for e in has_taluk} == {
        (district["id"], "taluk:/india/villag/Alappuzha/" + name)
        for name in expected_taluks
    }
    assert has_taluk[0]["attrs"] == {"is_capital": True}
    assert has_taluk[0]["ordinal"] == 1
    assert any(e["src_id"] == state["id"] and e["dst_id"] == district["id"]
               and e["rel"] == "has_district" for e in edges)

    nearby_edges = [e for e in edges if e["rel"] == "nearby_district"]
    assert [(e["dst_id"], e["attrs"]) for e in nearby_edges] == [
        ("district:/india/villag/Kottayam", {"distance_km": 24}),
        ("district:/india/villag/Ernakulam", {"distance_km": 56}),
        ("district:/india/villag/Pathanamthitta", {"distance_km": 62}),
    ]

    items = rows(res, "listing_item")
    sections: dict[str, list[dict]] = {}
    for item in items:
        sections.setdefault(item["section"], []).append(item)
    assert set(sections) == {
        "taluks", "district_census", "village_list", "pin_codes",
        "nearby_cities", "nearby_airports", "nearby_districts",
        "nearby_rail_stations",
    }
    assert all(item["page_url"] == DISTRICT_ALAPPUZHA_URL for item in items)

    taluk_items = sections["taluks"]
    assert len(taluk_items) == 16
    assert [i["ordinal"] for i in taluk_items] == list(range(1, 17))
    assert [i["label"] for i in taluk_items] == expected_taluks
    assert [i["href"] for i in taluk_items] == [
        "https://www.onefivenine.com/india/villag/Alappuzha/" + name
        for name in expected_taluks
    ]
    assert [i["resolved_node_id"] for i in taluk_items] == [
        "taluk:/india/villag/Alappuzha/" + name for name in expected_taluks
    ]
    assert taluk_items[0]["raw"]["is_capital"] is True
    assert taluk_items[1]["raw"]["is_capital"] is False

    assert [(i["ordinal"], i["label"], i["href"], i["resolved_node_id"])
            for i in sections["district_census"]] == [
        (1, "Alappuzha District Census",
         "https://www.onefivenine.com/india/census/district/Alappuzha",
         "census_district:/india/census/district/Alappuzha"),
    ]
    assert [(i["ordinal"], i["label"], i["href"], i["resolved_node_id"])
            for i in sections["village_list"]] == [
        (1, "List of Villages in Alappuzha District",
         "https://www.onefivenine.com/india/VillagesInDistrict/Alappuzha", None),
    ]

    pins = sections["pin_codes"]
    assert len(pins) == 20
    assert [i["ordinal"] for i in pins] == list(range(1, 21))
    assert (pins[0]["label"], pins[0]["href"], pins[0]["resolved_node_id"],
            pins[0]["raw"]["locality"]) == (
        "690511", "https://www.onefivenine.com/india/pincode/690511",
        "pin:690511", "Muttom-alleppey",
    )
    assert (pins[-1]["label"], pins[-1]["href"], pins[-1]["resolved_node_id"],
            pins[-1]["raw"]["locality"]) == (
        "688004", "https://www.onefivenine.com/india/pincode/688004",
        "pin:688004", "Punnapra",
    )

    assert [(i["label"], i["href"], i["resolved_node_id"], i["raw"]["distance_km"])
            for i in sections["nearby_districts"]] == [
        ("Alappuzha", "https://www.onefivenine.com/india/villag/Alappuzha",
         "district:/india/villag/Alappuzha", 0),
        ("Kottayam", "https://www.onefivenine.com/india/villag/Kottayam",
         "district:/india/villag/Kottayam", 24),
        ("Ernakulam", "https://www.onefivenine.com/india/villag/Ernakulam",
         "district:/india/villag/Ernakulam", 56),
        ("Pathanamthitta", "https://www.onefivenine.com/india/villag/Pathanamthitta",
         "district:/india/villag/Pathanamthitta", 62),
    ]
    assert [(i["label"], i["href"], i["resolved_node_id"], i["raw"]["distance_km"])
            for i in sections["nearby_cities"]] == [
        ("Alappuzha", "https://www.onefivenine.com/india/city/Alappuzha",
         "city:/india/city/Alappuzha", 0),
        ("Kanjikkuzhi", "https://www.onefivenine.com/india/city/Kanjikkuzhi",
         "city:/india/city/Kanjikkuzhi", 14),
        ("Kottayam", "https://www.onefivenine.com/india/city/Kottayam",
         "city:/india/city/Kottayam", 24),
        ("Cherthala", "https://www.onefivenine.com/india/city/Cherthala",
         "city:/india/city/Cherthala", 25),
    ]
    assert [(i["label"], i["href"], i["resolved_node_id"], i["raw"]["distance_km"])
            for i in sections["nearby_airports"]] == [
        ("Kochi Airport", "https://www.onefivenine.com/india/Travel/AirPort/COK", None, 81),
        ("Trivandrum International Airport",
         "https://www.onefivenine.com/india/Travel/AirPort/TRV", None, 146),
        ("Peelamedu Airport",
         "https://www.onefivenine.com/india/Travel/AirPort/CJB", None, 209),
        ("Calicut Airport",
         "https://www.onefivenine.com/india/Travel/AirPort/CCJ", None, 209),
    ]
    assert [(i["label"], i["href"], i["resolved_node_id"], i["raw"]["distance_km"])
            for i in sections["nearby_rail_stations"]] == [
        ("Alappuzha Rail Way Station",
         "https://www.onefivenine.com/india/Rail/RailwayStation/ALLP",
         "station:ALLP", 3),
        ("Tumboli Rail Way Station",
         "https://www.onefivenine.com/india/Rail/RailwayStation/TMPY",
         "station:TMPY", 3.4),
        ("Kalavur Halt Rail Way Station",
         "https://www.onefivenine.com/india/Rail/RailwayStation/KAVR",
         "station:KAVR", 9.2),
        ("Ambalappuzha Rail Way Station",
         "https://www.onefivenine.com/india/Rail/RailwayStation/AMPA",
         "station:AMPA", 14),
    ]

    # No nav/header/footer/sidebar/ads/JS links leak into listing_item.
    for item in items:
        href = item["href"] or ""
        assert href.startswith("https://www.onefivenine.com/india/")
        assert "javascript" not in href.lower()
        assert "/head/" not in href
        assert "BusRouteStage" not in href

    assert res["warnings"] == ["taluks: stated 14 != parsed 16"]
    assert res["counts"] == {
        "records": 92,
        "geo_edge": 20,
        "geo_node": 18,
        "listing_item": 54,
        "districts": 1,
        "taluks": 16,
        "villages": 0,
        "village_list_links": 1,
        "district_census_links": 1,
        "pins": 20,
        "nearby_districts": 4,
        "nearby_cities": 4,
        "nearby_airports": 4,
        "nearby_rail_stations": 4,
    }
    assert len(res["records"]) == len(by_id(res))
