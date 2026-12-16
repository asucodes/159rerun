"""Tests for the place listing and place detail parsers."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from onefivenine.parsers.place_detail import parse_place_detail
from onefivenine.parsers.place_listing import parse_place_listing

PAGES = Path(__file__).parent / "pages"

ATMS_URL = "https://www.onefivenine.com/india/Listing/Town/atms/Gaya/Belaganj"
TEMPLES_URL = "https://www.onefivenine.com/india/Listing/Town/temples/Gaya/Belaganj"
DETAIL_1163185_URL = (
    "https://www.onefivenine.com/listing.do?method=viewGGPlace&placeId=1163185"
)
DETAIL_1285692_URL = (
    "https://www.onefivenine.com/listing.do?method=viewGGPlace&placeId=1285692"
)

ATMS_PLACE_IDS = [
    "1191336", "1285042", "1191464", "1191274", "1285692",
    "1285531", "1284820", "1191650", "1192194", "1191481",
    "1192617", "1285366", "1286028", "1285120", "42051",
    "42050", "1192552", "29891", "1285463", "1285834",
]

TEMPLES_PLACE_IDS = [
    "1217188", "1309099", "375488", "1226832", "1312767",
    "1222497", "439230", "1222817", "1224652", "439229",
    "1214785", "1310445", "1226116", "1223412", "1309811",
    "1310298", "1224659", "1313910", "1226981", "1308472",
]


def _parse_listing(filename: str, url: str) -> dict:
    html = (PAGES / filename).read_text(encoding="utf-8", errors="replace")
    return parse_place_listing(html, url)


def _parse_detail(filename: str, url: str) -> dict:
    html = (PAGES / filename).read_text(encoding="utf-8", errors="replace")
    return parse_place_detail(html, url)


def _by_table(result: dict, table: str) -> list[tuple[str, dict]]:
    return [(rid, data) for rid, data in result["records"] if data["_table"] == table]


def test_atms_listing_exact():
    result = _parse_listing("place_listing_atms_belaganj.html", ATMS_URL)

    assert result["status"] == "ok"
    assert result["warnings"] == []
    assert result["counts"] == {
        "rows": 20,
        "records": 60,
        "place_listings": 20,
        "places": 20,
        "listing_items": 20,
        "duplicates": 0,
    }
    assert Counter(d["_table"] for _, d in result["records"]) == {
        "place_listing": 20,
        "place": 20,
        "listing_item": 20,
    }

    listings = _by_table(result, "place_listing")
    assert len(listings) == 20
    assert [d["place_id"] for _, d in listings] == ATMS_PLACE_IDS
    assert [d["ordinal"] for _, d in listings] == list(range(20))
    assert all(d["category"] == "atms" for _, d in listings)
    assert all(d["page_url"] == ATMS_URL for _, d in listings)

    first_rid, first = listings[0]
    assert first_rid == "place_listing:/india/Listing/Town/atms/Gaya/Belaganj:0"
    assert first == {
        "_table": "place_listing",
        "id": "place_listing:/india/Listing/Town/atms/Gaya/Belaganj:0",
        "page_url": ATMS_URL,
        "category": "atms",
        "ordinal": 0,
        "place_id": "1191336",
        "name": "Money Spot ATM",
        "address": (
            "Belaganj; Gaya; NH-83; Patna Gaya Road; Gaya; Gaya; "
            "Bihar 804403; India"
        ),
        "phone": None,
        "distance_km": 1.0,
        "raw": {
            "detail_url": (
                "https://www.onefivenine.com/listing.do"
                "?method=viewGGPlace&placeId=1191336"
            ),
            "row_text": (
                "Money Spot ATM Belaganj; Gaya; NH-83; Patna Gaya Road; "
                "Gaya; Gaya; Bihar 804403; India phone: 1.0 KM distance "
                "Details CashStatus"
            ),
        },
    }

    srzoo = listings[4][1]
    assert srzoo["place_id"] == "1285692"
    assert srzoo["name"] == "Srzoo"
    assert srzoo["address"] == "Bela Kormathu Rd; Rampur; Bihar 804403; India"
    assert srzoo["phone"] == "083406 65585"
    assert srzoo["distance_km"] == 7.3

    boi = listings[5][1]
    assert boi["phone"] == "1800 22 0229"
    assert boi["distance_km"] == 10.2

    last = listings[19][1]
    assert last["place_id"] == "1285834"
    assert last["name"] == "Rasalpur"
    assert last["phone"] == "070739 31914"
    assert last["distance_km"] == 14.0

    places = _by_table(result, "place")
    assert [rid for rid, _ in places] == [f"place:{pid}" for pid in ATMS_PLACE_IDS]
    assert places[0][1] == {
        "_table": "place",
        "id": "place:1191336",
        "place_id": "1191336",
        "name": "Money Spot ATM",
        "address": (
            "Belaganj; Gaya; NH-83; Patna Gaya Road; Gaya; Gaya; "
            "Bihar 804403; India"
        ),
        "phone": None,
        "category": "atms",
        "town": "Belaganj",
        "district": "Gaya",
        "state": "Bihar",
        "source_url": ATMS_URL,
    }
    assert places[4][1]["phone"] == "083406 65585"
    assert places[4][1]["name"] == "Srzoo"

    items = _by_table(result, "listing_item")
    assert len(items) == 20
    assert all(d["section"] == "listing:atms" for _, d in items)
    assert all(d["page_url"] == ATMS_URL for _, d in items)
    assert [d["ordinal"] for _, d in items] == list(range(20))
    assert [d["label"] for _, d in items] == [d["name"] for _, d in listings]
    assert [d["resolved_node_id"] for _, d in items] == [
        f"place:{pid}" for pid in ATMS_PLACE_IDS
    ]
    assert items[0][1]["href"] == (
        "https://www.onefivenine.com/listing.do"
        "?method=viewGGPlace&placeId=1191336"
    )
    assert items[0][1]["raw"] == {
        "place_id": "1191336",
        "address": (
            "Belaganj; Gaya; NH-83; Patna Gaya Road; Gaya; Gaya; "
            "Bihar 804403; India"
        ),
        "phone": None,
        "distance_km": 1.0,
    }


def test_temples_listing_exact():
    result = _parse_listing("place_listing_temples_belaganj.html", TEMPLES_URL)

    assert result["status"] == "ok"
    assert result["warnings"] == []
    assert result["counts"] == {
        "rows": 20,
        "records": 60,
        "place_listings": 20,
        "places": 20,
        "listing_items": 20,
        "duplicates": 0,
    }
    assert Counter(d["_table"] for _, d in result["records"]) == {
        "place_listing": 20,
        "place": 20,
        "listing_item": 20,
    }

    listings = _by_table(result, "place_listing")
    assert [d["place_id"] for _, d in listings] == TEMPLES_PLACE_IDS
    assert all(d["category"] == "temples" for _, d in listings)
    assert all(d["page_url"] == TEMPLES_URL for _, d in listings)
    assert [d["ordinal"] for _, d in listings] == list(range(20))

    first = listings[0][1]
    assert first["id"] == "place_listing:/india/Listing/Town/temples/Gaya/Belaganj:0"
    assert first["name"] == "Hanuman Temple"
    assert first["address"] == "Bela; Bihar 804403; India"
    assert first["phone"] is None
    assert first["distance_km"] == 1.0

    row2 = listings[2][1]
    assert row2["place_id"] == "375488"
    assert row2["name"] == (
        "BALA JI VENKATESH & SHREE RANGNATH JI MANDIR"
    )
    assert row2["address"] == (
        "VILL-KATRASHIN; PS-MAKHDUMPUR; KATRASH; NH 83; Bela; "
        "Bihar 804403; India"
    )
    assert row2["distance_km"] == 1.1

    row4 = listings[4][1]
    assert row4["name"] == "Vishvakarma Temple Panari"
    assert row4["phone"] == "091990 94809"
    assert row4["distance_km"] == 1.5

    places = _by_table(result, "place")
    assert [rid for rid, _ in places] == [f"place:{pid}" for pid in TEMPLES_PLACE_IDS]
    assert all(d["category"] == "temples" for _, d in places)
    assert all(d["town"] == "Belaganj" for _, d in places)
    assert all(d["district"] == "Gaya" for _, d in places)
    assert all(d["state"] == "Bihar" for _, d in places)
    assert places[4][1]["phone"] == "091990 94809"

    items = _by_table(result, "listing_item")
    assert len(items) == 20
    assert all(d["section"] == "listing:temples" for _, d in items)
    assert [d["resolved_node_id"] for _, d in items] == [
        f"place:{pid}" for pid in TEMPLES_PLACE_IDS
    ]
    assert all(
        d["href"] == f"https://www.onefivenine.com/listing.do?method=viewGGPlace&placeId={pid}"
        for (_, d), pid in zip(items, TEMPLES_PLACE_IDS)
    )


def test_listing_duplicate_and_missing_place_id():
    html = """
    <html><body>
      <div class="bcrumb_item_arr"><table><tr>
        <td><a href="/india/villag/state/Bihar">Bihar</a></td>
        <td><a href="/india/villag/Gaya">Gaya</a></td>
        <td><a href="/india/villag/Gaya/Belaganj">Belaganj</a></td>
      </tr></table></div>
      <h3>Atms in Belaganj</h3>
      <div class="list_row"><div class="list_item">
        <h2>A ATM</h2><br>Addr One
        <b>phone:</b><br> 12345
        <br> 2.5 KM distance
        <a href="/listing.do?method=viewGGPlace&placeId=1">Details</a>
      </div></div>
      <div class="list_row"><div class="list_item">
        <h2>A ATM Duplicate</h2><br>Addr Two
        <b>phone:</b><br>
        <br> 3.0 KM distance
        <a href="/listing.do?method=viewGGPlace&placeId=1">Details</a>
      </div></div>
      <div class="list_row"><div class="list_item">
        <h2>No Link Place</h2><br>Addr Three
        <b>phone:</b><br>
        <br> 4.0 KM distance
      </div></div>
    </body></html>
    """
    result = parse_place_listing(html, ATMS_URL)
    assert result["counts"]["rows"] == 3
    assert result["counts"]["place_listings"] == 3
    assert result["counts"]["places"] == 1
    assert result["counts"]["duplicates"] == 1
    assert result["counts"]["listing_items"] == 3
    assert any("duplicate placeId: 1" in w for w in result["warnings"])
    assert any("missing placeId" in w for w in result["warnings"])
    no_link = _by_table(result, "place_listing")[2][1]
    assert no_link["place_id"] is None
    assert no_link["name"] == "No Link Place"
    assert _by_table(result, "listing_item")[2][1]["resolved_node_id"] is None


def test_listing_empty_html():
    result = parse_place_listing("", ATMS_URL)
    assert result["records"] == []
    assert result["status"] == "ok"
    assert result["counts"]["rows"] == 0
    assert result["warnings"] == ["empty html"]


def test_place_detail_1163185_exact():
    result = _parse_detail("place_detail_1163185.html", DETAIL_1163185_URL)

    assert result["status"] == "ok"
    assert result["warnings"] == []
    assert result["counts"] == {
        "records": 2,
        "places": 1,
        "reviews": 0,
        "listing_items": 1,
    }
    assert Counter(d["_table"] for _, d in result["records"]) == {
        "place": 1,
        "listing_item": 1,
    }

    places = _by_table(result, "place")
    assert len(places) == 1
    rid, place = places[0]
    assert rid == "place:1163185"
    assert place["id"] == "place:1163185"
    assert place["place_id"] == "1163185"
    assert place["name"] == "Sajan Cinema Hall"
    assert place["address"] == "Tekari; Bihar 824236; India"
    assert place["phone"] is None
    assert place["category"] == "movie_theater"
    assert place["detail_url"] == DETAIL_1163185_URL
    assert place["source_url"] == DETAIL_1163185_URL
    attrs = place["attrs"]
    assert attrs["breadcrumb"] == {
        "state": "Bihar",
        "district": "Gaya",
        "taluk": "Tikari",
        "village": "Tekari",
    }
    assert attrs["lat"] == 24.940929412841797
    assert attrs["lng"] == 84.84315490722656
    assert attrs["reviews"] == []
    assert attrs["category_source"] == "wrapper_comment"
    assert attrs["raw_fields"]["title"] == "Sajan Cinema Hall"
    assert attrs["raw_fields"]["heading"] == "Sajan Cinema Hall"

    assert _by_table(result, "review") == []
    items = _by_table(result, "listing_item")
    assert len(items) == 1
    assert items[0][1]["section"] == "place_detail"
    assert items[0][1]["ordinal"] == 0
    assert items[0][1]["label"] == "Sajan Cinema Hall"
    assert items[0][1]["page_url"] == DETAIL_1163185_URL
    assert items[0][1]["href"] == DETAIL_1163185_URL
    assert items[0][1]["resolved_node_id"] == "place:1163185"
    assert items[0][1]["raw"] == {
        "main_place": True,
        "address": "Tekari; Bihar 824236; India",
        "phone": None,
        "distance_km": None,
    }


def test_place_detail_1285692_exact():
    result = _parse_detail("place_detail_1285692.html", DETAIL_1285692_URL)

    assert result["status"] == "ok"
    assert result["warnings"] == []
    assert result["counts"] == {
        "records": 2,
        "places": 1,
        "reviews": 0,
        "listing_items": 1,
    }
    places = _by_table(result, "place")
    assert len(places) == 1
    rid, place = places[0]
    assert rid == "place:1285692"
    assert place["place_id"] == "1285692"
    assert place["name"] == "Srzoo"
    assert place["address"] == "Bela Kormathu Rd; Rampur; Bihar 804403; India"
    assert place["phone"] == "083406 65585"
    assert place["category"] == "atm"
    assert place["detail_url"] == DETAIL_1285692_URL
    assert place["source_url"] == DETAIL_1285692_URL
    attrs = place["attrs"]
    assert attrs["breadcrumb"] == {
        "state": "Bihar",
        "district": "Gaya",
        "taluk": "Belaganj",
        "village": "Dharahra",
    }
    assert attrs["lat"] == 24.996549606323242
    assert attrs["lng"] == 84.9293441772461
    assert attrs["reviews"] == []
    assert attrs["category_source"] == "wrapper_comment"
    assert attrs["raw_fields"]["content_text"] == (
        "Srzoo Bela Kormathu Rd; Rampur; Bihar 804403; India phone: "
        "083406 65585"
    )
    assert _by_table(result, "review") == []
    items = _by_table(result, "listing_item")
    assert len(items) == 1
    assert items[0][1]["label"] == "Srzoo"
    assert items[0][1]["resolved_node_id"] == "place:1285692"
    assert items[0][1]["raw"]["phone"] == "083406 65585"


def test_place_detail_parses_static_reviews_only_when_present():
    html = """
    <html><head><title>Test Place</title></head><body>
      <div class="bcrumb_item_arr"><table><tr>
        <td><a href="/india/villag/state/Kerala">Kerala</a></td>
        <td><a href="/india/villag/Kollam">Kollam</a></td>
      </tr></table></div>
      <div class="wrapperscontainer">
        <div class="tablegraybackground">
          <div class="list_item">
            <h2>Test Place</h2><br> Main St; Kerala 682001; India
            <b>phone:</b><br> 12345
          </div>
        </div>
        <div class="wrapper">  <!--temple-->
        </div>
        <div id="reviewId">
          <div class="review">
            <span class="author">Alice</span>
            <span class="rating">4</span>
            <p>Nice place</p>
          </div>
        </div>
      </div>
    </body></html>
    """
    url = (
        "https://www.onefivenine.com/listing.do"
        "?method=viewGGPlace&placeId=999"
    )
    result = parse_place_detail(html, url)

    assert result["counts"] == {
        "records": 3,
        "places": 1,
        "reviews": 1,
        "listing_items": 1,
    }
    assert result["warnings"] == []
    place = _by_table(result, "place")[0][1]
    assert place["category"] == "temple"
    assert place["phone"] == "12345"
    assert place["address"] == "Main St; Kerala 682001; India"
    assert place["attrs"]["reviews"] == [{
        "rating": 4.0,
        "text": "Nice place",
        "author": "Alice",
        "created_at": None,
    }]
    reviews = _by_table(result, "review")
    assert len(reviews) == 1
    review = reviews[0][1]
    assert review["entity_type"] == "place"
    assert review["entity_id"] == "place:999"
    assert review["rating"] == 4.0
    assert review["text"] == "Nice place"
    assert review["author"] == "Alice"
    assert review["created_at"] is None
    assert review["source_url"] == url


def test_place_detail_empty_html():
    result = parse_place_detail("", DETAIL_1285692_URL)
    assert result["records"] == []
    assert result["status"] == "ok"
    assert result["counts"] == {
        "records": 0,
        "places": 0,
        "reviews": 0,
        "listing_items": 0,
    }
    assert result["warnings"] == ["empty html"]
