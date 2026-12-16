"""Canonical URL paths and record ids.

Identity rule for geography and page-backed records: the canonical URL path
**after redirects** (and normalising whitespace). Ids are deterministic: the same
final URL always gives the same id, independent of crawl order. Old/redirected
paths are recorded as geo_alias rows; ancestors (state_id/district_id/taluk_id)
always come from the fetched page's own content, never parsed out of an id.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urljoin, urlsplit

BASE = "https://www.onefivenine.com"


def clean_segment(seg: str) -> str:
    seg = unquote(seg).strip()
    seg = re.sub(r"\s+", "-", seg)
    return seg


def canonical_path(url: str) -> str:
    path = urlsplit(url).path or "/"
    segs = [clean_segment(s) for s in path.split("/") if s.strip()]
    return "/" + "/".join(segs)


def canonical_url(url: str) -> str:
    return BASE + canonical_path(url)


def absolute_url(base: str, href: str) -> str:
    href = (href or "").replace("\r", "").replace("\n", "").replace("\t", "").strip()
    return urljoin(base, href)


def node_id(node_type: str, url: str) -> str:
    """e.g. village:/india/villages/Alappuzha/Chengannur/Cheriyanad"""
    return f"{node_type}:{canonical_path(url)}"


def school_id(url: str) -> str:
    m = re.search(r"_(\d+)_School\.html", url)
    return f"school:{m.group(1)}" if m else "school:" + canonical_path(url)


def college_id(url: str) -> str:
    m = re.search(r"_(\d+)_College\.html", url)
    return f"college:{m.group(1)}" if m else "college:" + canonical_path(url)


def pin_id(pin: str) -> str:
    return f"pin:{pin.strip()}"


def bank_id(ifsc: str) -> str:
    return f"bank:{ifsc.strip().upper()}"


def bus_route_id(url: str) -> str:
    m = re.search(r"bus_([A-Za-z0-9]+)_(\d+)_Route\.htm", url)
    if m:
        return f"route:{m.group(1)}:{m.group(2)}"
    return "route:" + canonical_path(url)


def rail_station_id(url: str) -> str:
    segs = [s for s in urlsplit(url).path.split("/") if s]
    return f"station:{segs[-1]}" if segs else "station:unknown"


def train_id(url: str) -> str:
    segs = [s for s in urlsplit(url).path.split("/") if s]
    return f"train:{segs[-1]}" if segs else "train:unknown"
