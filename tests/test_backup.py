"""Backup and restore: PostgreSQL (pg_dump / pg_restore) and SQLite (file copy).

The PostgreSQL tests run when TEST_DATABASE_URL is set and pg_dump is installed; the SQLite ones otherwise.
"""
import os
import subprocess
from datetime import datetime

import pytest
from sqlalchemy import create_engine, text

from app import backup, database

ON_POSTGRES = bool(os.getenv("TEST_DATABASE_URL"))
sqlite_only = pytest.mark.skipif(ON_POSTGRES, reason="SQLite backup")
postgres_only = pytest.mark.skipif(not ON_POSTGRES, reason="PostgreSQL backup")


@pytest.fixture
def pg_tools():
    try:
        return backup._pg_tool("pg_dump"), backup._pg_tool("pg_restore")
    except SystemExit:
        pytest.skip("pg_dump / pg_restore are not installed")


def _qty(c):
    return c.get("/api/inventory").json()[0]["qty_on_hand"]


def _stop_app_connections():
    """A restore needs the app stopped: close the app's pooled connections."""
    database.state.engine.dispose()
    if database.state.write_engine is not database.state.engine:
        database.state.write_engine.dispose()


# ---------- SQLite ----------

@sqlite_only
def test_sqlite_backup_and_restore(empty_client, make_part, tmp_path):
    c = empty_client
    url = database.state.url
    part = make_part("AP10001", "Vertical Support")
    c.post("/api/inventory/receipt", json={"part_id": part["id"], "qty": 200, "rate": 60})

    saved = backup.backup(tmp_path / "backups", keep=2, url=url)
    assert saved.is_file() and saved.name.startswith("aadhya-")

    c.post("/api/inventory/receipt", json={"part_id": part["id"], "qty": 50})
    assert _qty(c) == 250

    _stop_app_connections()
    aside = backup.restore(saved, url=url)
    assert (aside / "test.db").is_file()  # previous data kept aside
    database.configure(url)
    assert _qty(c) == 200


@sqlite_only
def test_sqlite_backup_keeps_only_the_latest(empty_client, tmp_path):
    url = database.state.url
    folder = tmp_path / "backups"
    folder.mkdir()
    for stamp in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (folder / f"aadhya-{stamp}.db").write_bytes(b"")
    backup.backup(folder, keep=2, url=url)
    kept = sorted(p.name for p in folder.glob("aadhya-*.db"))
    assert len(kept) == 2 and kept[0] == "aadhya-20260103-000000.db"


# ---------- PostgreSQL ----------

@postgres_only
def test_postgres_backup_and_restore(empty_client, make_part, tmp_path, pg_tools):
    c = empty_client
    url = database.state.url
    part = make_part("AP10001", "Vertical Support")
    c.post("/api/inventory/receipt", json={"part_id": part["id"], "qty": 200, "rate": 60})

    saved = backup.backup(tmp_path / "backups", keep=2, url=url)  # taken while the app is running
    assert saved.is_file() and saved.suffix == ".dump" and saved.stat().st_size > 0

    c.post("/api/inventory/receipt", json={"part_id": part["id"], "qty": 50})
    assert _qty(c) == 250

    _stop_app_connections()
    aside = backup.restore(saved, url=url, safety_dir=tmp_path / "backups")
    assert aside.is_file() and aside.name.startswith("before-restore-")  # what was there is kept as a backup file
    assert _qty(c) == 200

    # the previous data can itself be restored
    _stop_app_connections()
    backup.restore(aside, url=url, safety_dir=tmp_path / "backups")
    assert _qty(c) == 250


@postgres_only
def test_postgres_restore_removes_tables_the_backup_does_not_have(empty_client, make_part, tmp_path, pg_tools):
    """Restoring an old backup into a newer version of the app must not leave the newer tables behind."""
    c = empty_client
    url = database.state.url
    make_part("AP10001", "Vertical Support")
    saved = backup.backup(tmp_path / "backups", url=url)

    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE newer_feature (id integer)"))
    engine.dispose()

    _stop_app_connections()
    backup.restore(saved, url=url, safety_dir=tmp_path / "backups")
    engine = create_engine(url)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.newer_feature')")).scalar() is None
    engine.dispose()
    assert len(c.get("/api/parts").json()) == 1


@postgres_only
def test_postgres_restore_refuses_while_the_app_is_running(empty_client, make_part, tmp_path, pg_tools):
    c = empty_client
    url = database.state.url
    part = make_part("AP10001", "Vertical Support")
    saved = backup.backup(tmp_path / "backups", url=url)
    c.post("/api/inventory/receipt", json={"part_id": part["id"], "qty": 5})
    assert _qty(c) == 5  # the app holds a connection now

    with pytest.raises(SystemExit) as stop:
        backup.restore(saved, url=url, safety_dir=tmp_path / "backups")
    assert "still running" in str(stop.value)
    assert _qty(c) == 5  # nothing was touched


@postgres_only
def test_postgres_failed_restore_puts_the_previous_data_back(empty_client, make_part, tmp_path, pg_tools, monkeypatch):
    c = empty_client
    url = database.state.url
    part = make_part("AP10001", "Vertical Support")
    c.post("/api/inventory/receipt", json={"part_id": part["id"], "qty": 200})
    saved = backup.backup(tmp_path / "backups", url=url)
    c.post("/api/inventory/receipt", json={"part_id": part["id"], "qty": 50})

    real_run = backup._run
    state = {"failed": False}

    def flaky_run(cmd, env):
        loading = "--clean" in cmd and not state["failed"]  # the first load of data fails, the undo works
        if loading:
            state["failed"] = True
            return subprocess.CompletedProcess(cmd, 1, "", "pg_restore: error: simulated failure")
        return real_run(cmd, env)

    monkeypatch.setattr(backup, "_run", flaky_run)
    _stop_app_connections()
    with pytest.raises(SystemExit) as stop:
        backup.restore(saved, url=url, safety_dir=tmp_path / "backups")
    assert "put back" in str(stop.value) and "simulated failure" in str(stop.value)
    assert _qty(c) == 250  # exactly as before the attempt


@postgres_only
def test_postgres_backup_keeps_only_the_latest(empty_client, tmp_path, pg_tools):
    url = database.state.url
    folder = tmp_path / "backups"
    folder.mkdir()
    for stamp in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (folder / f"aadhya-{stamp}.dump").write_bytes(b"")
    (folder / "before-restore-20260101-000000.dump").write_bytes(b"")  # safety copies are never pruned
    backup.backup(folder, keep=2, url=url)
    kept = sorted(p.name for p in folder.glob("aadhya-*.dump"))
    assert len(kept) == 2 and kept[0] == "aadhya-20260103-000000.dump"
    assert (folder / "before-restore-20260101-000000.dump").exists()


@postgres_only
def test_postgres_restore_rejects_a_file_that_is_not_a_backup(empty_client, tmp_path, pg_tools):
    junk = tmp_path / "junk.dump"
    junk.write_text("this is not a database backup")
    with pytest.raises(SystemExit) as stop:
        backup.restore(junk, url=database.state.url, safety_dir=tmp_path)
    assert "not a usable backup" in str(stop.value)


def test_two_backups_in_the_same_second_are_both_kept(empty_client, tmp_path, monkeypatch):
    if ON_POSTGRES:
        try:
            backup._pg_tool("pg_dump")
            backup._pg_tool("pg_restore")
        except SystemExit:
            pytest.skip("pg_dump / pg_restore are not installed")

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 9, 29, 10, 0, 0)

    monkeypatch.setattr(backup, "datetime", Frozen)
    first = backup.backup(tmp_path / "backups", url=database.state.url)
    second = backup.backup(tmp_path / "backups", url=database.state.url)
    assert first != second and first.is_file() and second.is_file()


def test_missing_backup_file_is_reported(empty_client, tmp_path):
    with pytest.raises(SystemExit) as stop:
        backup.restore(tmp_path / "nope.dump", url=database.state.url)
    assert "not found" in str(stop.value)


# ---------- the connection address's ?sslmode ----------

def test_sslmode_in_the_address_reaches_both_psycopg_and_the_pg_tools(monkeypatch):
    """A managed database's address ends in ?sslmode=require. It used to be dropped, so the backup tool's own
    connections fell back to libpq's "try TLS" (reviewer, 6 Oct 2026)."""
    url = "postgresql+psycopg://u:secret@db.example.com:25060/aadhya?sslmode=require"
    assert backup._pg_args(url)[1]["PGSSLMODE"] == "require"
    seen = {}
    monkeypatch.setattr(backup.psycopg, "connect", lambda **kw: seen.update(kw) or "connection")
    assert backup._connect(url) == "connection"
    assert seen["sslmode"] == "require" and seen["host"] == "db.example.com"


def test_no_sslmode_in_the_address_changes_nothing(monkeypatch):
    url = "postgresql+psycopg://u:secret@127.0.0.1:5432/aadhya"
    monkeypatch.delenv("PGSSLMODE", raising=False)
    assert "PGSSLMODE" not in backup._pg_args(url)[1]
    seen = {}
    monkeypatch.setattr(backup.psycopg, "connect", lambda **kw: seen.update(kw) or "connection")
    backup._connect(url)
    assert "sslmode" not in seen
