"""Soft-404 and site-error pages must return status='empty' and no records."""
from __future__ import annotations

from pathlib import Path

from onefivenine.parsers import parse_page, validate_page

PAGES = Path(__file__).parent / "pages"
SOFT = (PAGES / "soft404_generic.html").read_text(encoding="utf-8")
RAIL_ERR = (PAGES / "rail_train_error.html").read_text(encoding="utf-8")


def test_soft404_rejected_for_every_page_type():
    for page_type in [
        "mandal", "pin", "school_list", "bus_route", "census_district",
        "state_page", "district_page", "village_detail", "place_listing",
        "place_detail",
    ]:
        res = parse_page(page_type, SOFT, "https://www.onefivenine.com/unknown")
        assert res["status"] == "empty", page_type
        assert res["records"] == [], page_type
        assert res["counts"].get("records") == 0, page_type
        assert res["warnings"], page_type


def test_site_error_page_rejected():
    assert validate_page("rail_station", RAIL_ERR) is not None
    assert validate_page("village_detail", RAIL_ERR) is not None
    assert "site error page" in validate_page("village_detail", RAIL_ERR)


def test_valid_fixtures_still_ok():
    valid = {
        "mandal": "mandal_chengannur.html",
        "pin": "pin_110013.html",
        "school_list": "school_list_diglipur.html",
        "bus_route": "bus_route_9000.html",
        "census_district": "census_district_alappuzha.html",
        "state_page": "state_kerala.html",
        "district_page": "district_alappuzha.html",
        "village_detail": "village_alalpur.html",
        "place_listing": "place_listing_atms_belaganj.html",
        "place_detail": "place_detail_1163185.html",
    }
    import json
    idx = json.loads((PAGES / "INDEX.json").read_text())
    for page_type, fname in valid.items():
        html = (PAGES / fname).read_text(encoding="utf-8")
        url = idx[fname]["final_url"]
        res = parse_page(page_type, html, url)
        assert res.get("status") == "ok", (page_type, res.get("reason"))
        assert len(res["records"]) > 0, page_type
