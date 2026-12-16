#!/usr/bin/env python3
"""Register the onefivenine projects, pools, probes and seed queues.

Run from the family's setup workflow on GitHub Actions (OIDC auth, no secrets)
or locally by scrape-check against its TestHub. Seeds queues from
data/inventory/<project>.txt when present (written by seed_sitemaps.py).
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

from family import FAMILY, PROJECTS, PROBES
from seed_sitemaps import classify

try:
    from scrape_hub_client import (  # type: ignore
        register_project, seed_queue, set_pool, set_probes,
    )
except Exception as e:  # pragma: no cover - local without sdk
    print(f"scrape_hub_client not installed: {e}", file=sys.stderr)
    raise

HERE = Path(__file__).resolve().parent
INV = HERE / "data" / "inventory"

TYPE_ALIASES = {
    "mandal_school_list": "school_list",
    "mandal_college_list": "school_list",
    "district_school_list": "school_list",
    "district_college_list": "school_list",
    "district_pin_list": "school_list",
    "village_other": "mandal",
}
PROJECT_SEED_LIMIT = int(os.environ.get("ONEFIVENINE_SEED_LIMIT", "0") or 0)


def queue_items(project_name: str) -> list[dict]:
    path = INV / f"{project_name}.txt"
    if not path.exists():
        return []
    entries = [line.strip() for line in path.read_text().splitlines() if line.strip()]
    if PROJECT_SEED_LIMIT > 0:
        entries = entries[:PROJECT_SEED_LIMIT]
    items = []
    for entry in entries:
        if "\t" in entry:
            page_type, url = entry.split("\t", 1)
            page_type = TYPE_ALIASES.get(page_type.strip(), page_type.strip())
            url = url.strip()
        else:
            url = entry
            raw_type = classify(url)
            page_type = TYPE_ALIASES.get(raw_type, raw_type)
        h = hashlib.sha1(url.encode()).hexdigest()[:16]
        items.append({
            "key": f"{page_type}:{h}",
            "payload": {"type": page_type, "url": url},
        })
    return items


def main() -> int:
    set_probes(FAMILY, PROBES)
    for p in PROJECTS:
        name = p["name"]
        register_project(
            name,
            title=p.get("title", name),
            unit_label=p.get("unit_label", "page"),
            record_label=p.get("record_label", "record"),
        )
        pool_kwargs = dict(
            task=p.get("task", "crawl"),
            target=p["target"],
            env=p.get("env", {}),
            probe=p.get("probe", ""),
            threads=1,
            delay_ms=2000,
            max_workers=2,   # 2 workers x 0.5 req/s = 1 req/s; local batch hit 429 at 2.7 req/s
        )
        hub_proxy = os.environ.get("ONEFIVENINE_HUB_PROXY", "").strip()
        if hub_proxy:
            pool_kwargs["proxy"] = hub_proxy  # e.g. "IN" to spread work across hub Mumbai IPs
        set_pool(name, FAMILY, **pool_kwargs)
        items = queue_items(name)
        if items:
            # seed in chunks to keep requests bounded
            for i in range(0, len(items), 5000):
                seed_queue(name, items[i:i + 5000])
            print(f"{name}: seeded {len(items)} items")
        else:
            print(f"{name}: no inventory file at {INV / (name + '.txt')}; queue not seeded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
