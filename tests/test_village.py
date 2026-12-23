"""Tests for the Tier-2 village detail parser (Alalpur + Cheriyanad)."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from onefivenine.parsers import parse_page

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / "tests" / "pages"
INDEX = json.loads((PAGES / "INDEX.json").read_text())


def _parse(fixture):
    url = INDEX[fixture]["final_url"]
    html = (PAGES / fixture).read_text(encoding="utf-8")
    res = parse_page("village_detail", html, url)
    assert res["status"] == "ok"
    by_id = {rid: d for rid, d in res["records"]}
    return res, by_id


def test_alalpur_all_fields():
    res, by_id = _parse("village_alalpur.html")
    c = res["counts"]
    assert c["geo_node"] == 4
    assert c["places"] == 61
    assert c["place_listing"] == 61
    assert c["poi_categories"] == 16
    assert c["polling_stations"] == 5
    assert c["health_centres"] == 3
    assert c["schools_near"] == 4
    assert c["colleges_near"] == 1
    assert c["nearby_villages"] == 5
    assert c["nearby_cities"] == 4
    assert c["highways"] == 3
    assert c["rivers"] == 6
    assert c["rail_stations"] == 3
    assert c["road_towns"] == 1
    assert res["warnings"] == []
    assert len({rid for rid, _ in res["records"]}) == len(res["records"])

    vd = next(d for d in by_id.values() if d.get("_table") == "village_detail")
    assert vd["name"] == "Alalpur"
    assert vd["site_village_id"] == "3300840"
    assert vd["lgd_code"] == "254875"
    assert vd["block_name"] == "Belaganj"
    assert vd["district"] == "Gaya"
    assert vd["state"] == "Bihar"
    assert vd["division"] == "Magadh"
    assert vd["elevation_m"] == 92
    assert vd["std_code"] == "0631"
    assert vd["assembly_constituency"] == "Belaganj"
    assert vd["mla"] == "Surendra Prasad Yadav"
    assert vd["parliament_constituency"] == "Gaya"
    assert vd["mp"] == "JITAN RAM MANJHI"
    assert vd["pin_code"] == "804403"
    assert vd["post_office"] == "Belaganj"
    assert vd["admin"]["revenue_block"] == "Belaganj"
    assert vd["admin"]["revenue_block_code"] == "1489"
    assert vd["admin"]["development_block_code"] == "1736"
    assert vd["admin"]["revenue_village_code"] == "254875"
    assert vd["admin"]["gram_panchayat"] == "Khaneta"
    assert vd["admin"]["local_body_code"] == "95491"
    assert vd["admin"]["panchayat_samiti"] == "Belaganj"
    assert vd["admin"]["zilla_parishad"] == "Gaya"
    assert vd["admin"]["wards"] == 15

    assert vd["languages"] == [
        {"language": "Hindi", "pct": 51.8},
        {"language": "Magadhi/Magahi", "pct": 38.1},
        {"language": "Urdu", "pct": 10.0},
    ]
    assert vd["politics_parties"] == ["JD(U)", "Hindustani Awam Morcha (Secular)", "RJD", "HAMS"]
    assert vd["highways"] == [
        {"name": "NH20", "distance_km": 55.4},
        {"name": "NH22", "distance_km": 6.6},
        {"name": "NH120", "distance_km": 14.4},
    ]
    assert vd["rivers"][0] == {"name": "Phalgu", "distance_km": 12.4}
    assert len(vd["rivers"]) == 6
    assert vd["nearby_villages"] == [
        {"name": "Pura", "distance_km": 2.0},
        {"name": "Noni", "distance_km": 2.0},
        {"name": "Law", "distance_km": 2.0},
        {"name": "Chora Bazidpur", "distance_km": 2.0},
        {"name": "Jagarnathpur", "distance_km": 3.0},
    ]
    assert vd["nearby_cities"] == ["Makhdumpur", "Gaya", "Jehanabad", "Rafiganj"]
    assert set(vd["borders"]) == {"Gaya", "Jehanabad", "Arwal"}
    assert len(vd["rail_stations"]) == 3
    assert vd["rail_stations"][0]["name"] == "Bela Railway Station"
    assert vd["polling_stations"] == [
        "Utkramit Madhya Vidyalay Birbal Bigha",
        "Utkramit Madhya Vidyalay Simara(left Side)",
        "Samudayik Vikas Bhavan Zahir Bigha",
        "Utkramit Urdu Madhya Vidyalay Amaraha Tola Navinagar Vaya Bhag",
        "Utkramit Madhya Vidyalay Suraundha",
    ]
    assert len(vd["health_centres"]) == 3
    assert vd["health_centres"][0] == "Aphc Paibigha"
    assert vd["road_towns"] == ["Gaya"]

    vnode = by_id["village:/india/villages/Gaya/Belaganj/Alalpur"]
    assert vnode["type"] == "village"
    assert vnode["name"] == "Alalpur"
    assert vnode["lgd_code"] == "254875"
    assert vnode["parent_id"] == "taluk:/india/villag/Gaya/Belaganj"
    assert vnode["state_id"] == "state:/india/villag/state/Bihar"
    assert vnode["district_id"] == "district:/india/villag/Gaya"
    assert by_id["taluk:/india/villag/Gaya/Belaganj"]["name"] == "Belaganj"

    sections = Counter(d["section"] for d in by_id.values() if d.get("_table") == "listing_item")
    assert sections["poi:busstops"] == 4
    assert sections["poi:atms"] == 4
    assert sections["poi:hotels"] == 5
    assert sections["poi:restaurants"] == 5
    assert sections["poi:schools"] == 5
    assert sections["polling_stations"] == 5
    assert sections["health_centres"] == 3
    assert sections["schools_near"] == 4
    assert sections["colleges_near"] == 1
    assert sections["linked_villages"] == 6

    pl = [d for d in by_id.values() if d.get("_table") == "place_listing"]
    assert len(pl) == 61
    cats = Counter(d["category"] for d in pl)
    assert cats["busstops"] == 4
    assert cats["hotels"] == 5
    assert cats["restaurants"] == 5
    assert len(cats) == 16

    edges = [d for d in by_id.values() if d.get("_table") == "geo_edge"]
    rels = Counter(d["rel"] for d in edges)
    assert rels["has_poi"] == 61
    assert rels["more_listing"] == 15
    assert rels["linked_village"] == 6
    assert rels["has_polling_booth"] == 5
    assert rels["nearby_highway"] == 3
    assert rels["nearby_river"] == 6
    assert rels["nearby_village"] == 5
    assert rels["nearby_city"] == 4
    assert rels["border_district"] == 3
    assert rels["nearby_rail_station"] == 3

    # place detail link preserved on a known POI
    srzoo = next(d for d in by_id.values() if d.get("_table") == "place" and d.get("name") == "Srzoo")
    assert srzoo["place_id"]


def test_cheriyanad_fields_and_sub_villages():
    res, by_id = _parse("village_cheriyanad.html")
    vd = next(d for d in by_id.values() if d.get("_table") == "village_detail")
    assert vd["name"] == "Cheriyanad"
    assert vd["local_name"] == "ചെറിയനാട്"
    assert vd["site_village_id"] == "68359"
    assert vd["lgd_code"] == "628274"
    assert vd["taluk_name"] == "Chengannur"
    assert vd["district"] == "Alappuzha"
    assert vd["state"] == "Kerala"
    assert vd["division"] == "South Kerala"
    assert vd["elevation_m"] == 21
    assert vd["std_code"] == "0469"
    assert vd["assembly_constituency"] == "Chengannur"
    assert vd["mla"] == "Saji Cherian"
    assert vd["parliament_constituency"] == "Mavelikkara"
    assert vd["mp"] == "KODIKUNNIL SURESH"
    assert vd["pin_code"] == "690104"
    assert vd["post_office"] == "Cherukole"
    assert vd["gram_panchayat"] == "Cheriyanad"
    assert vd["highways"] == [
        {"name": "NH183A", "distance_km": 18.8},
        {"name": "NH183", "distance_km": 17.5},
        {"name": "NH66", "distance_km": 24.5},
    ]
    assert len(vd["rail_stations"]) == 2
    assert vd["rail_stations"][0]["name"] == "Cheriyanad Railway Station"
    sections = Counter(d["section"] for d in by_id.values() if d.get("_table") == "listing_item")
    assert sections["sub_villages"] == 6
    assert sections["colleges_near"] == 5
    assert sections["schools_near"] == 4
    rels = Counter(d["rel"] for d in by_id.values() if d.get("_table") == "geo_edge")
    assert rels["sub_village"] == 6
    assert rels["has_poi"] == 61
    assert res["warnings"] == []


def test_village_page_without_lgd_code_is_not_empty():
    """Some valid village pages omit the LGD Code row; they must still parse."""
    html = '''<html><head><title>Warishpur Village, Kanpur Dehat District, Uttar Pradesh</title></head><body>
    <input type="hidden" name="villageId" value="2633225" />
    <div class="boxinside2"><span class="bodytextGreenBold">Village Name :</span> Warishpur ( वारीशपुर ) <br>
    <span class="bodytextGreenBold">Tehsil Name</span> : Malasa<br>
    <span class="bodytextGreenBold">District</span> : Kanpur Dehat<br>
    <span class="bodytextGreenBold">State</span> : Uttar Pradesh<br></div>
    <div class="lgd-admin"><div class="lgd-admin-title">Administration</div></div></body></html>'''
    url = "https://www.onefivenine.com/india/villages/Kanpur-Dehat/Malasa/Warishpur"
    res = parse_page("village_detail", html, url)
    assert res["status"] == "ok", res.get("reason")
    vd = next(d for _, d in res["records"] if d.get("_table") == "village_detail")
    assert vd["name"] == "Warishpur"
    assert vd["local_name"] == "वारीशपुर"
    assert vd["site_village_id"] == "2633225"
    assert vd["taluk_name"] == "Malasa"
    assert vd["district"] == "Kanpur Dehat"
    assert vd["state"] == "Uttar Pradesh"
    assert vd["lgd_code"] is None


def test_blank_constituency_names_are_none():
    # Some Arunachal pages leave the constituency name empty, so the link text is
    # only the suffix. That used to come through as the literal suffix string.
    fixture = "village_alalpur.html"
    html = (PAGES / fixture).read_text(encoding="utf-8")
    html = html.replace("Belaganj assembly constituency", "assembly constituency")
    html = html.replace("Gaya parliamentary constituency", "parliamentary constituency")
    res = parse_page("village_detail", html, INDEX[fixture]["final_url"])
    vd = next(d for _, d in res["records"] if d.get("_table") == "village_detail")
    assert vd["assembly_constituency"] is None
    assert vd["parliament_constituency"] is None


def test_town_name_page_parses_as_village():
    """Circle HQs and census towns use the village page with "Town Name" instead
    of "Village Name". They used to be dropped as soft 404s."""
    html = '''<html><head><title>Sampletown Town, Somedistrict District, Somestate</title></head><body>
    <input type="hidden" name="villageId" value="1234567" />
    <div class="boxinside2"><span class="bodytextGreenBold">Town Name :</span> Sampletown ( सैंपलटाउन ) <br>
    <span class="bodytextGreenBold">LGD Code</span> : 999999<br>
    <span class="bodytextGreenBold">District</span> : Somedistrict<br>
    <span class="bodytextGreenBold">State</span> : Somestate<br></div>
    <div class="lgd-admin"><div class="lgd-admin-title">Administration</div></div></body></html>'''
    url = "https://www.onefivenine.com/india/villages/Somedistrict/Somecircle/Sampletown"
    res = parse_page("village_detail", html, url)
    assert res["status"] == "ok", res.get("reason")
    vd = next(d for _, d in res["records"] if d.get("_table") == "village_detail")
    assert vd["name"] == "Sampletown"
    assert vd["local_name"] == "सैंपलटाउन"
    assert vd["lgd_code"] == "999999"
    assert vd["page_label"] == "town"


def test_village_page_label_is_village():
    res, by_id = _parse("village_alalpur.html")
    vd = next(d for d in by_id.values() if d.get("_table") == "village_detail")
    assert vd["page_label"] == "village"


def test_locality_name_page_parses_with_label():
    html = '''<html><head><title>Sector 99 Locality, Somedistrict District, Somestate</title></head><body>
    <input type="hidden" name="villageId" value="7654321" />
    <div class="boxinside2"><span class="bodytextGreenBold">Locality Name :</span> Sector 99 <br>
    <span class="bodytextGreenBold">District</span> : Somedistrict<br>
    <span class="bodytextGreenBold">State</span> : Somestate<br></div>
    <p>Nearby: see Village Name lookup</p></body></html>'''
    url = "https://www.onefivenine.com/india/villages/Somedistrict/Somedistrict/Sector-99"
    res = parse_page("village_detail", html, url)
    assert res["status"] == "ok", res.get("reason")
    vd = next(d for _, d in res["records"] if d.get("_table") == "village_detail")
    assert vd["name"] == "Sector 99"
    assert vd["page_label"] == "locality"


def test_blank_sarpanch_does_not_take_next_label():
    # A blank Sarpanch row followed by the PIN lookup form used to store
    # "PinCode :" as the sarpanch's name (about 200k villages nationally).
    html = '''<html><head><title>Someplace Village, Somedistrict District, Somestate</title></head><body>
    <input type="hidden" name="villageId" value="1111111" />
    <div class="boxinside2"><span class="bodytextGreenBold">Village Name :</span> Someplace <br>
    <span class="bodytextGreenBold">District</span> : Somedistrict<br>
    <span class="bodytextGreenBold">State</span> : Somestate<br>
    <span class="bodytextGreenBold">Sarpanch Name</span> : <br>
    Update Sarpanch Name<br>
    Enter Sarpanch Name : <br>
    Update<br>
    Enter Pin Code<br>
    Enter Pin code or Post Office Name<br>
    PinCode : <br>
    Post Office Name : <br>
    Retrieve<br></div></body></html>'''
    url = "https://www.onefivenine.com/india/villages/Somedistrict/Someblock/Someplace"
    res = parse_page("village_detail", html, url)
    vd = next(d for _, d in res["records"] if d.get("_table") == "village_detail")
    assert not vd["sarpanch"], vd["sarpanch"]


def test_city_page_and_parent_city_row_on_locality():
    city = '''<html><head><title>Bigcity (बिगसिटी) City, Bigcity District, Somestate</title></head><body>
    <input type="hidden" name="villageId" value="2222222" />
    <div class="boxinside2"><span class="bodytextGreenBold">City Name :</span> Bigcity ( बिगसिटी ) <br>
    <span class="bodytextGreenBold">City Name</span> : Bigcity<br>
    <span class="bodytextGreenBold">District</span> : Bigcity<br></div></body></html>'''
    res = parse_page("village_detail", city, "https://www.onefivenine.com/india/villages/Bigcity/Bigcity/Bigcity")
    assert res["status"] == "ok", res.get("reason")
    vd = next(d for _, d in res["records"] if d.get("_table") == "village_detail")
    assert (vd["name"], vd["page_label"]) == ("Bigcity", "city")

    loc = '''<html><head><title>Sector 7 Locality, Bigcity District, Somestate</title></head><body>
    <input type="hidden" name="villageId" value="3333333" />
    <div class="boxinside2"><span class="bodytextGreenBold">Locality Name :</span> Sector 7 <br>
    <span class="bodytextGreenBold">City Name</span> : Bigcity<br>
    <span class="bodytextGreenBold">District</span> : Bigcity<br></div></body></html>'''
    res = parse_page("village_detail", loc, "https://www.onefivenine.com/india/villages/Bigcity/Bigcity/Sector-7")
    vd = next(d for _, d in res["records"] if d.get("_table") == "village_detail")
    assert (vd["name"], vd["page_label"]) == ("Sector 7", "locality")
    assert vd["identity"]["city_name"] == "Bigcity"
