#!/usr/bin/env python3
"""Compare what sampled village pages show with what the parser extracts.

    python scripts/survey_analyse.py data/resurvey/pages_villages

Reads <dir>/index.tsv and <dir>/raw/*.html.gz from survey_fetch.py and prints:
  - page kinds (Village / Town / Locality name label, 404, other)
  - every identity-box label seen, with how often, and whether the parser keeps it
  - every section heading (village name replaced by <V>), with how often
  - per field: pages where the page shows it vs pages where the parser filled it
  - AJAX "method=" endpoints referenced by the page scripts
Writes the same as JSON to <dir>/survey.json.
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from lxml import html as lhtml

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from onefivenine.parsers import parse_page  # noqa: E402
from onefivenine.parsers import village as vp  # noqa: E402

NAME_RE = re.compile(r"\b(Village|Town|Locality|City|Area) Name\s*:", re.I)
LABEL_RE = re.compile(r"^\s*([A-Za-z][A-Za-z /()&.-]{1,40}?)\s*:\s*(.*)$")

# page evidence -> parsed field it should land in
SECTION_FIELDS = {
    "census": ("Census Parameter", lambda vd: vd.get("census")),
    "languages": ("Languages spoken in", lambda vd: vd.get("languages")),
    "highways": ("Highways", lambda vd: vd.get("highways")),
    "rivers": ("Rivers Near", lambda vd: vd.get("rivers")),
    "nearby_villages": ("Nearby Villages", lambda vd: vd.get("nearby_villages")),
    "rail_stations": ("By Rail", lambda vd: vd.get("rail_stations")),
    "road_towns": ("By Road", lambda vd: vd.get("road_towns")),
    "polling_stations": ("Polling Stations", lambda vd: vd.get("polling_stations")),
    "health_centres": ("Health Cent", lambda vd: vd.get("health_centres")),
    "borders": ("Border", lambda vd: vd.get("borders")),
}


def top_labels(doc):
    """All 'Label : value' lines in the identity box, whatever the label."""
    box = None
    for el in doc.xpath("//div[contains(@class,'boxinside2')]"):
        if NAME_RE.search(el.text_content()):
            box = el
            break
    if box is None:
        return {}
    out = {}
    for line in vp._lines_with_breaks(box):
        m = LABEL_RE.match(line)
        if m:
            key = vp._norm(m.group(1)).lower()
            out.setdefault(key, vp._norm(m.group(2)))
    return out


def main(argv=None):
    d = Path((argv or sys.argv[1:])[0])
    rows = [l.split("\t") for l in (d / "index.tsv").read_text().splitlines() if l]
    kinds = Counter()
    kinds_by_group = defaultdict(Counter)
    labels = Counter()
    label_examples = {}
    sections = Counter()
    endpoints = Counter()
    shown = Counter()
    parsed = Counter()
    shown_not_parsed = defaultdict(list)
    statuses = Counter()
    sarpanch_bad = 0
    pages = 0
    for n, group, url, status, final, size in rows:
        group = group.split(":")[0]
        body = gzip.decompress((d / "raw" / f"{n}.html.gz").read_bytes()).decode("utf-8", "replace")
        if status != "200":
            kinds[f"http {status}"] += 1
            kinds_by_group[group][f"http {status}"] += 1
            continue
        m = NAME_RE.search(re.sub(r"<[^>]+>", " ", body))
        kind = (m.group(1).title() + " Name") if m else ("district page" if "/india/villag/" in final else "no name label")
        kinds[kind] += 1
        kinds_by_group[group][kind] += 1
        if not m:
            continue
        pages += 1
        doc = lhtml.fromstring(body)
        tl = top_labels(doc)
        for k, v in tl.items():
            labels[k] += 1
            label_examples.setdefault(k, v[:60])
        secs = vp._flatten_sections(doc)
        title_name = vp._norm(doc.xpath("string(//title)")).split(" Village")[0].split(" Town")[0].split(",")[0]
        for s in secs:
            name = s["name"]
            if title_name:
                name = name.replace(title_name, "<V>")
            name = re.sub(r"\d+", "#", name)[:70]
            sections[name] += 1
        for e in set(re.findall(r"method=([A-Za-z]+)", body)):
            endpoints[e] += 1
        res = parse_page("village_detail", body, final)
        statuses[res["status"]] += 1
        vd = next((x for _, x in res.get("records", []) if x.get("_table") == "village_detail"), {})
        if (vd.get("sarpanch") or "").lower().startswith("pincode"):
            sarpanch_bad += 1
        text = vp._norm(lhtml.fromstring(body).text_content())
        for field, (needle, get) in SECTION_FIELDS.items():
            on_page = needle.lower() in text.lower()
            got = bool(get(vd))
            shown[field] += on_page
            parsed[field] += got
            if on_page and not got and len(shown_not_parsed[field]) < 5:
                shown_not_parsed[field].append(final)
        for key in ("lgd code", "block name", "gram panchayat", "sarpanch name", "pin code", "elevation / altitude"):
            val = tl.get(key, "")
            junk = (not val) or val.lower().startswith(("update", "enter", "pincode", "correct"))
            shown[key] += not junk
            fld = {"lgd code": "lgd_code", "block name": "block_name", "gram panchayat": "gram_panchayat",
                   "sarpanch name": "sarpanch", "pin code": "pin_code", "elevation / altitude": "elevation_m"}[key]
            pv = vd.get(fld)
            parsed[key] += bool(pv) and not str(pv).lower().startswith("pincode")
    out = {
        "pages": len(rows), "parsed_pages": pages, "kinds": kinds,
        "kinds_by_group": {g: dict(c) for g, c in kinds_by_group.items()},
        "parse_status": statuses,
        "identity_labels": {k: {"pages": c, "kept_by_parser": k in KNOWN_KEYS, "example": label_examples[k]}
                            for k, c in labels.most_common()},
        "sections": dict(sections.most_common(120)),
        "fields_shown_vs_parsed": {k: {"shown": shown[k], "parsed": parsed[k]} for k in shown},
        "shown_not_parsed_examples": shown_not_parsed,
        "sarpanch_pincode_bug": sarpanch_bad,
        "ajax_methods": dict(endpoints.most_common()),
    }
    (d / "survey.json").write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(json.dumps(out, indent=1, ensure_ascii=False)[:20000])
    return 0


KNOWN_KEYS = {"village name", "town name", "lgd code", "block name", "taluk name", "tehsil name",
              "district", "state", "division", "elevation / altitude",
              "telephone code / std code", "assembly constituency", "assembly mla",
              "lok sabha constituency", "parliament mp", "sarpanch name", "pin code",
              "post office name", "grama panchayat", "gram panchayat"}

if __name__ == "__main__":
    sys.exit(main())
