"""Parser registry + soft-404 / site-error guard.

Every page type has required structural markers (a heading or table that a real
page always has). Pages that lack them (the site answers unknown URLs with HTTP
200 and a generic page) return status="empty" and no records, so they never
become nodes. Site error pages ("Unknown Technical Error" / title "Some Problem")
are treated the same way.
"""
from __future__ import annotations

import re
from html import unescape

REGISTRY = {}

# All regexes for a type must match the visible page text (case-insensitive).
STRUCTURE_MARKERS = {
    "mandal": [r"List Of (?:Villages|Localities) in "],  # urban mandals say "Localities"
    "pin": [r"\d{6}\s+Pin Code"],
    "school_list": [r"(?:List of (?:Schools|Colleges) In |There are No (?:schools|colleges) Added)"],
    "mandal_school_list": [r"(?:List of (?:Schools|Colleges) In |There are No (?:schools|colleges) Added)"],
    "mandal_college_list": [r"(?:List of (?:Schools|Colleges) In |There are No (?:schools|colleges) Added)"],
    "district_school_list": [r"(?:List of (?:Schools|Colleges) In |There are No (?:schools|colleges) Added)"],
    "district_college_list": [r"(?:List of (?:Schools|Colleges) In |There are No (?:schools|colleges) Added)"],
    "bus_route": [r"\u2192", r"\bStops\b"],
    "census_district": [r"District Population", r"sub districts"],
    "state_page": [r"List Of Districts in "],
    "district_page": [r"List Of Taluks in "],
    "village_detail": [r"(?:Village|Town|Locality|City) Name"],  # HQ/census towns: "Town", streets: "Locality", cities: "City"
    "place_listing": [r"\bKM\s+distance"],
    "place_detail": [r"Post Review"],
    "rail_station": [r"Railway Station", r"Time table"],
    "rail_train": [r"RailDetails|Rail route|Train"],
}

ERROR_PATTERNS = [
    r"Unknown Technical Error",
    r"<title>\s*Some Problem\s*</title>",
]


def register(page_type: str):
    def deco(fn):
        REGISTRY[page_type] = fn
        return fn
    return deco


def _visible_text(html_text: str) -> str:
    # lightweight: drop script/style then tags; good enough for marker checks
    s = re.sub(r"(?is)<script\b.*?</script>|<style\b.*?</style>|<noscript\b.*?</noscript>", " ", html_text)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return " ".join(unescape(s).split())


def validate_page(page_type: str, html_text: str) -> str | None:
    """Return None if the page has the expected structure, else an empty reason."""
    for pat in ERROR_PATTERNS:
        if re.search(pat, html_text, re.I | re.S):
            return f"empty: site error page ({pat})"
    markers = STRUCTURE_MARKERS.get(page_type)
    if markers is None:
        return None
    text = _visible_text(html_text)
    missing = [m for m in markers if not re.search(m, text, re.I)]
    if missing:
        return "empty: missing required marker(s) " + ", ".join(missing)
    return None


def parse_page(page_type: str, html: str, url: str) -> dict:
    fn = REGISTRY.get(page_type)
    if fn is None:
        raise KeyError(f"no parser registered for {page_type!r}")
    reason = validate_page(page_type, html)
    if reason is not None:
        return {"status": "empty", "reason": reason, "records": [], "counts": {"records": 0}, "warnings": [reason]}
    res = fn(html, url)
    res.setdefault("status", "ok")
    return res


# Import parser modules and register the ones that do not self-register.
from . import bus_route as _bus_route  # noqa: E402
from . import district as _district  # noqa: E402
from . import mandal as _mandal  # noqa: E402  (self-registers "mandal")
from . import pin as _pin  # noqa: E402  (self-registers "pin")
from . import place_detail as _place_detail  # noqa: E402
from . import place_listing as _place_listing  # noqa: E402
from . import school_list as _school_list  # noqa: E402
from . import village as _village  # noqa: E402  (self-registers "village_detail")

REGISTRY.setdefault("school_list", _school_list.parse_school_list)
REGISTRY.setdefault("mandal_school_list", _school_list.parse_school_list)
REGISTRY.setdefault("mandal_college_list", _school_list.parse_school_list)
REGISTRY.setdefault("district_school_list", _school_list.parse_school_list)
REGISTRY.setdefault("district_college_list", _school_list.parse_school_list)
REGISTRY.setdefault("bus_route", _bus_route.parse_bus_route)
REGISTRY.setdefault("census_district", _district.parse_census_district)
REGISTRY.setdefault("state_page", _district.parse_state_page)
REGISTRY.setdefault("district_page", _district.parse_district_page)
REGISTRY.setdefault("place_listing", _place_listing.parse_place_listing)
REGISTRY.setdefault("place_detail", _place_detail.parse_place_detail)
