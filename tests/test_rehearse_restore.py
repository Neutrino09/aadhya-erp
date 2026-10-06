"""The restore rehearsal (app/rehearse_restore.py): a backup of a real database is restored into a temporary
database and checked. PostgreSQL only (it needs TEST_DATABASE_URL, TEST_PG_ADMIN_URL and pg_dump)."""
import os
import re

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app import backup, database, rehearse_restore

SOURCE = os.getenv("TEST_DATABASE_URL")
ADMIN = os.getenv("TEST_PG_ADMIN_URL")
pytestmark = pytest.mark.skipif(not (SOURCE and ADMIN), reason="needs TEST_DATABASE_URL and TEST_PG_ADMIN_URL")


@pytest.fixture
def pg_tools():
    try:
        backup._pg_tool("pg_dump"), backup._pg_tool("pg_restore")
    except SystemExit:
        pytest.skip("pg_dump / pg_restore are not installed")


def _scratch_databases():
    engine = create_engine(ADMIN, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            return {r[0] for r in conn.execute(text("SELECT datname FROM pg_database WHERE datname LIKE 'aadhya_rehearsal_%'"))}
    finally:
        engine.dispose()


def _source_fingerprint():
    engine = create_engine(SOURCE)
    try:
        with engine.connect() as conn:
            tables = [r[0] for r in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"))]
            return {t: conn.execute(text(f'SELECT count(*) FROM "{t}"')).scalar() for t in tables}
    finally:
        engine.dispose()


def _busy(client):
    """Some real activity: stock in, a count, production of a set, so every kind of table has rows."""
    items = client.get("/api/items").json()
    lines = client.get(f"/api/items/{items[0]['id']}").json()["lines"]
    for line in lines:
        assert client.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"] * 6, "rate": 10}).status_code == 201
    t2 = next(s for s in client.get("/api/sets").json() if s["code"] == "T2-SET")
    assert client.post(f"/api/sets/{t2['id']}/record", json={"count": 2}).status_code == 201


def test_a_restore_of_a_busy_database_passes_and_changes_nothing(client, pg_tools, capsys):
    _busy(client)
    before_dbs, before_rows = _scratch_databases(), _source_fingerprint()
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is True
    out = capsys.readouterr().out
    assert "RESTORE REHEARSAL PASSED" in out and "FAIL" not in out
    for must in ("backup taken", "every table came back", "row counts match", "database version", "guard came back",
                 "deleting its entries is refused", "migrations run", "stock adds up", "no part has negative stock",
                 "document numbers"):
        assert must in out, must
    assert _scratch_databases() == before_dbs, "the temporary database was not removed"
    assert _source_fingerprint() == before_rows, "the source changed"


def test_a_database_whose_stock_does_not_add_up_fails(client, pg_tools, capsys):
    """A backup of damaged data restores fine but the rehearsal says so: stock that isn't the sum of its movements."""
    _busy(client)
    before_dbs = _scratch_databases()
    engine = create_engine(SOURCE, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            conn.execute(text("UPDATE inventory SET qty_on_hand = qty_on_hand + 7 WHERE part_id = (SELECT min(part_id) FROM stock_transactions)"))
    finally:
        engine.dispose()
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is False
    out = capsys.readouterr().out
    assert "FAIL  stock adds up" in out and "RESTORE REHEARSAL FAILED" in out
    assert _scratch_databases() == before_dbs, "the temporary database was not removed"


def test_it_refuses_a_remote_place_for_the_temporary_database(client, pg_tools):
    remote = str(make_url(ADMIN).set(host="db.example.com"))
    with pytest.raises(SystemExit, match="this computer only"):
        rehearse_restore.rehearse(SOURCE, remote)


def test_it_refuses_an_admin_url_without_a_host(client, pg_tools):
    """No host would mean "whatever PGHOST says", maybe a remote server: refused like a remote one."""
    from sqlalchemy.engine import URL

    no_host = URL.create("postgresql+psycopg", username=make_url(ADMIN).username, database="postgres")  # set(host=None) keeps the host
    for admin in (str(no_host), "postgresql+psycopg:///postgres"):
        with pytest.raises(SystemExit, match="this computer only"):
            rehearse_restore.rehearse(SOURCE, admin)


def test_it_refuses_a_database_that_is_not_postgresql(tmp_path):
    with pytest.raises(SystemExit, match="not PostgreSQL"):
        rehearse_restore.rehearse(f"sqlite:///{tmp_path / 'x.db'}", ADMIN)


def test_the_source_is_opened_read_only():
    """The rehearsal's own connection to the source cannot write (the server refuses)."""
    conn = rehearse_restore._read_only(SOURCE)
    try:
        with pytest.raises(Exception, match="read-only"):
            conn.execute("CREATE TABLE rehearsal_must_not_exist (x int)")
    finally:
        conn.close()
