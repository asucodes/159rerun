#!/usr/bin/env python3
"""Phase 0: classify every URL in the sitemap index into page types.

Downloads sitemap_index.xml and the 80 sitemap files, counts URLs per type,
saves a sample of URLs for fixture selection, and writes URL lists for the
Tier 1 projects under data/inventory/.

Local use:
    python seed_sitemaps.py            # inventory + Tier 1 URL lists
    python seed_sitemaps.py --samples  # also print sample URLs per type
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import requests

BASE = "https://www.onefivenine.com"
INDEX = BASE + "/sitemap_index.xml"
UA = "s1d-labs scraper (https://github.com/s1d-labs)"
HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
INV = DATA / "inventory"

# project -> page types (Tier 1 core + conditional)
PROJECT_TYPES = {
    "onefivenine-hierarchy": ["census_district"],
    "onefivenine-mandals": ["mandal"],
    "onefivenine-pins": ["pin"],
    "onefivenine-school-lists": [
        "mandal_school_list", "mandal_college_list",
        "district_school_list", "district_college_list", "district_pin_list",
    ],
    "onefivenine-bus": ["bus_route"],
    "onefivenine-banks": ["bank_list"],
    "onefivenine-rail": ["rail_station", "rail_train"],
    "onefivenine-village-details": ["village_detail"],
    "onefivenine-place-listings": ["places_listing"],
    "onefivenine-places": ["place_detail"],  # discovery-driven (not in sitemap)
}

RE_MANDAL = re.compile(r"^/india/villag/[^/]+/[^/]+/?$")
RE_PIN = re.compile(r"^/india/pincode/\d+/?$")
RE_INFO = re.compile(r"/india/info/(.+)_(\d+)_(School|College|Mandal_Schools|Mandal_Colleges|District_Schools|District_Colleges|District_Pins|Mandal|District)\.html$")
RE_SCHOOL_DETAIL = re.compile(r"/india/(?:info|school)/.+_\d+_School\.html$")
RE_COLLEGE_DETAIL = re.compile(r"/india/info/.+_\d+_College\.html$")
RE_BANK_LIST = re.compile(r"^/india/banks/")
RE_IFSC = re.compile(r"^/india/bank/ifsccode/")
RE_BUS_ROUTE = re.compile(r"_Route\.htm$")
RE_BUS_STAGE = re.compile(r"_Stage\.htm$")
RE_RAIL_STATION = re.compile(r"^/india/Rail/RailwayStation/")
RE_RAIL_TRAIN = re.compile(r"^/india/Rail/RailDetails/")
RE_CENSUS_DISTRICT = re.compile(r"^/india/census/district/")
RE_CENSUS_VILLAGE = re.compile(r"^/india/census/village/")
RE_VILLAGE_DETAIL = re.compile(r"^/india/villages/")
RE_SURNAME = re.compile(r"^/india/india/surname/details/")


def classify(url: str) -> str:
    path = urlsplit(url).path
    if path.startswith("/india/villag/state/"):
        return "state_page"
    if RE_MANDAL.match(path):
        return "mandal"
    if RE_PIN.match(path):
        return "pin"
    m = RE_INFO.search(path)
    if m:
        kind = m.group(3)
        return {
            "School": "school_detail",
            "College": "college_detail",
            "Mandal_Schools": "mandal_school_list",
            "Mandal_Colleges": "mandal_college_list",
            "District_Schools": "district_school_list",
            "District_Colleges": "district_college_list",
            "District_Pins": "district_pin_list",
            "Mandal": "mandal_meta",
            "District": "district_meta",
        }[kind]
    if RE_BANK_LIST.match(path):
        return "bank_list"
    if RE_IFSC.match(path):
        return "ifsc_alias" if "_IfscCode_Is_" in path else "ifsc_detail"
    if RE_BUS_ROUTE.search(path):
        return "bus_route"
    if RE_BUS_STAGE.search(path):
        return "bus_stage"
    if RE_RAIL_STATION.match(path):
        return "rail_station"
    if RE_RAIL_TRAIN.match(path):
        return "rail_train"
    if RE_CENSUS_DISTRICT.match(path):
        return "census_district"
    if RE_CENSUS_VILLAGE.match(path):
        return "census_village"
    if RE_VILLAGE_DETAIL.match(path):
        return "village_detail"
    if RE_SURNAME.match(path):
        return "surname"
    if re.match(r"^/india/villag/[^/]+/?$", path):
        return "district_page"
    if path.startswith("/india/villag/"):
        return "village_other"
    if path.startswith("/india/Listing/"):
        return "places_listing"
    if path.startswith("/india/Places/"):
        return "places_hub"
    if path.startswith("/india/assembly/") or path.startswith("/india/parliament/"):
        return "political"
    if "weather" in path or "temperature" in path:
        return "weather"
    if path.startswith("/india/trace/") or path.startswith("/india/BusStation/"):
        return "misc"
    return "unclassified"


def fetch_bytes(session: requests.Session, url: str, tries: int = 3) -> bytes:
    last = None
    for i in range(tries):
        try:
            r = session.get(url, timeout=60)
            r.raise_for_status()
            return r.content
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1 + i)
    raise RuntimeError(f"{url}: {last}")


def decode_sitemap(url: str, content: bytes) -> str:
    if url.endswith(".gz") or content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    return content.decode("utf-8", "replace")


def locs(xml_text: str) -> list[str]:
    out = re.findall(r"<loc>([^<]+)</loc>", xml_text)
    return [x.strip() for x in out]


def hierarchy_roots(session: requests.Session) -> list[str]:
    """State pages from the home page and district pages from every state page."""
    import html as htmlmod
    home = fetch_bytes(session, BASE + "/").decode("utf-8", "replace")
    state_paths = sorted({htmlmod.unescape(p) for p in re.findall(r'href="(/india/villag/state/[^"#?]+)', home)})
    out = [BASE + canon(BASE, p) for p in state_paths]
    for sp in state_paths:
        try:
            body = fetch_bytes(session, BASE + canon(BASE, sp)).decode("utf-8", "replace")
        except Exception:
            continue
        for p in set(re.findall(r'href="(/india/villag/[^/"#?]+)', body)):
            if p.startswith("/india/villag/state") or "&" in p:
                continue
            out.append(BASE + htmlmod.unescape(p).strip())
    return list(dict.fromkeys(out))


def canon(base: str, href: str) -> str:
    from urllib.parse import urljoin
    p = urlsplit(urljoin(base, href))
    path = "/" + "/".join(s.strip() for s in p.path.split("/") if s.strip())
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=5)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--index", default=INDEX)
    args = ap.parse_args()

    session = requests.Session()
    session.headers["User-Agent"] = UA
    INV.mkdir(parents=True, exist_ok=True)

    index_xml = fetch_bytes(session, args.index).decode("utf-8", "replace")
    sitemaps = locs(index_xml)
    print(f"sitemap files: {len(sitemaps)}", file=sys.stderr)

    def work(sm_url):
        raw = fetch_bytes(session, sm_url)
        text = decode_sitemap(sm_url, raw)
        return sm_url, locs(text)

    types = defaultdict(list)
    counts = defaultdict(int)
    sitemap_report = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for i, (sm_url, urls) in enumerate(ex.map(work, sitemaps), 1):
            sm_types = defaultdict(int)
            for u in urls:
                t = classify(u)
                counts[t] += 1
                sm_types[t] += 1
                if len(types[t]) < 200:  # samples only; full lists for Tier 1 below
                    types[t].append(u)
            sitemap_report.append({"sitemap": sm_url, "urls": len(urls), "types": dict(sm_types)})
            if i % 10 == 0:
                print(f"  {i}/{len(sitemaps)} sitemaps", file=sys.stderr)

    # Full URL lists only for Tier 1 project types, to keep memory/disk sane.
    tier1_types = {t for ts in PROJECT_TYPES.values() for t in ts}
    full = defaultdict(list)

    def work_tier1(sm_url):
        raw = fetch_bytes(session, sm_url)
        text = decode_sitemap(sm_url, raw)
        return [u for u in locs(text) if classify(u) in tier1_types]

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for urls in ex.map(work_tier1, sitemaps):
            for u in urls:
                full[classify(u)].append(u)

    total = sum(counts.values())
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sitemaps": len(sitemaps),
        "total_urls": total,
        "counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
        "samples": {k: v[:args.samples] for k, v in sorted(types.items())},
        "sitemap_files": sitemap_report,
    }
    (INV / "inventory.json").write_text(json.dumps(summary, indent=2))

    for project, ts in PROJECT_TYPES.items():
        urls = []
        for t in ts:
            urls.extend(full.get(t, []))
        (INV / f"{project}.txt").write_text("\n".join(urls) + ("\n" if urls else ""))

    print(f"total URLs: {total}")
    print(f"{'type':26} {'count':>10}  sample")
    for t, c in sorted(counts.items(), key=lambda kv: -kv[1]):
        sample = types[t][0] if types[t] else ""
        print(f"{t:26} {c:10,d}  {sample}")

    # hierarchy roots (states and districts) are not in the sitemap
    try:
        root_urls = hierarchy_roots(session)
        hier_path = INV / "onefivenine-hierarchy.txt"
        existing = [u.strip() for u in hier_path.read_text().splitlines() if u.strip()] if hier_path.exists() else []
        merged = list(dict.fromkeys(existing + root_urls))
        hier_path.write_text("\n".join(merged) + ("\n" if merged else ""))
        counts["state_page"] = sum(1 for u in merged if classify(u) == "state_page")
        counts["district_page"] = sum(1 for u in merged if classify(u) == "district_page")
        summary["counts"] = dict(sorted(counts.items(), key=lambda kv: -kv[1]))
        summary["hierarchy_roots"] = {"states": counts["state_page"], "districts": counts["district_page"]}
        (INV / "inventory.json").write_text(json.dumps(summary, indent=2))
    except Exception as e:  # noqa: BLE001
        print(f"hierarchy roots fetch failed: {e}", file=sys.stderr)

    print("\nTier 1 project lists:")
    for project, ts in PROJECT_TYPES.items():
        n = sum(counts.get(t, 0) for t in ts)
        print(f"  {project:28} {n:8,d}  types={','.join(ts)}")

    if summary["samples"].get("unclassified"):
        print("\nunclassified samples:")
        for u in summary["samples"]["unclassified"]:
            print("  ", u)


if __name__ == "__main__":
    main()
