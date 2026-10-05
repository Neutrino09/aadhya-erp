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


# ---------------------------------------------------------------------------------------------------------
# More cases (tester, after 703e690): layouts, every table and sequence, what the app login can't do,
# the command-line messages, restores, and the start-up refusals.
# ---------------------------------------------------------------------------------------------------------

from contextlib import contextmanager  # noqa: E402
from pathlib import Path  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

I = psycopg.sql.Identifier
SQL = psycopg.sql.SQL


@contextmanager
def _throwaway(layout="owner_owns_db", prepare=True):
    """A throwaway database and logins, always dropped afterwards (by exact name, never by pattern).

    owner_owns_db  the owner login owns the database (the fixture above).
    digitalocean   the administrator owns the database; the owner login only has USAGE and CREATE on schema
                   public (docs/DEPLOY_DIGITALOCEAN.md). Here the administrator is a superuser, unlike doadmin.
    """
    tag = secrets.token_hex(4)
    db, owner, app_user = f"aadhya_t_roles_{tag}", f"aadhya_t_own_{tag}", f"aadhya_t_app_{tag}"
    admin_user = make_url(ADMIN_URL).username
    try:
        with _admin() as conn:
            conn.execute(SQL("CREATE ROLE {} LOGIN").format(I(owner)))
            conn.execute(SQL("CREATE ROLE {} LOGIN").format(I(app_user)))
            if layout == "digitalocean":
                conn.execute(SQL("CREATE DATABASE {} OWNER {}").format(I(db), I(admin_user)))
            else:
                conn.execute(SQL("CREATE DATABASE {} OWNER {}").format(I(db), I(owner)))
        if layout == "digitalocean":
            with psycopg.connect(db_roles._libpq(_url(admin_user, db)), autocommit=True) as c:
                c.execute(SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(I(owner)))
        owner_url, app_url = _url(owner, db), _url(app_user, db)
        if prepare:
            db_roles.prepare(owner_url, app_url)
        yield owner_url, app_url
    finally:
        if database.state.engine is not None:
            database.state.engine.dispose()
        with _admin() as conn:
            conn.execute(SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(I(db)))
            for role in (app_user, owner):
                conn.execute(SQL("DROP ROLE IF EXISTS {}").format(I(role)))


@pytest.fixture(params=["owner_owns_db", "digitalocean"])
def layout(request, monkeypatch):
    with _throwaway(request.param) as urls:
        monkeypatch.setattr(settings, "database_url", urls[1])
        monkeypatch.setattr(settings, "migration_database_url", "")
        yield urls


def _admin_on(url):
    """The administrator, connected to the throwaway database of `url`."""
    return psycopg.connect(db_roles._libpq(_url(make_url(ADMIN_URL).username, make_url(url).database)), autocommit=True)


def _privileges(app_url):
    """{table: set of privileges} and {sequence: set} the app login has in schema public."""
    user = db_roles.username(app_url)
    with _as(app_url) as c:
        tables = [r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
        seqs = [r[0] for r in c.execute("SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'")]
        tp = {t: {p for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
                  if c.execute("SELECT has_table_privilege(%s, %s, %s)", (user, f"public.{t}", p)).fetchone()[0]}
              for t in tables}
        sp = {s: {p for p in ("USAGE", "SELECT", "UPDATE")
                  if c.execute("SELECT has_sequence_privilege(%s, %s, %s)", (user, f"public.{s}", p)).fetchone()[0]}
              for s in seqs}
    return tp, sp


DATA = {"SELECT", "INSERT", "UPDATE", "DELETE"}


def _assert_expected_rights(app_url):
    tables, seqs = _privileges(app_url)
    assert "audit_log" in tables and "alembic_version" in tables and len(tables) > 5
    for t, have in tables.items():
        if t == "audit_log":
            assert have == {"SELECT", "INSERT"}, have
        elif t == "alembic_version":
            assert have == {"SELECT"}, have
        else:
            assert have == DATA, (t, have)
    assert seqs, "no sequences found"
    for s, have in seqs.items():
        assert {"USAGE", "SELECT"} <= have, (s, have)


def test_every_table_and_sequence_has_exactly_the_expected_rights(layout):
    _owner_url, app_url = layout
    _assert_expected_rights(app_url)
    with _as(app_url) as c:  # every sequence can really be used by the app login
        for (s,) in c.execute("SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'").fetchall():
            c.execute(SQL("SELECT nextval({})").format(psycopg.sql.Literal(f"public.{s}")))


def test_running_prepare_twice_is_harmless(layout):
    owner_url, app_url = layout
    before = _privileges(app_url)
    db_roles.prepare(owner_url, app_url)
    db_roles.prepare(owner_url, app_url)
    assert _privileges(app_url) == before


def test_a_table_a_future_migration_adds_gets_the_normal_rights(layout):
    owner_url, app_url = layout
    with _as(owner_url) as c:  # as a migration would: the owner creates it
        c.execute("CREATE TABLE future_thing (id serial PRIMARY KEY, name text NOT NULL)")
    with _as(app_url) as c:
        c.execute("INSERT INTO future_thing (name) VALUES ('a')")
        c.execute("UPDATE future_thing SET name = 'b'")
        assert c.execute("SELECT name FROM future_thing").fetchone()[0] == "b"
        c.execute("DELETE FROM future_thing")
        with pytest.raises(REFUSED):
            c.execute("TRUNCATE future_thing")
        with pytest.raises(REFUSED):
            c.execute("DROP TABLE future_thing")


def test_the_app_login_cannot_get_its_rights_back_or_become_the_owner(layout):
    owner_url, app_url = layout
    owner, me = db_roles.username(owner_url), db_roles.username(app_url)
    with _as(app_url) as c:
        # A GRANT of rights it doesn't hold is only a warning in PostgreSQL ("no privileges were granted"):
        # check that nothing changed.
        for statement in (
            SQL("GRANT UPDATE, DELETE, TRUNCATE ON audit_log TO {}").format(I(me)),
            SQL("GRANT ALL ON alembic_version TO {}").format(I(me)),
            SQL("GRANT CREATE ON SCHEMA public TO {}").format(I(me)),
        ):
            c.execute(statement)
    _assert_expected_rights(app_url)
    with _as(app_url) as c:
        assert not c.execute("SELECT has_schema_privilege('public', 'CREATE')").fetchone()[0]
        for statement in (
            SQL("SET ROLE {}").format(I(owner)),
            SQL("SET SESSION AUTHORIZATION {}").format(I(owner)),
            SQL("GRANT {} TO {}").format(I(owner), I(me)),
            SQL("ALTER ROLE {} CREATEROLE").format(I(me)),
            SQL("ALTER FUNCTION audit_log_read_only() OWNER TO {}").format(I(me)),
            SQL("ALTER FUNCTION audit_log_read_only() RENAME TO gone"),
            SQL("DROP FUNCTION audit_log_read_only() CASCADE"),
            SQL("ALTER TABLE audit_log OWNER TO {}").format(I(me)),
            SQL("ALTER TABLE audit_log ENABLE REPLICA TRIGGER audit_log_no_change"),
            SQL("CREATE SCHEMA sneaky"),
            SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} GRANT ALL ON TABLES TO {}").format(I(owner), I(me)),
        ):
            with pytest.raises(REFUSED + (psycopg.errors.UndefinedFunction,)):
                c.execute(statement)
        # session_replication_role would switch every trigger off: superuser only
        with pytest.raises(REFUSED):
            c.execute("SET session_replication_role = replica")
        c.execute("INSERT INTO audit_log (at, username, role, area, action, summary, details, ip) "
                  "VALUES (now(), 'x', '', 'system', 'system.test', 'kept', '{}', '')")
        with pytest.raises(REFUSED):
            c.execute("UPDATE audit_log SET summary = 'changed'")
    with _as(owner_url) as c:  # and the guard is still there
        assert c.execute("SELECT count(*) FROM pg_trigger WHERE tgname = 'audit_log_no_change' AND tgenabled = 'O'").fetchone()[0] == 1


def test_a_missing_app_login_gets_the_plain_message(layout):
    owner_url, app_url = layout
    missing = _url("aadhya_t_nobody_" + secrets.token_hex(4), make_url(app_url).database)
    with pytest.raises(db_roles.RoleProblem, match="doesn't exist in PostgreSQL"):
        db_roles.prepare(owner_url, missing)


def test_prepare_refuses_urls_for_different_databases(two_logins):
    owner_url, app_url = two_logins
    other = make_url(app_url).set(database="aadhya_t_elsewhere").render_as_string(hide_password=False)
    with pytest.raises(db_roles.RoleProblem, match="different databases"):
        db_roles.prepare(owner_url, other)
    other_host = make_url(app_url).set(host="10.0.0.1").render_as_string(hide_password=False)
    with pytest.raises(db_roles.RoleProblem, match="different databases"):
        db_roles.prepare(owner_url, other_host)


def test_prepare_takes_create_away_from_public(layout):
    owner_url, app_url = layout
    with _admin_on(app_url) as c:
        c.execute("GRANT CREATE ON SCHEMA public TO PUBLIC")
    try:
        db_roles.prepare(owner_url, app_url)
    except db_roles.RoleProblem as problem:
        # In the DigitalOcean layout the owner login doesn't own schema public, so it can't take CREATE from
        # PUBLIC: prepare must then refuse, never carry on with an app login that can create objects.
        assert "may create objects in schema public" in str(problem)
        with _admin_on(app_url) as c:
            assert c.execute("SELECT nspowner::regrole::text FROM pg_namespace WHERE nspname = 'public'").fetchone()[0] \
                != db_roles.username(owner_url)
        return
    with _as(app_url) as c:
        assert not c.execute("SELECT has_schema_privilege('public', 'CREATE')").fetchone()[0]
        with pytest.raises(REFUSED):
            c.execute("CREATE TABLE sneaky (id int)")


def test_prepare_refuses_create_on_the_database(layout):
    owner_url, app_url = layout
    with _admin_on(app_url) as c:
        c.execute(SQL("GRANT CREATE ON DATABASE {} TO {}").format(I(make_url(app_url).database), I(db_roles.username(app_url))))
    with pytest.raises(db_roles.RoleProblem, match="may create schemas in the database"):
        db_roles.prepare(owner_url, app_url)


@pytest.mark.parametrize("change, words", [
    ("GRANT {owner} TO {app}", "member of the owner login"),
    ("ALTER ROLE {app} CREATEROLE", "may create logins"),
    ("ALTER ROLE {app} BYPASSRLS", "bypasses row security"),
    ("ALTER ROLE {app} SUPERUSER", "superuser"),
])
def test_prepare_refuses_a_dangerous_app_login(two_logins, change, words):
    owner_url, app_url = two_logins
    with _admin() as c:
        c.execute(SQL(change).format(owner=I(db_roles.username(owner_url)), app=I(db_roles.username(app_url))))
    with pytest.raises(db_roles.RoleProblem, match=words):
        db_roles.prepare(owner_url, app_url)


def test_a_refused_prepare_leaves_the_rights_as_they_were(two_logins):
    """grant_app_login checks after granting, in one transaction: a refusal must roll the grants back."""
    owner_url, app_url = two_logins
    with _as(owner_url) as c:
        c.execute("CREATE TABLE later_table (id int)")  # no default privileges yet? (they exist: prepare ran)
        c.execute(SQL("REVOKE ALL ON later_table FROM {}").format(I(db_roles.username(app_url))))
    with _admin() as c:
        c.execute(SQL("ALTER ROLE {} CREATEROLE").format(I(db_roles.username(app_url))))
    with pytest.raises(db_roles.RoleProblem):
        db_roles.prepare(owner_url, app_url)
    with _as(app_url) as c:
        with pytest.raises(REFUSED):
            c.execute("SELECT * FROM later_table")


def _run_module(module, env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "MIGRATION_DATABASE_URL")}
    env.update(env_extra)
    return subprocess.run([sys.executable, "-m", module], cwd=Path(__file__).resolve().parent.parent, env=env,
                          capture_output=True, text=True, timeout=300)


def test_prepare_db_command_line(two_logins):
    owner_url, app_url = two_logins
    r = _run_module("app.prepare_db", {"DATABASE_URL": app_url, "MIGRATION_DATABASE_URL": ""})
    assert r.returncode == 1 and "MIGRATION_DATABASE_URL is empty" in r.stderr and "Traceback" not in r.stderr
    r = _run_module("app.prepare_db", {"DATABASE_URL": owner_url, "MIGRATION_DATABASE_URL": owner_url})
    assert r.returncode == 1 and "uses the same login" in r.stderr and "Traceback" not in r.stderr
    missing = _url("aadhya_t_nobody_" + secrets.token_hex(4), make_url(app_url).database)
    r = _run_module("app.prepare_db", {"DATABASE_URL": missing, "MIGRATION_DATABASE_URL": owner_url})
    assert r.returncode == 1 and "doesn't exist in PostgreSQL" in r.stderr and "Traceback" not in r.stderr
    r = _run_module("app.prepare_db", {"DATABASE_URL": app_url, "MIGRATION_DATABASE_URL": owner_url})
    assert r.returncode == 0, r.stderr
    assert f"The app login '{db_roles.username(app_url)}' can change data" in r.stdout


def test_prepare_db_command_line_with_no_database_url_at_all():
    r = _run_module("app.prepare_db", {"DATABASE_URL": "", "MIGRATION_DATABASE_URL": ""})
    assert r.returncode == 1 and "Traceback" not in r.stderr, r.stderr


def _restore_tools():
    from app import backup

    try:
        backup._pg_tool("pg_dump"), backup._pg_tool("pg_restore")
    except SystemExit:
        pytest.skip("pg_dump / pg_restore are not installed")
    return backup


def test_a_restore_with_the_app_login_is_refused_in_plain_words(two_logins, tmp_path):
    backup = _restore_tools()
    owner_url, app_url = two_logins
    with _as(app_url) as c:
        c.execute("INSERT INTO login_attempts (username_key, ip, success, at) VALUES ('before', '', false, now())")
    saved = backup.backup(tmp_path / "b", keep=0, url=app_url)
    with _as(app_url) as c:
        c.execute("INSERT INTO login_attempts (username_key, ip, success, at) VALUES ('after', '', false, now())")
    with pytest.raises(SystemExit, match="A restore needs the database's owner login"):
        backup.restore(saved, url=app_url, safety_dir=tmp_path / "s")
    with _as(app_url) as c:  # nothing was changed
        keys = {r[0] for r in c.execute("SELECT username_key FROM login_attempts")}
        assert keys == {"before", "after"}
    _assert_expected_rights(app_url)


def test_a_restore_without_a_url_and_only_the_app_login_set_is_refused(two_logins, tmp_path, monkeypatch):
    backup = _restore_tools()
    _owner_url, app_url = two_logins
    saved = backup.backup(tmp_path / "b", keep=0, url=app_url)
    monkeypatch.setattr(settings, "database_url", app_url)
    monkeypatch.setattr(settings, "migration_database_url", "")
    with pytest.raises(SystemExit, match="A restore needs the database's owner login"):
        backup.restore(saved, safety_dir=tmp_path / "s")


def test_a_restore_without_a_url_uses_the_owner_login_and_keeps_the_rights(layout, tmp_path, monkeypatch):
    backup = _restore_tools()
    owner_url, app_url = layout
    saved = backup.backup(tmp_path / "b", keep=0, url=app_url)
    monkeypatch.setattr(settings, "database_url", app_url)
    monkeypatch.setattr(settings, "migration_database_url", owner_url)
    backup.restore(saved, safety_dir=tmp_path / "s")
    _assert_expected_rights(app_url)
    with _as(app_url) as c:
        assert c.execute("SELECT count(*) FROM audit_log WHERE action = 'system.restore'").fetchone()[0] == 1


def test_a_restore_refuses_two_urls_for_different_databases(two_logins, tmp_path, monkeypatch):
    backup = _restore_tools()
    owner_url, app_url = two_logins
    saved = backup.backup(tmp_path / "b", keep=0, url=app_url)
    elsewhere = make_url(owner_url).set(database="aadhya_t_elsewhere").render_as_string(hide_password=False)
    monkeypatch.setattr(settings, "database_url", app_url)
    monkeypatch.setattr(settings, "migration_database_url", elsewhere)
    with pytest.raises(SystemExit, match="different databases.*nothing was changed"):
        backup.restore(saved, safety_dir=tmp_path / "s")


def test_the_restore_prompt_names_the_database(two_logins, tmp_path, monkeypatch, capsys):
    from app import backup

    owner_url, app_url = two_logins
    monkeypatch.setattr(settings, "database_url", app_url)
    monkeypatch.setattr(settings, "migration_database_url", owner_url)
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or "no")
    (tmp_path / "x.dump").write_bytes(b"")
    backup.main(["--restore", str(tmp_path / "x.dump"), "--dir", str(tmp_path)])
    assert f"database '{make_url(owner_url).database}' on 127.0.0.1" in asked[0]
    assert "Nothing changed." in capsys.readouterr().out


def _start(app_url, monkeypatch, owner_url="", cookie_secure=False):
    monkeypatch.setattr(settings, "migration_database_url", owner_url)
    monkeypatch.setattr(settings, "cookie_secure", cookie_secure)
    database.configure(app_url)
    from app.main import app

    return TestClient(app, headers=HEADERS)


def test_online_the_app_refuses_to_start_with_the_owner_login(two_logins, monkeypatch):
    owner_url, app_url = two_logins
    with pytest.raises(database.DatabaseUnavailable, match="pre-deploy"):
        with _start(app_url, monkeypatch, owner_url=owner_url, cookie_secure=True):
            pass


def test_online_with_only_the_app_login_the_app_starts(two_logins, monkeypatch):
    _owner_url, app_url = two_logins
    with _start(app_url, monkeypatch, cookie_secure=True) as c:
        assert c.get("/api/health").status_code == 200


def test_a_role_problem_at_start_up_is_a_plain_message(two_logins, monkeypatch):
    owner_url, app_url = two_logins
    with _admin() as c:
        c.execute(SQL("ALTER ROLE {} CREATEROLE").format(I(db_roles.username(app_url))))
    with pytest.raises(database.DatabaseUnavailable, match="may create logins"):
        with _start(app_url, monkeypatch, owner_url=owner_url):
            pass


def test_an_owner_login_that_cannot_create_tables_gets_a_plain_message(monkeypatch):
    with _throwaway("digitalocean", prepare=False) as (owner_url, app_url):
        with _admin_on(app_url) as c:
            c.execute(SQL("REVOKE CREATE ON SCHEMA public FROM {}").format(I(db_roles.username(owner_url))))
        monkeypatch.setattr(settings, "database_url", app_url)
        with pytest.raises(database.DatabaseUnavailable, match="GRANT USAGE, CREATE ON SCHEMA public"):
            with _start(app_url, monkeypatch, owner_url=owner_url):
                pass


def test_the_digitalocean_layout_upgrades_from_empty_at_start_up(monkeypatch):
    """The pre-deploy step on a brand-new DigitalOcean database, then the web app on the app login."""
    with _throwaway("digitalocean", prepare=False) as (owner_url, app_url):
        db_roles.prepare(owner_url, app_url)
        _assert_expected_rights(app_url)
        monkeypatch.setattr(settings, "database_url", app_url)
        monkeypatch.setattr(settings, "auto_seed", True)
        with _start(app_url, monkeypatch, cookie_secure=False) as c:
            add_user("owner", "owner")
            assert c.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200


ROLES = ("owner", "accounts", "floor", "viewer")


def test_every_role_uses_the_app_on_the_app_login(layout, monkeypatch):
    """A day's work for every role on the app login, in both layouts. Any refused database right shows as a 500."""
    import io

    from openpyxl import Workbook

    def xlsx(rows):
        wb = Workbook()
        for row in rows:
            wb.active.append(row)
        out = io.BytesIO()
        wb.save(out)
        return {"file": ("f.xlsx", out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}

    _owner_url, app_url = layout
    monkeypatch.setattr(settings, "auto_seed", True)
    with _start(app_url, monkeypatch) as owner:
        add_user("owner", "owner")
        assert owner.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
        ok = lambda r, code=200: r.status_code == code or pytest.fail(f"{r.request.method} {r.request.url}: {r.status_code} {r.text}")  # noqa: E731

        # owner: users, settings, masters, imports
        ok(owner.post("/api/users", json={"username": "ravi", "full_name": "Ravi", "role": "floor", "password": PASSWORD}), 201)
        uid = next(u["id"] for u in owner.get("/api/users").json() if u["username"] == "ravi")
        ok(owner.put(f"/api/users/{uid}", json={"full_name": "Ravi Kumar", "role": "floor", "is_active": True}))
        ok(owner.post(f"/api/users/{uid}/password", json={"password": "another-pass-12"}))
        for role in ("accounts", "floor", "viewer"):
            add_user(role, role)
        ok(owner.post("/api/fields", json={"entity": "part", "label": "Drawing No.", "type": "text"}), 201)
        part = owner.post("/api/parts", json={"part_no": "RL-1", "part_name": "Role part", "unit": "Nos", "category": "Hardware"})
        ok(part, 201)
        ok(owner.put(f"/api/parts/{part.json()['id']}", json={"part_no": "RL-1", "part_name": "Role part 2", "unit": "Nos", "category": "Hardware"}))
        ok(owner.post("/api/parts/import", files=xlsx([["Part No.", "Part Name", "Category", "Unit"], ["RL-2", "Imported", "Hardware", "Nos"]]),
                      params={"dry_run": False}))
        ok(owner.delete(f"/api/parts/{part.json()['id']}"), 204)
        ok(owner.put(f"/api/inventory/{owner.get('/api/parts').json()[0]['id']}/settings", json={"min_level": 5}))

        accounts, floor, viewer = (TestClient(owner.app, headers=HEADERS) for _ in range(3))
        ok(accounts.post("/api/auth/login", json={"username": "accounts", "password": PASSWORD}))
        ok(floor.post("/api/auth/login", json={"username": "floor", "password": PASSWORD}))
        ok(viewer.post("/api/auth/login", json={"username": "viewer", "password": PASSWORD}))

        # accounts: parties, items, sets, sales
        party = accounts.post("/api/parties", json={"party_code": "FML", "party_name": "Force Motors", "party_type": "Customer"})
        ok(party, 201)
        ok(accounts.post("/api/parties/import", files={"file": ("p.csv", b"Party Code,Party Name,Party Type\nACE,Ace,Supplier\n", "text/csv")},
                         params={"dry_run": False}))
        items = accounts.get("/api/items").json()
        item = accounts.get(f"/api/items/{items[0]['id']}").json()
        ok(accounts.get(f"/api/items/{item['id']}/export"))
        new_set = accounts.post("/api/sets", json={"code": "RL-SET", "name": "Role set", "lines": [{"item_id": items[0]["id"], "qty": 1}]})
        ok(new_set, 201)
        ok(accounts.delete(f"/api/sets/{new_set.json()['id']}"), 204)

        # floor: stock in, count, production, a set
        for line in item["lines"]:
            ok(floor.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"] * 3}), 201)
        ok(floor.post("/api/inventory/adjust", json={"part_id": item["lines"][0]["part_id"], "counted_qty": item["lines"][0]["qty"] * 3,
                                                     "reason": "count"}))
        ok(floor.post("/api/production/check", json={"item_id": item["id"], "qty": 1}))
        order = floor.post("/api/production", json={"item_id": item["id"], "qty": 1})
        ok(order, 201)

        # accounts sells what was made
        sale = accounts.post("/api/sales", json={"party_id": party.json()["id"], "part_id": item["part_id"], "qty": 1, "rate": 25382})
        ok(sale, 201)
        assert sale.json()["number"] == "SAL-000001"

        # everyone reads
        for c, paths in ((owner, ["/api/dashboard", "/api/audit", "/api/inventory/transactions", "/api/production", "/api/sales"]),
                         (accounts, ["/api/dashboard", "/api/sales", "/api/parties/export"]),
                         (floor, ["/api/dashboard", "/api/inventory", "/api/sets"]),
                         (viewer, ["/api/dashboard", "/api/inventory", "/api/inventory/export"])):
            for p in paths:
                ok(c.get(p))
        actions = {e["action"] for e in owner.get("/api/audit").json()["entries"]}
        assert {"user.create", "user.update", "user.reset", "part.create", "part.update", "part.import", "part.delete",
                "party.create", "party.import", "set.create", "set.delete", "stock.in", "stock.count", "stock.settings",
                "production.item", "sale.create", "login.in"} <= actions, actions
        ok(floor.post("/api/auth/logout"))


def test_the_login_advisory_lock_works_on_the_app_login(two_logins, monkeypatch):
    """Login takes pg_advisory_xact_lock: the app login may use it, and wrong passwords are counted."""
    _owner_url, app_url = two_logins
    with _start(app_url, monkeypatch) as c:
        add_user("owner", "owner")
        assert c.post("/api/auth/login", json={"username": "owner", "password": "wrong-password-1"}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
    with _as(app_url) as c:
        assert c.execute("SELECT count(*) FROM login_attempts WHERE success = false").fetchone()[0] == 1


# Tests elsewhere that need the owner login on purpose (they downgrade migrations, restore backups, make tables,
# or expect the trigger's message where the app login is now stopped earlier by "permission denied").
NEEDS_OWNER = [
    "tests/test_sets.py::test_upgrade_adds_the_t2_set_to_an_existing_database",
    "tests/test_numbering.py::test_an_upgraded_database_keeps_its_numbers_and_carries_on",
    "tests/test_numbering.py::test_restoring_a_backup_puts_the_counters_back_in_step",
    "tests/test_numbering.py::test_restoring_a_backup_from_before_0006_numbers_on_from_the_restored_documents",
    "tests/test_numbering.py::test_migration_0006_down_and_up_on_an_empty_database",
    "tests/test_audit.py::test_the_database_refuses_to_change_or_delete_audit_rows",
    "tests/test_audit.py::test_truncate_is_refused_too",
    "tests/test_audit.py::test_restoring_a_backup_from_before_the_audit_trail_works_and_is_recorded",
    "tests/test_audit.py::test_same_version_backup_and_restore_keeps_the_trail_and_its_guard",
    "tests/test_backup.py::test_postgres_backup_and_restore",
    "tests/test_backup.py::test_postgres_restore_removes_tables_the_backup_does_not_have",
    "tests/test_backup.py::test_postgres_failed_restore_puts_the_previous_data_back",
]


@pytest.mark.skipif(not os.getenv("TEST_APP_LOGIN_SUITE"), reason="slow (about 4 minutes): set TEST_APP_LOGIN_SUITE=1")
def test_the_whole_suite_on_the_app_login():
    """Every other test module, run with the app on its own login (tests/conftest.py TEST_APP_DATABASE_URL)."""
    with _throwaway(prepare=False) as (owner_url, app_url):
        env = {**os.environ, "TEST_DATABASE_URL": owner_url, "TEST_APP_DATABASE_URL": app_url}
        env.pop("TEST_APP_LOGIN_SUITE")
        env.pop("TEST_PG_ADMIN_URL", None)
        root = Path(__file__).resolve().parent.parent
        modules = ["tests/test_roles.py", "tests/test_stock_flow.py", "tests/test_masters.py", "tests/test_sets.py",
                   "tests/test_import_export.py", "tests/test_numbering.py", "tests/test_auth.py", "tests/test_audit.py",
                   "tests/test_backup.py"]
        deselect = [a for t in NEEDS_OWNER for a in ("--deselect", t)]
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *modules, *deselect],
                           cwd=root, env=env, capture_output=True, text=True, timeout=1200)
        assert r.returncode == 0, r.stdout[-4000:]
