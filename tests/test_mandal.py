"""Tests for the Tier-1 taluk/mandal hub page parser."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from onefivenine.parsers.mandal import parse_mandal

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / "tests" / "pages"
INDEX = json.loads((PAGES / "INDEX.json").read_text())


def _parse(fixture: str):
    url = INDEX[fixture]["final_url"]
    html = (PAGES / fixture).read_text(encoding="utf-8")
    result = parse_mandal(html, url)
    by_table = {}
    by_id = {}
    for rid, data in result["records"]:
        by_table.setdefault(data["_table"], []).append((rid, data))
        by_id[rid] = data
    return result, by_table, by_id


def test_chengannur_counts_and_nodes():
    res, bt, by_id = _parse("mandal_chengannur.html")
    c = res["counts"]
    assert c["village_links_official_village"] == 11
    assert c["village_links_other_village"] == 1
    assert c["village_links_hamlet"] == 102
    assert c["village_links_locality"] == 2
    assert c["pin_codes"] == 15
    assert c["banks"] == 4
    assert c["colleges_listed"] == 5
    assert c["schools_listed"] == 8
    assert c["poi_rows"] == 43
    assert c["companies"] == 10
    assert c["llps"] == 4
    assert c["tourist_places"] == 5
    assert res["warnings"] == []
    assert len({rid for rid, _ in res["records"]}) == len(res["records"])

    assert by_id["state:/india/villag/state/Kerala"]["name"] == "Kerala"
    assert by_id["district:/india/villag/Alappuzha"]["parent_id"] == "state:/india/villag/state/Kerala"
    taluk = by_id["taluk:/india/villag/Alappuzha/Chengannur"]
    assert taluk["name"] == "Chengannur"
    assert taluk["parent_id"] == "district:/india/villag/Alappuzha"
    assert taluk["attrs"]["admin_unit"] == "Taluk"
    assert taluk["attrs"]["site_mandal_id"] == "2832"

    cheriyanad = by_id["village:/india/villages/Alappuzha/Chengannur/Cheriyanad"]
    assert cheriyanad["kind"] == "official_village"
    assert cheriyanad["parent_id"] == "taluk:/india/villag/Alappuzha/Chengannur"
    assert cheriyanad["canonical_url"] == "https://www.onefivenine.com/india/villages/Alappuzha/Chengannur/Cheriyanad"
    assert by_id["village:/india/villages/Alappuzha/Chengannur/Budhannoor"]["kind"] == "other_village"
    assert by_id["village:/india/villages/Alappuzha/Chengannur/Budhanoor"]["kind"] == "hamlet"
    assert by_id["village:/india/villages/Alappuzha/Chengannur/Kizhakke-Nada"]["kind"] == "locality"


def test_chengannur_edges_attrs_and_listings():
    res, bt, by_id = _parse("mandal_chengannur.html")
    edges = {rid: d for rid, d in bt["geo_edge"]}
    rels = Counter(d["rel"] for d in edges.values())
    assert rels["has_pin"] == 15
    assert rels["has_bank"] == 4
    assert rels["has_poi"] == 38
    assert rels["nearby_taluks"] == 4
    assert rels["nearby_tourist_place"] == 5

    pin_edge = next(d for d in edges.values() if d["dst_id"] == "pin:689126")
    assert pin_edge["rel"] == "has_pin"
    assert pin_edge["attrs"]["place"] == "Ala (Alappuzha)"

    bank_edge = next(d for d in edges.values() if d["dst_id"] == "bank:CNRB0002913")
    assert bank_edge["attrs"] == {"branch_name": "Canara Bank, Madanganj,kishangarh", "micr": "305015201"}

    taluk = by_id["taluk:/india/villag/Alappuzha/Chengannur"]
    assert taluk["attrs"]["demographics"] == {
        "total_population": 205244,
        "houses": 49245,
        "villages_count": 115,
        "panchayats_count": 11,
        "males": 96881,
        "females": 108363,
        "urban_population": 25397,
        "rural_population": 179847,
    }
    assert taluk["attrs"]["languages"] == [{"language": "Malayalam", "pct": 99.2}]
    pol = taluk["attrs"]["politics"]
    assert pol["assembly_constituency"] == "Chengannur"
    assert pol["mla"] == "Saji Cherian"
    assert pol["mla_party"] == "Communist Party of India (Marxist)"
    assert pol["parliament_constituency"] == "Mavelikkara"
    assert pol["mp"] == "KODIKUNNIL SURESH"

    sections = Counter(d["section"] for _, d in bt["listing_item"])
    assert sections["villages.official"] == 11
    assert sections["villages.hamlets"] == 102
    assert sections["pin_codes"] == 15
    assert sections["banks"] == 4
    assert sections["colleges_directory"] == 5
    assert sections["schools_directory"] == 8
    assert sections["companies"] == 10
    assert sections["llps"] == 4
    assert sections["poi:ATMs"] == 4
    assert sections["hotels_nearby"] == 5

    # specific content preserved
    labels = {(d["section"], d["label"]) for _, d in bt["listing_item"]}
    assert ("colleges_directory", "Sree Narayana College") in labels
    assert ("schools_directory", "Govt.hss Angadical South") in labels
    assert ("companies", "DR.K.M.CHERIAN INSTITUTE OF MEDICAL SCIENCES PRIVATE LIMITED") in labels
    assert ("llps", "2 INFINITY LOGISTICS LLP") in labels
    assert ("poi:ATMs", "SBI ATM") in labels


def test_boath_counts():
    res, bt, by_id = _parse("mandal_boath.html")
    c = res["counts"]
    assert c["village_links_official_village"] == 29
    assert c["village_links_other_village"] == 4
    assert c["village_links_hamlet"] == 26
    assert c["pin_codes"] == 2
    assert c["banks"] == 0
    assert c["colleges_listed"] == 1
    assert c["schools_listed"] == 8
    assert c["poi_rows"] == 40
    assert res["warnings"] == []
    taluk = by_id["taluk:/india/villag/Adilabad/Boath"]
    assert taluk["name"] == "Boath"
    assert taluk["attrs"]["admin_unit"] == "Mandal"
    assert taluk["attrs"]["demographics"]["total_population"] == 42766
    assert taluk["attrs"]["demographics"]["villages_count"] == 50
    assert by_id["state:/india/villag/state/Telangana"]["name"] == "Telangana"
    assert by_id["district:/india/villag/Adilabad"]["name"] == "Adilabad"


def test_raghunathpur_canonical_url_and_no_empty_warning():
    res, bt, by_id = _parse("mandal_raghunathpur.html")
    c = res["counts"]
    assert c["village_links_official_village"] == 107
    assert c["village_links_other_village"] == 3
    assert c["village_links_hamlet"] == 0
    assert c["village_links_locality"] == 0
    assert c["pin_codes"] == 4
    assert c["colleges_listed"] == 3
    assert c["schools_listed"] == 8
    assert res["warnings"] == []
    # fixture saved at the final URL after redirect (old sitemap URL was Raghunathpur_1aIi)
    taluk = by_id["taluk:/india/villag/Purulia/Raghunathpur-_1a-II"]
    assert taluk["name"] == "Raghunathpur - Ii"
    assert taluk["attrs"]["admin_unit"] == "Block"
    assert by_id["state:/india/villag/state/West-Bengal"]["name"] == "West Bengal"
    assert by_id["district:/india/villag/Purulia"]["name"] == "Purulia"


@pytest.mark.parametrize("fixture", ["mandal_chengannur.html", "mandal_boath.html", "mandal_raghunathpur.html"])
def test_registry_dispatch(fixture):
    from onefivenine.parsers import parse_page

    url = INDEX[fixture]["final_url"]
    html = (PAGES / fixture).read_text(encoding="utf-8")
    res = parse_page("mandal", html, url)
    assert res["counts"]["geo_node"] > 0


MAP_PAGE = '''<html><head><title>Somemandal Mandal</title></head><body>
<h3>List Of Localities in Somemandal</h3>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" class="smap" viewBox="0 0 480 462">
<path class="outer t-district" d="M0 0L480 0 480 462Z"/>
<path class="focus t-mandal" d="M10 10L100 10 100 100Z"/>
<a href="/india/villages/Somedistrict/Somemandal/Alpha" xlink:href="/india/villages/Somedistrict/Somemandal/Alpha"><title>Alpha village</title><path class="seg t-village" d="M10 10L50 10 50 50Z"/></a>
<a href="/india/villages/Somedistrict/Somemandal/Alpha"><text class="seg-label t-village" x="30.5" y="25">Alpha</text></a>
<a href="/india/villages/Somedistrict/Somemandal/Beta"><title>Beta village</title><path class="seg t-village" d="M50 10L100 10 100 50Z"/></a>
<a href="/india/villag/Somedistrict/Othermandal"><path class="ctx t-mandal" d="M100 10L200 10 200 100Z"/></a>
<a href="/india/villag/Somedistrict/Othermandal"><text class="ctx-label" x="150" y="50">Othermandal</text></a>
<text class="smap-credit" x="474" y="456">onefivenine.com</text>
</svg></body></html>'''


def test_mandal_map_shapes_and_localities_heading():
    from onefivenine.parsers import parse_page
    url = "https://www.onefivenine.com/india/villag/Somedistrict/Somemandal"
    res = parse_page("mandal", MAP_PAGE, url)
    assert res["status"] == "ok", res.get("reason")
    shapes = [d for _, d in res["records"] if d.get("_table") == "map_shape"]
    by_kind = Counter(d["kind"] for d in shapes)
    assert by_kind == {"village": 2, "mandal": 1, "neighbour_mandal": 1, "district_outline": 1}
    alpha = next(d for d in shapes if d["name"] == "Alpha")
    assert alpha["target_url"].endswith("/india/villages/Somedistrict/Somemandal/Alpha")
    assert (alpha["label_x"], alpha["label_y"]) == (30.5, 25.0)
    assert alpha["viewbox"] == "0 0 480 462"
    assert alpha["path"].startswith("M10 10")
    beta = next(d for d in shapes if d["name"] == "Beta")
    assert beta["label_x"] is None
    other = next(d for d in shapes if d["kind"] == "neighbour_mandal")
    assert other["label_x"] == 150.0
    assert len({d["id"] for d in shapes}) == len(shapes)
