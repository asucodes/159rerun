import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from onefivenine.parsers.bus_route import parse_bus_route  # noqa: E402

PAGES = Path(__file__).parent / "pages"

URL_9000 = "https://www.onefivenine.com/india/BusRouteStage/bus_CityBus_9000_Route.htm"
URL_1600013 = "https://www.onefivenine.com/india/BusRouteStage/bus_CityBus_1600013_Route.htm"


def _parse(fixture: str, url: str):
    html = (PAGES / fixture).read_text(encoding="utf-8")
    result = parse_bus_route(html, url)
    by_id = {rid: data for rid, data in result["records"]}
    return result, by_id


def test_bus_route_9000():
    result, by_id = _parse("bus_route_9000.html", URL_9000)

    route_id = "route:CityBus:9000"
    route = by_id[route_id]
    assert route == {
        "_table": "bus_route",
        "id": route_id,
        "route_no": "1",
        "route_name": "Avarampalayam to Maruthamalai",
        "from_stage": "Avarampalayam",
        "to_stage": "Maruthamalai",
        "city": "Coimbatore",
        "operator": "TNSTC",
        "distance_km": 11,
        "stated_stops": 6,
        "source_url": URL_9000,
    }

    stops = [
        data
        for _, data in result["records"]
        if data["_table"] == "bus_stop"
    ]
    assert len(stops) == 6
    assert [s["seq"] for s in stops] == [1, 2, 3, 4, 5, 6]
    assert [s["id"] for s in stops] == [
        f"{route_id}:stop:{i}" for i in range(1, 7)
    ]
    assert [s["name"] for s in stops] == [
        "Avarampalayam",
        "Gandhipuram",
        "Sukravarpet",
        "Agri University",
        "Bharathiar University",
        "Maruthamalai",
    ]
    assert [s["stage_id"] for s in stops] == [
        "13122",
        "13260",
        "13091",
        "13007",
        "13193",
        "13227",
    ]
    assert [s["role"] for s in stops] == ["start", None, None, None, None, "end"]
    assert stops[0]["route_id"] == route_id
    assert stops[0]["stage_url"] == (
        "https://www.onefivenine.com/india/BusRouteStage/"
        "bus_CityBus_13122_Stage.htm"
    )
    assert all(s["name"] and s["stage_id"] and s["stage_url"] for s in stops)

    listings = [
        data
        for _, data in result["records"]
        if data["_table"] == "listing_item"
    ]
    assert len(listings) == 1
    assert listings[0]["page_url"] == URL_9000
    assert listings[0]["section"] == "other_routes"
    assert listings[0]["ordinal"] == 1
    assert listings[0]["label"] == "70A / B"
    assert listings[0]["href"] == (
        "https://www.onefivenine.com/india/BusRouteStage/"
        "bus_CityBus_9191_Route.htm"
    )
    assert listings[0]["resolved_node_id"] == "route:CityBus:9191"

    edges = [data for _, data in result["records"] if data["_table"] == "geo_edge"]
    assert len(edges) == 1
    assert edges[0]["src_id"] == route_id
    assert edges[0]["dst_id"] == "route:CityBus:9191"
    assert edges[0]["rel"] == "other_route"

    assert result["counts"] == {
        "bus_route": 1,
        "bus_stop": 6,
        "listing_item": 1,
        "geo_edge": 1,
        "records": 9,
    }
    assert result["warnings"] == []


def test_bus_route_1600013():
    result, by_id = _parse("bus_route_1600013.html", URL_1600013)

    route_id = "route:CityBus:1600013"
    route = by_id[route_id]
    assert route == {
        "_table": "bus_route",
        "id": route_id,
        "route_no": "5460",
        "route_name": "Ram Nagar to Vidyanagar Last Bus Stop",
        "from_stage": "Ram Nagar",
        "to_stage": "Vidyanagar Last Bus Stop",
        "city": "Davanagere",
        "operator": "KSRTC",
        "distance_km": 11,
        "stated_stops": 37,
        "source_url": URL_1600013,
    }

    stops = [
        data
        for _, data in result["records"]
        if data["_table"] == "bus_stop"
    ]
    expected_names = [
        "Ram Nagar",
        "Ramnagara 2nd stop",
        "KSRTC Depot",
        "DHO",
        "SS Hospital",
        "SS hitech layout",
        "Sai Baba Temple",
        "Boomika Nagar",
        "Reddy building",
        "Kalidasa circle",
        "Church Jayanagara",
        "Bageeratha Circle",
        "Shakti Nagar",
        "Banashankri temple",
        "DCM water tank",
        "DCM cross",
        "DCM Park",
        "DCM 1st stop",
        "DCM Gate",
        "KSRTC Bus Stand 2",
        "Onion Market",
        "MG Circle",
        "Corporation",
        "Renuka Mandhir",
        "AVK College",
        "City Center",
        "CG Hospital",
        "Gundi Choultry 2",
        "Bapuji Dental College",
        "UBDT College 2",
        "GFGC 2",
        "Kuvempu Bhavan",
        "Vidyanagara 1st Busstop",
        "Vidyanagara 2nd Busstop",
        "Vidyanagara 3rd Busstop",
        "Vidyanagara 4th Busstop",
        "Vidyanagar Last Bus Stop",
    ]
    expected_stage_ids = [
        "1600074", "1600073", "1600072", "1600071", "1600070", "1600069",
        "1600068", "1600067", "1600065", "1600064", "1600063", "1600062",
        "1600061", "1600060", "1600059", "1600058", "1600057", "1600056",
        "1600055", "1600035", "1600036", "1600037", "1600038", "1600039",
        "1600040", "1600041", "1600042", "1600043", "1600008", "1600044",
        "1600045", "1600005", "1600004", "1600003", "1600002", "1600001",
        "1600000",
    ]
    assert len(stops) == 37
    assert [s["seq"] for s in stops] == list(range(1, 38))
    assert [s["id"] for s in stops] == [
        f"{route_id}:stop:{i}" for i in range(1, 38)
    ]
    assert [s["name"] for s in stops] == expected_names
    assert [s["stage_id"] for s in stops] == expected_stage_ids
    assert stops[0]["role"] == "start"
    assert stops[-1]["role"] == "end"
    assert all(s["role"] is None for s in stops[1:-1])

    listings = [
        data
        for _, data in result["records"]
        if data["_table"] == "listing_item"
    ]
    assert len(listings) == 1
    assert listings[0]["label"] == "5461"
    assert listings[0]["resolved_node_id"] == "route:CityBus:1600006"
    assert listings[0]["section"] == "other_routes"

    assert result["counts"] == {
        "bus_route": 1,
        "bus_stop": 37,
        "listing_item": 1,
        "geo_edge": 1,
        "records": 40,
    }
    assert result["warnings"] == []


def test_ids_are_stable():
    html = (PAGES / "bus_route_9000.html").read_text(encoding="utf-8")
    first = parse_bus_route(html, URL_9000)
    second = parse_bus_route(html, URL_9000)
    assert [rid for rid, _ in first["records"]] == [
        rid for rid, _ in second["records"]
    ]
    assert first == second


def test_missing_fields_are_null_and_warn():
    result = parse_bus_route("<html><body></body></html>", URL_9000)
    route = result["records"][0][1]
    assert route["id"] == "route:CityBus:9000"
    assert route["route_no"] is None
    assert route["from_stage"] is None
    assert route["to_stage"] is None
    assert route["city"] is None
    assert route["operator"] is None
    assert route["distance_km"] is None
    assert route["stated_stops"] is None
    assert result["counts"]["bus_stop"] == 0
    assert "no stops parsed" in result["warnings"]
