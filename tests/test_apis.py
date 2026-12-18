"""Tests for per-village AJAX/API fragment parsers (weather, talk, tourist,
nearby places, reach, wiki, about-history, place reviews)."""
from __future__ import annotations

import json
from pathlib import Path

from onefivenine import apis

PAGES = Path(__file__).parent / "pages"
INDEX = json.loads((PAGES / "INDEX.json").read_text())


def _text(name):
    return (PAGES / name).read_text(encoding="utf-8")


def test_weather_alalpur():
    u = INDEX["api_weather_alalpur.html"]["url"]
    res = apis.parse_weather(_text("api_weather_alalpur.html"), u, village_id="3300840")
    assert res["counts"] == {"forecast_days": 5, "records": 1}
    rec = res["records"][0][1]
    assert rec["name"] == "Alalpur"
    assert rec["temp_c"] == 11.2
    assert rec["temp_text"] == "11.2°C"
    assert rec["description"] == "clear sky"
    assert rec["humidity_pct"] == 52
    assert rec["wind"] == "2 km/h from SW"
    assert rec["updated_text"] == "Updated 2 hours ago."
    assert rec["nearest_station"] == "Tekāri"
    f = rec["forecast"]
    assert len(f) == 5
    assert f[0] == {"day": "Today", "low_c": 11, "high_c": 12, "range": "11° to 12°C", "condition": "clear sky"}
    assert f[1]["day"] == "Thu, 17 Dec" and f[1]["low_c"] == 9 and f[1]["high_c"] == 23
    assert f[4]["condition"] == "broken clouds, scattered clouds, few clouds, overcast clouds"


def test_talk_alalpur_empty():
    u = INDEX["api_talk_alalpur.html"]["url"]
    res = apis.parse_talk(_text("api_talk_alalpur.html"), u, village_id="3300840")
    assert res["counts"] == {"talks": 0}
    assert res["records"] == []


def test_tourist_places_alalpur():
    u = INDEX["api_tourist_alalpur.html"]["url"]
    res = apis.parse_tourist_places(_text("api_tourist_alalpur.html"), u, village_id="3300840")
    names = [d["name"] for _, d in res["records"]]
    assert names == ["Bodhgaya", "Kakolat", "Bihar Sharif", "Nalanda", "Patna"]
    assert res["records"][0][1]["url"] == "https://www.onefivenine.com/india/Travel/Place/Bodh-Gaya"


def test_nearby_places_alalpur():
    u = INDEX["api_nearbyplaces_alalpur.html"]["url"]
    res = apis.parse_nearby_places(_text("api_nearbyplaces_alalpur.html"), u, village_id="3300840")
    assert res["counts"]["places"] == 70
    first = res["records"][0][1]
    assert first["name"] == "Jalalpur"
    assert first["type"] == "House"
    assert first["address"] == "Noni,Tikari,Gaya"
    assert first["distance_km"] == 1.88
    assert first["detail_url"] == "https://www.onefivenine.com/india/MyPlace/Jalalpur/3299"


def test_how_to_reach_alalpur():
    u = INDEX["api_howtoreach_alalpur.html"]["url"]
    res = apis.parse_how_to_reach(_text("api_howtoreach_alalpur.html"), u, village_id="3300840")
    assert res["counts"] == {"airports": 1, "rail_stations": 2}
    recs = [d for _, d in res["records"]]
    air = [d for d in recs if d["kind"] == "airport"]
    rail = [d for d in recs if d["kind"] == "rail"]
    assert air[0]["name"] == "Gaya Airport" and air[0]["distance_km"] == 28.0
    assert [(r["name"], r["station_code"], r["distance_km"]) for r in rail] == [
        ("Bela", "BELA", 10.0), ("Wanabar", "WW", 11.0)
    ]
    assert rail[0]["region"] == "Bihar,Gaya,Belaganj"


def test_wiki_and_about_history():
    u = INDEX["api_wiki_alalpur.html"]["url"]
    res = apis.parse_wiki(_text("api_wiki_alalpur.html"), u, village_id="3300840")
    assert res["counts"]["articles"] == 4
    titles = [d["title"] for _, d in res["records"]]
    assert titles[:3] == ["DAV Sasaram", "Tekari", "Jalalpur, Bihar"]
    assert all("wikipedia.org" in d["url"] for _, d in res["records"])
    assert all(d["snippet"] for _, d in res["records"])

    u2 = INDEX["api_abouthistory_alalpur.html"]["url"]
    res2 = apis.parse_about_history(_text("api_abouthistory_alalpur.html"), u2, village_id="3300840")
    assert res2["counts"]["has_content"] == 0
    assert "There is No Information" in res2["records"][0][1]["text"]


def test_place_reviews():
    u = INDEX["api_reviews_1285692.html"]["url"]
    res = apis.parse_reviews(_text("api_reviews_1285692.html"), u, place_id="1285692")
    assert res["counts"]["reviews"] == 1
    r = res["records"][0][1]
    assert r["entity_id"] == "place:1285692"
    assert r["rating"] == 1 and r["rating_text"] == "Poor"
    assert r["author"] == "guest"
    u2 = INDEX["api_reviews_1163185.html"]["url"]
    res2 = apis.parse_reviews(_text("api_reviews_1163185.html"), u2, place_id="1163185")
    assert res2["counts"]["reviews"] == 0 and res2["records"] == []


def test_village_api_urls():
    urls = apis.village_api_urls("3300840", "https://www.onefivenine.com/india/villages/Gaya/Belaganj/Alalpur")
    kinds = [t for t, _, _ in urls]
    assert kinds == ["village_talk", "village_tourist", "village_nearby",
                     "village_reach", "village_wiki", "village_article"]
    assert any("/india/dont/articles/villages/Gaya/Belaganj/Alalpur/About-History" in u for _, u, _ in urls)
    assert apis.review_url("1285692").endswith("productId=1285692&productType=GPlace")


# Same layout as a real talk page: the comments appear in two sibling divs, and
# inside villageTalksHtml each comment spans several lines before its <br><br>.
_TALK_TWO_DIVS = """<html><body>
<div id="villageTalks" style="white-space: pre;">
    <span class="bodytextBlack">

First comment about the paddy fields by <a href="#">person_a</a>
    
Second comment
spread over
lines by <a href="#">person_b</a>
    

</div><!--villageTalks-->
<div id="villageTalksHtml">
<span class="bodytextBlack">
<div style="max-height:250px;overflow:auto;">

First comment about the paddy fields by 

<a href="/loginRegister.dont?method=viewProfilePublic&userId=1" rel="nofollow">
<I>person_a </I>
</a>
 <br><br>

Second comment
spread over
lines by 

<a href="/loginRegister.dont?method=viewProfilePublic&userId=2" rel="nofollow">
<I>person_b </I>
</a>
 <br><br>

</div>
</span>
</div><!--villageTalksHtml-->
</body></html>"""

_TALK_EXPECTED = [
    "First comment about the paddy fields by person_a",
    "Second comment spread over lines by person_b",
]


def test_talk_reads_each_comment_once():
    u = "https://www.onefivenine.com/talk.dont?method=listVillageTalk&villageId=1"
    res = apis.parse_talk(_TALK_TWO_DIVS, u, village_id="1")
    assert [d["text"] for _, d in res["records"]] == _TALK_EXPECTED
    assert [d["ordinal"] for _, d in res["records"]] == [1, 2]


def test_talk_falls_back_to_plain_div():
    without_html_div = _TALK_TWO_DIVS.split('<div id="villageTalksHtml">')[0] + "</body></html>"
    u = "https://www.onefivenine.com/talk.dont?method=listVillageTalk&villageId=1"
    res = apis.parse_talk(without_html_div, u, village_id="1")
    assert [d["text"] for _, d in res["records"]] == _TALK_EXPECTED
