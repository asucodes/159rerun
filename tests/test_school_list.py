"""Tests for the Tier-1 mandal school/college list parser."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from onefivenine.parsers.school_list import parse_school_list

PAGES = Path(__file__).parent / "pages"

CAMPBELL_SCHOOLS_URL = (
    "https://www.onefivenine.com/india/info/Campbell-Bay_1_Mandal_Schools.html"
)
DIGLIPUR_SCHOOLS_URL = (
    "https://www.onefivenine.com/india/info/Diglipur_2_Mandal_Schools.html"
)
CAMPBELL_COLLEGES_URL = (
    "https://www.onefivenine.com/india/info/Campbell-Bay_1_Mandal_Colleges.html"
)


def _parse(filename: str, url: str) -> dict:
    html = (PAGES / filename).read_text(encoding="utf-8", errors="replace")
    return parse_school_list(html, url)


def _by_table(result: dict, table: str) -> list[tuple[str, dict]]:
    return [(rid, data) for rid, data in result["records"] if data["_table"] == table]


def test_campbell_bay_schools_exact():
    result = _parse("school_list_campbell_bay.html", CAMPBELL_SCHOOLS_URL)

    assert result["counts"] == {
        "rows": 2,
        "records": 2,
        "schools": 2,
        "colleges": 0,
        "edges": 2,
        "listing_items": 2,
        "duplicates": 0,
    }
    assert result["warnings"] == []
    assert Counter(d["_table"] for _, d in result["records"]) == {
        "school": 2,
        "geo_edge": 2,
        "listing_item": 2,
    }

    schools = _by_table(result, "school")
    assert schools == [
        (
            "school:2000011",
            {
                "_table": "school",
                "id": "school:2000011",
                "name": "Gsss Vijay Nagar",
                "state": "Andaman & Nicobar Islands",
                "district": "Nicobars",
                "taluk": "Campbell Bay",
                "village": None,
                "pin": "744302",
                "post_office": "Campbelbay",
                "address": (
                    "Vijay Nagar , Campbell Bay , Nicobars , Andaman & Nicobar "
                    "Islands . Pin- 744302 , Post - Campbelbay"
                ),
                "url": (
                    "https://www.onefivenine.com/india/school/"
                    "gsss-vijay-nagar_2000011_School.html"
                ),
                "page_url": CAMPBELL_SCHOOLS_URL,
            },
        ),
        (
            "school:2000007",
            {
                "_table": "school",
                "id": "school:2000007",
                "name": "Gms Govind Nagar",
                "state": "Andaman & Nicobar Islands",
                "district": "Nicobars",
                "taluk": "Campbell Bay",
                "village": None,
                "pin": "744302",
                "post_office": "Campbelbay",
                "address": (
                    "Govindnagar , Campbell Bay , Nicobars , Andaman & Nicobar "
                    "Islands . Pin- 744302 , Post - Campbelbay"
                ),
                "url": (
                    "https://www.onefivenine.com/india/school/"
                    "gms-govind-nagar_2000007_School.html"
                ),
                "page_url": CAMPBELL_SCHOOLS_URL,
            },
        ),
    ]

    edges = _by_table(result, "geo_edge")
    assert [d["src_id"] for _, d in edges] == [
        "taluk:/india/villag/Nicobars/Campbell-Bay"
    ] * 2
    assert [d["dst_id"] for _, d in edges] == ["school:2000011", "school:2000007"]
    assert [d["rel"] for _, d in edges] == ["has_school", "has_school"]
    assert [d["ordinal"] for _, d in edges] == [0, 1]
    assert all(d["page_url"] == CAMPBELL_SCHOOLS_URL for _, d in edges)

    listings = _by_table(result, "listing_item")
    assert [d["ordinal"] for _, d in listings] == [0, 1]
    assert [d["label"] for _, d in listings] == [
        "Gsss Vijay Nagar",
        "Gms Govind Nagar",
    ]
    assert all(d["section"] == "schools" for _, d in listings)
    assert all(d["page_url"] == CAMPBELL_SCHOOLS_URL for _, d in listings)
    assert [d["resolved_node_id"] for _, d in listings] == [
        "school:2000011",
        "school:2000007",
    ]
    assert all(d["raw"]["pin"] == "744302" for _, d in listings)
    assert all(d["raw"]["post_office"] == "Campbelbay" for _, d in listings)


EXPECTED_DIGLIPUR = [
    ("school:2000055", "Gmsss Sita Nagar", "Diglipur",
     "gmsss-sita-nagar_2000055_School.html"),
    ("school:2000111", "Ms Vkv Zilla Parishad", None,
     "ms-vkv-zilla-parishad_2000111_School.html"),
    ("school:2000108", "Gss Durgapur", None,
     "gss-durgapur_2000108_School.html"),
    ("school:2000104", "Gps Shanti Nagar", None,
     "gps-shanti-nagar_2000104_School.html"),
    ("school:2000062", "Gms Ganesh Nagar", "Keralapuram (Rv)",
     "gms-ganesh-nagar_2000062_School.html"),
    ("school:2000071", "Gss Paschim Sagar", "Kishori Nagar (Rv)",
     "gss-paschim-sagar_2000071_School.html"),
    ("school:2000086", "Gms Shyam Nagar", None,
     "gms-shyam-nagar_2000086_School.html"),
    ("school:2000109", "Gss Parangara", None,
     "gss-parangara_2000109_School.html"),
    ("school:2000105", "Gps Smith Island", None,
     "gps-smith-island_2000105_School.html"),
    ("school:2000056", "Gsss Diglipur", "Diglipur",
     "gsss-diglipur_2000056_School.html"),
    ("school:2000080", "Gss Shibpur", "Shibpur (Rv)",
     "gss-shibpur_2000080_School.html"),
    ("school:2000079", "Gss Ram Nagar-1", "Ramnagar (Rv)",
     "gss-ram-nagar_1a1_2000079_School.html"),
    ("school:2000060", "Gsss Kalighat", "Kalighat (Rv)",
     "gsss-kalighat_2000060_School.html"),
    ("school:2000073", "Gss Laxmipur", "Laxmipur (Rv)",
     "gss-laxmipur_2000073_School.html"),
    ("school:2000110", "Gsss Swarajgram", None,
     "gsss-swarajgram_2000110_School.html"),
    ("school:2000087", "Gms Sita Nagar", None,
     "gms-sita-nagar_2000087_School.html"),
    ("school:2000074", "Gms Madhupur-1", "Madhupur (Rv)",
     "gms-madhupur_1a1_2000074_School.html"),
    ("school:2000084", "Gss Subash Gram", "Subhashgram (Rv)",
     "gss-subash-gram_2000084_School.html"),
    ("school:2000072", "Gsss Kishorinagar", "Kishori Nagar (Rv)",
     "gsss-kishorinagar_2000072_School.html"),
    ("school:2000076", "Gms Nabagram", "Nabagram (Rv)",
     "gms-nabagram_2000076_School.html"),
    ("school:2000068", "Gss Keralapuram", "Keralapuram (Rv)",
     "gss-keralapuram_2000068_School.html"),
]


def test_diglipur_schools_exact():
    result = _parse("school_list_diglipur.html", DIGLIPUR_SCHOOLS_URL)

    assert result["counts"] == {
        "rows": 21,
        "records": 21,
        "schools": 21,
        "colleges": 0,
        "edges": 21,
        "listing_items": 21,
        "duplicates": 0,
    }
    assert result["warnings"] == []
    assert Counter(d["_table"] for _, d in result["records"]) == {
        "school": 21,
        "geo_edge": 21,
        "listing_item": 21,
    }

    schools = _by_table(result, "school")
    assert [rid for rid, _ in schools] == [x[0] for x in EXPECTED_DIGLIPUR]
    for (_rid, data), (exp_id, exp_name, exp_village, exp_slug) in zip(
        schools, EXPECTED_DIGLIPUR
    ):
        assert data["id"] == exp_id
        assert data["name"] == exp_name
        assert data["village"] == exp_village
        assert data["state"] == "Andaman & Nicobar Islands"
        assert data["district"] == "North And Middle Andaman"
        assert data["taluk"] == "Diglipur"
        assert data["pin"] == "744202"
        assert data["post_office"] == "Diglipur"
        assert data["url"] == (
            f"https://www.onefivenine.com/india/school/{exp_slug}"
        )
        assert data["page_url"] == DIGLIPUR_SCHOOLS_URL
        assert data["address"].endswith("Pin- 744202 , Post - Diglipur")

    edges = _by_table(result, "geo_edge")
    assert len(edges) == 21
    assert all(
        d["src_id"] == "taluk:/india/villag/North-And-Middle-Andaman/Diglipur"
        for _, d in edges
    )
    assert [d["dst_id"] for _, d in edges] == [x[0] for x in EXPECTED_DIGLIPUR]
    assert all(d["rel"] == "has_school" for _, d in edges)
    assert [d["ordinal"] for _, d in edges] == list(range(21))

    listings = _by_table(result, "listing_item")
    assert len(listings) == 21
    assert [d["ordinal"] for _, d in listings] == list(range(21))
    assert [d["label"] for _, d in listings] == [x[1] for x in EXPECTED_DIGLIPUR]
    assert [d["resolved_node_id"] for _, d in listings] == [
        x[0] for x in EXPECTED_DIGLIPUR
    ]
    assert all(d["section"] == "schools" for _, d in listings)
    assert all(d["href"].startswith("https://www.onefivenine.com/india/school/")
               for _, d in listings)


def test_campbell_bay_colleges_empty_exact():
    result = _parse("college_list_campbell_bay.html", CAMPBELL_COLLEGES_URL)

    assert result["counts"] == {
        "rows": 0,
        "records": 0,
        "schools": 0,
        "colleges": 0,
        "edges": 0,
        "listing_items": 0,
        "duplicates": 0,
    }
    assert result["records"] == []
    assert result["warnings"] == []


def test_detects_college_list_and_emits_college_rows():
    html = """
    <html><body>
      <div class="bcrumb_item_arr"><table><tr>
        <td><a href="/village.dont?method=displayCountry">India</a></td>
        <td><a href="/india/villag/state/Kerala">Kerala</a></td>
        <td><a href="/india/villag/Alappuzha">Alappuzha</a></td>
        <td><a href="/india/villag/Alappuzha/Chengannur">Chengannur</a></td>
      </tr></table></div>
      <h2>List of Colleges In Chengannur</h2>
      <div class="list_row"><div class="list_item">
        <h2><a href="/india/college/sn-college_12345_College.html">
          SN College
        </a></h2>
        <br>Kerala/Alappuzha
        <br>Chengannur , Alappuzha , Kerala . Pin- 689121 , Post - Chengannur
      </div></div>
    </body></html>
    """
    url = "https://www.onefivenine.com/india/info/Chengannur_2832_Mandal_Colleges.html"
    result = parse_school_list(html, url)

    assert result["warnings"] == []
    assert result["counts"]["colleges"] == 1
    assert result["counts"]["schools"] == 0
    college = _by_table(result, "college")[0]
    assert college[0] == "college:12345"
    assert college[1]["name"] == "SN College"
    assert college[1]["state"] == "Kerala"
    assert college[1]["district"] == "Alappuzha"
    assert college[1]["taluk"] == "Chengannur"
    assert college[1]["pin"] == "689121"
    assert college[1]["post_office"] == "Chengannur"
    edge = _by_table(result, "geo_edge")[0][1]
    assert edge["dst_type"] == "college"
    assert edge["dst_id"] == "college:12345"
    assert edge["rel"] == "has_college"
    assert edge["src_id"] == "taluk:/india/villag/Alappuzha/Chengannur"
    listing = _by_table(result, "listing_item")[0][1]
    assert listing["section"] == "colleges"


def test_duplicate_id_and_missing_fields_and_fallback_id():
    html = """
    <html><body>
      <h2>List of Schools In Somewhere</h2>
      <div class="list_row"><div class="list_item">
        <h2><a href="/india/school/foo_School.html">Foo School</a></h2>
      </div></div>
      <div class="list_row"><div class="list_item">
        <h2><a href="/india/school/foo_School.html">Foo School Duplicate</a></h2>
        <br>X/Y
        <br>Address without pin
      </div></div>
    </body></html>
    """
    url = "https://www.onefivenine.com/india/info/Somewhere_1_Mandal_Schools.html"
    result = parse_school_list(html, url)

    assert result["counts"]["rows"] == 2
    assert result["counts"]["records"] == 1
    assert result["counts"]["duplicates"] == 1
    assert result["counts"]["listing_items"] == 2
    assert result["counts"]["edges"] == 0
    assert any("duplicate id: school:/india/school/foo_School.html" in w
               for w in result["warnings"])
    assert any("taluk not identified" in w for w in result["warnings"])
    school = _by_table(result, "school")[0][1]
    assert school["id"] == "school:/india/school/foo_School.html"
    assert school["name"] == "Foo School"
    assert school["pin"] is None
    assert school["post_office"] is None
    assert school["taluk"] is None


def test_real_college_fixture_ambalappuzha():
    import json

    idx = json.loads((PAGES / "INDEX.json").read_text())
    url = idx["college_list_ambalappuzha.html"]["final_url"]
    html = (PAGES / "college_list_ambalappuzha.html").read_text(encoding="utf-8")
    result = parse_school_list(html, url)
    assert result["counts"]["colleges"] == 1
    assert result["counts"]["schools"] == 0
    assert result["counts"]["listing_items"] == 2
    assert result["counts"]["duplicates"] == 1
    assert any("duplicate id: college:24207" in w for w in result["warnings"])
    rec = [d for _, d in result["records"] if d["_table"] == "college"][0]
    assert rec["name"] == "St.gregorious College Of Arts & Science"
    assert rec["state"] == "Kerala"
    assert rec["district"] == "Alappuzha"
    assert rec["taluk"] == "Ambalappuzha"
