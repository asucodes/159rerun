"""scripts/clean_export.py: one row per primary key across stacked runs."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import clean_export  # noqa: E402


def _write(con, path, sql):
    con.execute(f"COPY ({sql}) TO '{path}' (FORMAT PARQUET)")


def test_dedupes_by_key_and_merges_seen_times(tmp_path):
    src = tmp_path / "state"
    (src / "parquet").mkdir(parents=True)
    con = duckdb.connect()
    # Same taluk node from three runs, as in the Arunachal export.
    _write(con, src / "parquet" / "geo_node.parquet", """
        SELECT * FROM (VALUES
          ('taluk:a', 'taluk', 'Old name', '2026-12-17T00:44:31Z', '2026-12-17T00:44:31Z'),
          ('taluk:a', 'taluk', 'New name', '2026-12-17T15:39:52Z', '2026-12-17T15:39:52Z'),
          ('taluk:a', 'taluk', 'Mid name', '2026-12-17T15:15:15Z', '2026-12-17T15:15:15Z'),
          ('taluk:b', 'taluk', 'Other',    '2026-12-17T15:15:15Z', '2026-12-17T15:15:15Z')
        ) t(id, type, name, first_seen_at, last_seen_at)""")
    _write(con, src / "parquet" / "village_detail.parquet", """
        SELECT * FROM (VALUES
          ('v:1', 'Pangin', 'Arunachal East'),
          ('v:1', 'Pangin', 'Arunachal East'),
          ('v:2', 'assembly constituency', 'parliamentary constituency')
        ) t(id, assembly_constituency, parliament_constituency)""")
    (src / "_manifest.json").write_text(json.dumps({"state": "Test", "tables": {}}))

    out = tmp_path / "clean"
    assert clean_export.main([str(src), "--out", str(out)]) == 0

    nodes = con.execute(
        f"SELECT id, name, first_seen_at, last_seen_at FROM read_parquet('{out}/parquet/geo_node.parquet') ORDER BY id"
    ).fetchall()
    assert nodes == [
        ("taluk:a", "New name", "2026-12-17T00:44:31Z", "2026-12-17T15:39:52Z"),
        ("taluk:b", "Other", "2026-12-17T15:15:15Z", "2026-12-17T15:15:15Z"),
    ]
    vd = con.execute(
        f"SELECT * FROM read_parquet('{out}/parquet/village_detail.parquet') ORDER BY id"
    ).fetchall()
    assert vd == [("v:1", "Pangin", "Arunachal East"), ("v:2", None, None)]

    m = json.loads((out / "_manifest.json").read_text())
    assert m["state"] == "Test"
    assert m["tables"]["geo_node"]["rows"] == 2
    assert m["cleaned"]["removed_duplicate_rows"] == {"geo_node": 2, "village_detail": 1}
    assert m["cleaned"]["suffix_values_blanked"] == 2


def test_refuses_existing_out(tmp_path):
    (tmp_path / "state" / "parquet").mkdir(parents=True)
    (tmp_path / "clean").mkdir()
    assert clean_export.main([str(tmp_path / "state"), "--out", str(tmp_path / "clean")]) == 2


def test_blanks_form_junk_and_fixes_title_names(tmp_path):
    src = tmp_path / "state"
    (src / "parquet").mkdir(parents=True)
    con = duckdb.connect()
    _write(con, src / "parquet" / "village_detail.parquet", """
        SELECT * FROM (VALUES
          ('v:1', 'Alpha', 'PinCode :', 'Commodities Prices : Piler Market / Mandi', 'Real MP'),
          ('v:2', 'Beta (बीटा) Locality, Somedistrict District, Somestate', 'R. Kumar', 'Beta B.O', 'PinCode :'),
          ('v:3', 'Gamma Town', 'Update Sarpanch Name', 'PinCode :', NULL)
        ) t(id, name, sarpanch, post_office, mp)""")
    (src / "_manifest.json").write_text(json.dumps({"state": "Test", "tables": {}}))
    out = tmp_path / "clean"
    assert clean_export.main([str(src), "--out", str(out)]) == 0
    rows = con.execute(
        f"SELECT id, name, sarpanch, post_office, mp FROM read_parquet('{out}/parquet/village_detail.parquet') ORDER BY id"
    ).fetchall()
    assert rows == [
        ("v:1", "Alpha", None, None, "Real MP"),
        ("v:2", "Beta", "R. Kumar", "Beta B.O", None),
        ("v:3", "Gamma Town", None, None, None),
    ]
    m = json.loads((out / "_manifest.json").read_text())
    assert m["cleaned"]["junk_values_fixed"] == {
        "village_detail.sarpanch": 2, "village_detail.post_office": 2,
        "village_detail.mp": 1, "village_detail.name_was_page_title": 1}


def test_exclude_leaves_table_out_and_records_it(tmp_path):
    src = tmp_path / "state"
    (src / "parquet").mkdir(parents=True)
    con = duckdb.connect()
    _write(con, src / "parquet" / "village_talk.parquet", "SELECT 't:1' AS id, 'hello' AS text")
    _write(con, src / "parquet" / "geo_alias.parquet", "SELECT 'a' AS old_id, 'b' AS node_id")
    (src / "_manifest.json").write_text(json.dumps({"tables": {}}))
    out = tmp_path / "clean"
    assert clean_export.main([str(src), "--out", str(out), "--exclude", "village_talk",
                              "--exclude-reason", "personal data"]) == 0
    assert not (out / "parquet" / "village_talk.parquet").exists()
    m = json.loads((out / "_manifest.json").read_text())
    assert m["excluded_tables"] == [{"table": "village_talk", "reason": "personal data"}]
    assert "village_talk" not in m["tables"]
