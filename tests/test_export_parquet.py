"""Smoke test for SQLite -> Parquet export."""
from __future__ import annotations

import json
import sqlite3

import duckdb
import pytest

from export_parquet import main as export_main

pytest.importorskip("duckdb")


def test_export_parquet(tmp_path):
    dbdir = tmp_path / "db"
    dbdir.mkdir()
    con = sqlite3.connect(dbdir / "shard_0000.sqlite")
    con.execute("CREATE TABLE village_detail (id TEXT, name TEXT)")
    con.execute("INSERT INTO village_detail VALUES ('v1','Alalpur')")
    con.execute("CREATE TABLE empty_table (id TEXT)")
    con.commit()
    con.close()
    out = tmp_path / "parquet"
    rc = export_main(["--db-dir", str(dbdir), "--out", str(out)])
    assert rc == 0
    man = json.loads((out / "_manifest.json").read_text())
    assert man["tables"]["village_detail"]["rows"] == 1
    assert "empty_table" not in man["tables"]
    pq = out / "village_detail" / "shard_0000__village_detail.parquet"
    assert pq.exists()
    d = duckdb.connect()
    assert d.execute(f"SELECT name FROM read_parquet('{pq}')").fetchall() == [("Alalpur",)]
