"""Record builders shared by parsers.

Every record written with hub.record(rid, data) carries a `_table` key so the
loader can route it to the relational table. Parser output is lists of
(rid, data) plus counts/warnings.
"""
from __future__ import annotations

import hashlib
import json


def parsed_content_hash(records) -> str:
    """Hash of the parsed record set (not raw HTML): ads/widgets/chrome changes
    do not change it. Records are sorted by id; field order is canonical."""
    h = hashlib.sha256()
    for rid, data in sorted(records, key=lambda x: str(x[0])):
        h.update(str(rid).encode("utf-8"))
        h.update(b"\0")
        h.update(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def node(node_type: str, rid: str, *, name: str, parent_id=None, state_id=None,
         district_id=None, taluk_id=None, kind=None, canonical_url=None,
         attrs=None, **extra):
    data = {
        "_table": "geo_node",
        "id": rid,
        "type": node_type,
        "name": name,
        "parent_id": parent_id,
        "state_id": state_id,
        "district_id": district_id,
        "taluk_id": taluk_id,
        "kind": kind,
        "canonical_url": canonical_url,
        "attrs": attrs or {},
    }
    data.update({k: v for k, v in extra.items() if v is not None})
    return rid, data


def edge(src_type: str, src_id: str, dst_type: str, dst_id: str, rel: str,
         *, attrs=None, page_url=None, ordinal=None):
    key = f"edge:{src_type}:{src_id}->{dst_type}:{dst_id}:{rel}"
    data = {
        "_table": "geo_edge",
        "src_type": src_type,
        "src_id": src_id,
        "dst_type": dst_type,
        "dst_id": dst_id,
        "rel": rel,
        "attrs": attrs or {},
        "page_url": page_url,
        "ordinal": ordinal,
    }
    return key, data


def listing_item(page_url: str, section: str, ordinal: int, label: str,
                 href: str | None, resolved_id: str | None = None,
                 raw=None):
    import hashlib
    h = hashlib.sha1(f"{page_url}|{section}|{ordinal}".encode()).hexdigest()[:16]
    rid = f"listing:{h}"
    data = {
        "_table": "listing_item",
        "page_url": page_url,
        "section": section,
        "ordinal": ordinal,
        "label": label,
        "href": href,
        "resolved_node_id": resolved_id,
        "raw": raw or {},
    }
    return rid, data


def url_alias(old_path: str, node_id: str, reason: str = "redirect"):
    return f"alias:{old_path}", {
        "_table": "geo_alias",
        "old_id": old_path,
        "node_id": node_id,
        "reason": reason,
    }


def primary_node_id(records, final_url: str):
    """The geo_node record whose canonical_url is this page (if any)."""
    from . import ids
    target = ids.canonical_path(final_url)
    best = None
    for rid, data in records:
        if data.get("_table") == "geo_node":
            cu = data.get("canonical_url")
            if cu and ids.canonical_path(cu) == target:
                return rid
            if best is None:
                best = rid
    return best or ids.canonical_path(final_url)


def page_records(requested_url: str, final_url: str, page_type: str, status,
                 parsed_records, raw_key=None, fetched_at=None):
    """Page provenance record + geo_alias when the fetch redirected.

    content_hash is the parsed-content hash (None for an empty/soft404 parse).
    """
    import time as _time
    from . import ids
    out = []
    h = parsed_content_hash(parsed_records) if parsed_records else None
    page_data = {
        "_table": "page",
        "url": final_url,
        "requested_url": requested_url,
        "canonical_url": final_url,
        "entity_type": page_type,
        "fetched_at": fetched_at or _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
        "status": status,
        "content_hash": h,
        "raw_key": raw_key,
    }
    out.append(("page:" + final_url, page_data))
    if requested_url and ids.canonical_path(requested_url) != ids.canonical_path(final_url):
        old_path = ids.canonical_path(requested_url)
        out.append(url_alias(old_path, primary_node_id(parsed_records or [], final_url), "redirect"))
    return out


def domain_record(table: str, rid: str, **fields):
    data = {"_table": table, "id": rid}
    data.update({k: v for k, v in fields.items()})
    return rid, data
