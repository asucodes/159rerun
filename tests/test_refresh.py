"""Refresh semantics: per-page set replacement, edge expiry, aliases, parsed hashes."""
from __future__ import annotations

import tempfile
from pathlib import Path

from onefivenine import records
from load import Loader


def _row(conn, sql, *args):
    return conn.execute(sql, args).fetchall()


def _records_for_page(final_url):
    v = records.node("village", "village:/india/villages/Gaya/Belaganj/Alalpur",
                     name="Alalpur", canonical_url=final_url)
    l1 = records.listing_item(final_url, "s", 1, "one", None, None, {})
    l2 = records.listing_item(final_url, "s", 2, "two", None, None, {})
    e1 = records.edge("village", v[0], "pin", "pin:1", "has_pin", page_url=final_url, ordinal=1)
    e2 = records.edge("village", v[0], "pin", "pin:2", "has_pin", page_url=final_url, ordinal=2)
    return [v, l1, l2, e1, e2]


def test_page_replace_set_and_edge_expiry(tmp_path):
    db = tmp_path / "t.sqlite"
    loader = Loader(db)
    final_url = "https://www.onefivenine.com/india/villages/Gaya/Belaganj/Alalpur"
    req_old = "https://www.onefivenine.com/india/villages/Gaya/Belaganj/Alalpur-old"
    parsed = _records_for_page(final_url)
    page_recs = records.page_records(req_old, final_url, "village_detail", 200, parsed, "raw/key")
    # there is an alias because requested path != final path
    alias = [d for _, d in page_recs if d.get("_table") == "geo_alias"]
    assert len(alias) == 1
    assert alias[0]["old_id"].endswith("/Alalpur-old")
    assert alias[0]["node_id"] == "village:/india/villages/Gaya/Belaganj/Alalpur"
    assert loader.conn.execute("SELECT COUNT(*) FROM page").fetchone()[0] == 0

    # group page data + parsed records into load_page
    grouped = [d for _, d in page_recs] + [d for _, d in parsed]
    loader.load_page(final_url, grouped)
    assert _row(loader.conn, "SELECT COUNT(*) FROM listing_item WHERE page_url=?", final_url) == [(2,)]
    assert _row(loader.conn, "SELECT label FROM listing_item WHERE page_url=? AND ordinal=1", final_url) == [("one",)]
    assert _row(loader.conn, "SELECT COUNT(*) FROM geo_edge_source WHERE page_url=?", final_url) == [(2,)]
    assert _row(loader.conn, "SELECT COUNT(*) FROM geo_edge WHERE expired_at IS NULL") == [(2,)]
    assert _row(loader.conn, "SELECT old_id,node_id FROM geo_alias")[0][1] == "village:/india/villages/Gaya/Belaganj/Alalpur"

    # Re-crawl: list gets shorter/reordered and one edge disappears.
    v = records.node("village", "village:/india/villages/Gaya/Belaganj/Alalpur",
                     name="Alalpur", canonical_url=final_url)
    l1_new = records.listing_item(final_url, "s", 1, "one-updated", None, None, {})
    e1 = records.edge("village", v[0], "pin", "pin:1", "has_pin", page_url=final_url, ordinal=1)
    new_parsed = [v, l1_new, e1]
    page_new = records.page_records(final_url, final_url, "village_detail", 200, new_parsed, "raw/key2")
    loader.load_page(final_url, [d for _, d in page_new] + [d for _, d in new_parsed])

    labels = _row(loader.conn, "SELECT ordinal,label FROM listing_item WHERE page_url=? ORDER BY ordinal", final_url)
    assert labels == [(1, "one-updated")]  # stale ordinal 2 removed
    sources = _row(loader.conn, "SELECT dst_id FROM geo_edge_source WHERE page_url=? ORDER BY dst_id", final_url)
    assert sources == [("pin:1",)]  # stale edge source removed
    exp = _row(loader.conn, "SELECT dst_id, expired_at FROM geo_edge ORDER BY dst_id")
    assert exp[0][0] == "pin:1" and exp[0][1] is None
    assert exp[1][0] == "pin:2" and exp[1][1] is not None  # expired, not deleted

    # Edge still asserted by another page must NOT expire when this page drops it.
    page2 = "https://www.onefivenine.com/india/villages/Gaya/Belaganj/Other"
    v2 = records.node("village", "village:/india/villages/Gaya/Belaganj/Other", name="Other", canonical_url=page2)
    # page2 asserts the same edge key (village Alalpur -> pin:2) as a second source
    e2_shared = records.edge("village", v[0], "pin", "pin:2", "has_pin", page_url=page2, ordinal=1)
    loader.load_page(page2, [d for _, d in records.page_records(page2, page2, "village_detail", 200, [v2, e2_shared], None)]
                     + [d for _, d in [v2, e2_shared]])
    key = ("village", v[0], "pin", "pin:2", "has_pin")
    assert loader.conn.execute(
        "SELECT expired_at FROM geo_edge WHERE src_type=? AND src_id=? AND dst_type=? AND dst_id=? AND rel=?",
        key,
    ).fetchone()[0] is None
    # refresh page1 (drops pin:2) while page2 still asserts it -> stays active
    loader.load_page(final_url, [d for _, d in records.page_records(final_url, final_url, "village_detail", 200, new_parsed, None)]
                     + [d for _, d in new_parsed])
    assert loader.conn.execute(
        "SELECT expired_at FROM geo_edge WHERE src_type=? AND src_id=? AND dst_type=? AND dst_id=? AND rel=?",
        key,
    ).fetchone()[0] is None
    assert loader.conn.execute(
        "SELECT COUNT(*) FROM geo_edge_source WHERE page_url=?", (page2,)
    ).fetchone()[0] == 1
    # refresh page2 without the edge -> no sources left -> expired
    loader.load_page(page2, [d for _, d in records.page_records(page2, page2, "village_detail", 200, [v2], None)] + [v2[1]])
    assert loader.conn.execute(
        "SELECT expired_at FROM geo_edge WHERE src_type=? AND src_id=? AND dst_type=? AND dst_id=? AND rel=?",
        key,
    ).fetchone()[0] is not None
    loader.close()


def test_parsed_content_hash_ignores_raw_html_and_changes_with_content():
    r1 = [("a", {"_table": "x", "id": "a", "v": 1})]
    r2 = [("a", {"_table": "x", "v": 1, "id": "a"})]  # key order only
    r3 = [("a", {"_table": "x", "id": "a", "v": 2})]
    h1 = records.parsed_content_hash(r1)
    assert h1 == records.parsed_content_hash(r2)
    assert h1 != records.parsed_content_hash(r3)
    # page record carries parsed hash, requested_url, and content_hash None for empty parse
    pr = records.page_records("https://x/old", "https://x/new", "village_detail", 200, r1, "k")
    pd = pr[0][1]
    assert pd["requested_url"] == "https://x/old"
    assert pd["content_hash"] == h1
    empty = records.page_records("https://x/new", "https://x/new", "village_detail", 200, [], None)
    assert empty[0][1]["content_hash"] is None
