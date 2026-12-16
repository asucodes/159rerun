"""onefivenine family: projects (Tier 1) and probes.

Each project is one queue of work on the site. The hub caps workers per target;
all projects share target www.onefivenine.com.
"""
import json
from pathlib import Path

FAMILY = json.loads((Path(__file__).parent / "scrape.json").read_text())["family"]
TARGET = "www.onefivenine.com"

PROJECTS = [
    {
        "name": f"{FAMILY}-hierarchy",
        "title": "onefivenine states, districts and census districts",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "geo record",
    },
    {
        "name": f"{FAMILY}-mandals",
        "title": "onefivenine taluk/mandal hub pages",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "record",
    },
    {
        "name": f"{FAMILY}-pins",
        "title": "onefivenine PIN code pages",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "record",
    },
    {
        "name": f"{FAMILY}-school-lists",
        "title": "onefivenine mandal school and college lists",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "institution",
    },
    {
        "name": f"{FAMILY}-bus",
        "title": "onefivenine city bus routes",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "route",
    },
    {
        "name": f"{FAMILY}-banks",
        "title": "onefivenine bank branch lists (conditional)",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "branch",
    },
    {
        "name": f"{FAMILY}-rail",
        "title": "onefivenine rail stations and trains (conditional)",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "record",
    },
    {
        "name": f"{FAMILY}-village-details",
        "title": "onefivenine village detail pages (all displayed village data + links)",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "village record",
    },
    {
        "name": f"{FAMILY}-place-listings",
        "title": "onefivenine town/category place listing pages",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "place row",
    },
    {
        "name": f"{FAMILY}-places",
        "title": "onefivenine place detail pages (discovered placeIds)",
        "task": "crawl",
        "target": TARGET,
        "env": {"SITE": "https://www.onefivenine.com"},
        "probe": f"{FAMILY}:www.onefivenine.com",
        "unit_label": "page",
        "record_label": "place",
    },
]

PROBES = [{
    "name": f"{FAMILY}:www.onefivenine.com",
    "url": "https://www.onefivenine.com/",
    "expect": "onefivenine",
}]
