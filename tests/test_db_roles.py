"""Two database logins (app/db_roles.py): the app's own login can only add to the audit trail.

PostgreSQL only, and needs TEST_PG_ADMIN_URL: each test makes a throwaway database with its own owner
and app logins, and drops them afterwards.
"""
import os
import secrets

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app import database, db_roles, migrate
from app.config import settings

from conftest import HEADERS, PASSWORD, add_user

ADMIN_URL = os.getenv("TEST_PG_ADMIN_URL", "")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="needs TEST_PG_ADMIN_URL (PostgreSQL administrator)")


def _url(user, dbname):
    admin = make_url(ADMIN_URL)
    return admin.set(username=user, password=None, database=dbname).render_as_string(hide_password=False)


def _admin():
    a = make_url(ADMIN_URL)
    return psycopg.connect(host=a.host, port=a.port, user=a.username, password=a.password, dbname=a.database,
                           autocommit=True)


@pytest.fixture
def two_logins(monkeypatch):
    """A fresh database owned by an owner login, plus a separate app login. Upgraded and prepared."""
    tag = secrets.token_hex(4)
    db, owner, app_user = f"aadhya_t_roles_{tag}", f"aadhya_t_own_{tag}", f"aadhya_t_app_{tag}"
    with _admin() as conn:
        conn.execute(psycopg.sql.SQL("CREATE ROLE {} LOGIN").format(psycopg.sql.Identifier(owner)))
        conn.execute(psycopg.sql.SQL("CREATE ROLE {} LOGIN").format(psycopg.sql.Identifier(app_user)))
        conn.execute(psycopg.sql.SQL("CREATE DATABASE {} OWNER {}").format(psycopg.sql.Identifier(db), psycopg.sql.Identifier(owner)))
    owner_url, app_url = _url(owner, db), _url(app_user, db)
    db_roles.prepare(owner_url, app_url)
    monkeypatch.setattr(settings, "database_url", app_url)
    monkeypatch.setattr(settings, "migration_database_url", "")
    try:
        yield owner_url, app_url
    finally:
        if database.state.engine is not None:
            database.state.engine.dispose()
        with _admin() as conn:
            conn.execute(psycopg.sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(psycopg.sql.Identifier(db)))
            for role in (owner, app_user):
                conn.execute(psycopg.sql.SQL("DROP ROLE IF EXISTS {}").format(psycopg.sql.Identifier(role)))


def _as(url):
    return psycopg.connect(db_roles._libpq(url), autocommit=True)


REFUSED = (psycopg.errors.InsufficientPrivilege,)


def test_the_app_login_changes_data_but_only_adds_to_the_audit_trail(two_logins):
    _owner_url, app_url = two_logins
    with _as(app_url) as c:
        c.execute("INSERT INTO parts (part_no, part_no_key, part_name, description, category, unit, status, extra, created_at, updated_at) "
                  "VALUES ('RL-1', 'RL-1', 'Role test', '', 'Hardware', 'Nos', 'Active', '{}', now(), now())")
        c.execute("UPDATE parts SET part_name = 'Role test 2' WHERE part_no = 'RL-1'")
        c.execute("DELETE FROM parts WHERE part_no = 'RL-1'")
        c.execute("INSERT INTO audit_log (at, username, role, area, action, summary, details, ip) "
                  "VALUES (now(), 'x', '', 'system', 'system.test', 'a row', '{}', '')")
        assert c.execute("SELECT count(*) FROM audit_log").fetchone()[0] == 1
        for statement in (
            "UPDATE audit_log SET summary = 'nothing happened'",
            "DELETE FROM audit_log",
            "TRUNCATE audit_log",
            "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change",  # the guard can't be switched off
            "DROP TRIGGER audit_log_no_change ON audit_log",
            "CREATE OR REPLACE FUNCTION audit_log_read_only() RETURNS trigger AS $$ BEGIN RETURN NEW; END $$ LANGUAGE plpgsql",
            "DROP TABLE audit_log",
            "CREATE TABLE sneaky (id int)",
            "UPDATE alembic_version SET version_num = '0001'",
        ):
            with pytest.raises(REFUSED):
                c.execute(statement)
        assert c.execute("SELECT summary FROM audit_log").fetchone()[0] == "a row"


def test_the_whole_app_runs_on_the_app_login(two_logins, monkeypatch):
    _owner_url, app_url = two_logins
    monkeypatch.setattr(settings, "auto_seed", True)
    monkeypatch.setattr(settings, "cookie_secure", False)
    database.configure(app_url)
    from app.main import app

    with TestClient(app, headers=HEADERS) as c:  # start-up: already upgraded, so nothing to do as the app login
        add_user("owner", "owner")
        assert c.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
        item = c.get("/api/items").json()[0]
        for line in c.get(f"/api/items/{item['id']}").json()["lines"]:
            assert c.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"]}).status_code == 201
        order = c.post("/api/production", json={"item_id": item["id"], "qty": 1})
        assert order.status_code == 201 and order.json()["number"] == "PRD-000001"
        trail = c.get("/api/audit").json()["entries"]
        assert {"production.item", "stock.in", "login.in", "system.seed"} <= {e["action"] for e in trail}


def test_an_app_login_on_an_old_database_gets_a_plain_message(two_logins, monkeypatch):
    from alembic import command

    owner_url, app_url = two_logins
    command.downgrade(migrate.alembic_config(owner_url), "0005")
    database.configure(app_url)
    from app.main import app

    with pytest.raises(database.DatabaseUnavailable, match="python -m app.prepare_db"):
        with TestClient(app, headers=HEADERS):
            pass


def test_with_the_owner_login_set_the_app_upgrades_and_sets_the_rights_itself(two_logins, monkeypatch):
    from alembic import command

    owner_url, app_url = two_logins
    command.downgrade(migrate.alembic_config(owner_url), "0004")  # before the audit trail existed
    monkeypatch.setattr(settings, "migration_database_url", owner_url)
    database.configure(app_url)
    from app.main import app

    with TestClient(app, headers=HEADERS):
        pass
    with _as(app_url) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone()[0] == migrate_head()
        with pytest.raises(REFUSED):
            c.execute("DELETE FROM audit_log")


def migrate_head():
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(migrate.alembic_config("sqlite://")).get_current_head()


def test_prepare_refuses_an_app_login_that_owns_tables(two_logins):
    owner_url, app_url = two_logins
    with psycopg.connect(db_roles._libpq(owner_url), autocommit=True) as c:
        c.execute(psycopg.sql.SQL("GRANT CREATE ON SCHEMA public TO {}").format(psycopg.sql.Identifier(db_roles.username(app_url))))
    with _as(app_url) as c:
        c.execute("CREATE TABLE mine (id int)")
    with pytest.raises(db_roles.RoleProblem, match="owns 1 tables"):
        db_roles.prepare(owner_url, app_url)


def test_a_restore_puts_the_rights_back(two_logins, tmp_path):
    from app import backup

    try:
        backup._pg_tool("pg_dump"), backup._pg_tool("pg_restore")
    except SystemExit:
        pytest.skip("pg_dump / pg_restore are not installed")
    owner_url, app_url = two_logins
    saved = backup.backup(tmp_path / "b", keep=0, url=app_url)  # the app login can make backups
    backup.restore(saved, url=owner_url, safety_dir=tmp_path / "s")  # a restore needs the owner
    with _as(app_url) as c:
        c.execute("INSERT INTO login_attempts (username_key, ip, success, at) VALUES ('x', '', false, now())")
        assert c.execute("SELECT count(*) FROM audit_log WHERE action = 'system.restore'").fetchone()[0] == 1
        with pytest.raises(REFUSED):
            c.execute("DELETE FROM audit_log")


def test_separate_logins():
    assert db_roles.separate_logins("postgresql+psycopg://own@h/d", "postgresql+psycopg://app@h/d")
    assert not db_roles.separate_logins("postgresql+psycopg://same@h/d", "postgresql+psycopg://same@h/d")
    assert not db_roles.separate_logins("", "postgresql+psycopg://app@h/d")
    assert not db_roles.separate_logins("sqlite:///x.db", "sqlite:///x.db")
