"""Database set-up and start-up checks (app/setup_db.py, app/config.py, app/database.py).

The tests that need a PostgreSQL server run when TEST_DATABASE_URL is set; the ones that create a
database and user also need TEST_PG_ADMIN_URL (the administrator, e.g.
postgresql+psycopg://postgres:secret@127.0.0.1:5432/postgres).
"""
import os
import secrets

import psycopg
import pytest
from sqlalchemy.engine import make_url

from app import config, database, setup_db

TEST_URL = os.getenv("TEST_DATABASE_URL", "")
ADMIN_URL = os.getenv("TEST_PG_ADMIN_URL", "")
needs_postgres = pytest.mark.skipif(not TEST_URL, reason="needs TEST_DATABASE_URL (PostgreSQL)")
needs_admin = pytest.mark.skipif(not ADMIN_URL, reason="needs TEST_PG_ADMIN_URL (PostgreSQL administrator)")


def _server_checks_passwords(url: str, user: str | None = None, dbname: str | None = None) -> bool:
    """False when the server lets this user in without a password ("trust" in pg_hba.conf,
    the Postgres.app default on a Mac); then a wrong password can't be refused.

    Asks psycopg directly, not the code under test. Set REQUIRE_PASSWORD_AUTH=1 on a server that
    must check passwords (cloud, CI) so these tests can never be skipped there."""
    if os.getenv("REQUIRE_PASSWORD_AUTH"):
        return True
    u = make_url(url)
    try:
        psycopg.connect(
            host=u.host, port=u.port, user=user or u.username, password="never-set-password",
            dbname=dbname or u.database, connect_timeout=5,
        ).close()
    except psycopg.OperationalError:
        return True
    return False


# ---------- settings ----------

@pytest.mark.parametrize(
    "given, expected",
    [
        ("postgresql://u:p@h:5432/db", "postgresql+psycopg://u:p@h:5432/db"),
        ("postgres://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("POSTGRESQL://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("sqlite:///x.db", "sqlite:///x.db"),
        ("  ", ""),
    ],
)
def test_database_url_forms_are_normalised(given, expected):
    assert config.normalise_database_url(given) == expected


def test_app_refuses_to_guess_a_database(monkeypatch):
    monkeypatch.setattr(config.settings, "database_url", "")
    with pytest.raises(SystemExit) as stop:
        config.settings.require_database_url()
    assert "start.bat" in str(stop.value)


# ---------- .env and URLs ----------

def test_build_url_escapes_special_characters():
    url = setup_db.build_url("127.0.0.1", 5432, "aadhya", "p@ss:w/rd#1 %", "aadhya")
    parsed = make_url(url)
    assert parsed.password == "p@ss:w/rd#1 %" and parsed.host == "127.0.0.1" and parsed.database == "aadhya"
    assert parsed.drivername == "postgresql+psycopg"


def test_write_env_starts_from_the_template_and_keeps_other_settings(tmp_path):
    template = tmp_path / ".env.example"
    template.write_text("# comment\nCOMPANY_NAME=Aadhya\nDATABASE_URL=\nAUTO_SEED=true\n", encoding="utf-8")
    env = tmp_path / ".env"
    setup_db.write_env("postgresql+psycopg://a:b@h:5432/d", env, template)
    assert env.read_text(encoding="utf-8").splitlines() == [
        "# comment", "COMPANY_NAME=Aadhya", "DATABASE_URL=postgresql+psycopg://a:b@h:5432/d", "AUTO_SEED=true",
    ]


def test_write_env_replaces_the_old_line_and_leaves_the_rest(tmp_path):
    env = tmp_path / ".env"
    env.write_text("COMPANY_NAME=My Co\n  DATABASE_URL = old\nDATABASE_URL=again\nAPP_USERNAME=raj\n", encoding="utf-8")
    setup_db.write_env("postgresql+psycopg://new", env, tmp_path / "missing")
    assert env.read_text(encoding="utf-8").splitlines() == [
        "COMPANY_NAME=My Co", "DATABASE_URL=postgresql+psycopg://new", "APP_USERNAME=raj",
    ]
    setup_db.write_env("postgresql+psycopg://third", env, tmp_path / "missing")
    assert env.read_text(encoding="utf-8").count("DATABASE_URL=") == 1


def test_write_env_adds_the_line_when_there_is_none(tmp_path):
    env = tmp_path / ".env"
    env.write_text("COMPANY_NAME=X\n", encoding="utf-8")
    setup_db.write_env("postgresql+psycopg://x", env, tmp_path / "missing")
    assert env.read_text(encoding="utf-8").splitlines() == ["COMPANY_NAME=X", "DATABASE_URL=postgresql+psycopg://x"]


# ---------- plain-language errors ----------

URL = "postgresql+psycopg://aadhya:secret@127.0.0.1:5432/aadhya"


@pytest.mark.parametrize(
    "detail, expected",
    [
        ('connection failed: connection to server at "127.0.0.1", port 5432 failed: Connection refused', "Can't reach PostgreSQL"),
        ("connection failed: timeout expired", "Can't reach PostgreSQL"),
        ('connection failed: FATAL:  password authentication failed for user "aadhya"', "refused the user name or password"),
        ('connection failed: FATAL:  database "aadhya" does not exist', "database is missing"),
    ],
)
def test_connection_errors_are_explained_in_plain_words(detail, expected):
    message = database.explain(URL, RuntimeError(detail))
    assert expected in message
    assert "secret" not in message  # never print the password
    assert "127.0.0.1:5432" in message


def test_unknown_errors_still_name_the_database():
    message = database.explain(URL, RuntimeError("something odd\nsecond line"))
    assert message.startswith("Can't open the database") and "something odd" in message and "second line" not in message


def test_sqlite_check_reports_the_version(tmp_path):
    assert database.check_connection(f"sqlite:///{tmp_path / 'x.db'}").startswith("SQLite 3.")


# ---------- against a real PostgreSQL server ----------

@needs_postgres
def test_check_connection_reports_the_server_version():
    assert database.check_connection(TEST_URL).startswith("PostgreSQL ")


@needs_postgres
def test_check_connection_explains_a_wrong_password():
    if not _server_checks_passwords(TEST_URL):
        pytest.skip("this PostgreSQL trusts local connections, so it never refuses a password")
    wrong = make_url(TEST_URL).set(password="definitely-wrong").render_as_string(hide_password=False)
    with pytest.raises(database.DatabaseUnavailable) as bad_password:
        database.check_connection(wrong)
    assert "refused the user name or password" in str(bad_password.value)


@needs_postgres
def test_check_connection_explains_a_stopped_server():
    nowhere = make_url(TEST_URL).set(port=1).render_as_string(hide_password=False)
    with pytest.raises(database.DatabaseUnavailable) as stopped:
        database.check_connection(nowhere)
    assert "Can't reach PostgreSQL" in str(stopped.value)


@needs_postgres
def test_app_names_its_connections(empty_client):
    empty_client.get("/api/parts")  # opens a pooled connection
    engine = database.state.engine
    with engine.connect() as conn:
        name = conn.exec_driver_sql("SHOW application_name").scalar()
    assert name == "aadhya-erp"


@needs_admin
def test_provision_creates_the_user_and_database_and_can_run_again(tmp_path):
    admin = make_url(ADMIN_URL)
    suffix = secrets.token_hex(4)
    db_name, db_user = f"aadhya_t_{suffix}", f"aadhya_t_{suffix}"

    def connect(user, password, dbname):
        return psycopg.connect(host=admin.host, port=admin.port, user=user, password=password, dbname=dbname, connect_timeout=5)

    admin_conn = psycopg.connect(
        host=admin.host, port=admin.port, user=admin.username, password=admin.password, dbname="postgres",
        connect_timeout=5, autocommit=True,
    )
    try:
        assert setup_db.provision(admin_conn, db_name, db_user, "first-password") is True
        with connect(db_user, "first-password", db_name) as conn:
            assert conn.execute("SELECT pg_encoding_to_char(encoding) FROM pg_database WHERE datname = current_database()").fetchone()[0] == "UTF8"
        version = setup_db.probe(admin.host, admin.port, db_user, "first-password", db_name)
        assert version[0].isdigit()

        # running it again keeps the database, resets the password (a lost .env can be recreated)
        assert setup_db.provision(admin_conn, db_name, db_user, "second-password") is False
        with connect(db_user, "second-password", db_name) as conn:
            conn.execute("CREATE TABLE keep_me (id integer)")
            conn.commit()
        if _server_checks_passwords(ADMIN_URL, db_user, db_name):  # a "trust" server lets the old password in too
            with pytest.raises(psycopg.OperationalError):
                connect(db_user, "first-password", db_name)
        assert setup_db.provision(admin_conn, db_name, db_user, "third-password") is False
        with connect(db_user, "third-password", db_name) as conn:
            assert conn.execute("SELECT to_regclass('public.keep_me')").fetchone()[0] == "keep_me"  # data kept

        # the whole command: creates .env with a working URL
        env = tmp_path / ".env"
        setup_db.write_env(setup_db.build_url(admin.host, admin.port, db_user, "third-password", db_name), env, tmp_path / "x")
        url = next(line for line in env.read_text().splitlines() if line.startswith("DATABASE_URL=")).split("=", 1)[1]
        assert database.check_connection(url).startswith("PostgreSQL ")
    finally:
        admin_conn.execute(psycopg.sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(psycopg.sql.Identifier(db_name)))
        admin_conn.execute(psycopg.sql.SQL("DROP ROLE IF EXISTS {}").format(psycopg.sql.Identifier(db_user)))
        admin_conn.close()


# ---------- database outage while the app runs ----------

def test_database_outage_gives_a_plain_message_not_a_bare_500(client, monkeypatch):
    from sqlalchemy.exc import OperationalError

    def down():
        raise OperationalError("SELECT 1", {}, Exception("connection failed: Connection refused"))

    monkeypatch.setattr(database.state, "read_session", down)
    r = client.get("/api/parts")
    assert r.status_code == 503
    assert "database is not available" in r.json()["detail"]
    assert client.get("/api/health").status_code == 200  # the app itself is still up


# ---------- which administrator: 'postgres' (Windows, Linux) or the login name (Mac) ----------

class _FakeServer:
    """Stands in for psycopg.connect: knows some users, some of them with a password."""

    def __init__(self, users):
        self.users = users  # name -> password (None = no password needed, like Postgres.app)
        self.calls = []

    def connect(self, *, user, password, **_):
        self.calls.append((user, password))
        if user not in self.users:
            raise psycopg.OperationalError(
                f'connection failed: connection to server at "127.0.0.1", port 5432 failed: FATAL:  role "{user}" does not exist')
        wanted = self.users[user]
        if wanted is None:
            return f"connected as {user}"
        if not password:
            raise psycopg.OperationalError("connection failed: fe_sendauth: no password supplied")
        if password != wanted:
            raise psycopg.OperationalError(f'connection failed: FATAL:  password authentication failed for user "{user}"')
        return f"connected as {user}"


def _args(**kw):
    import argparse
    base = dict(host="127.0.0.1", port=5432, admin_user="", admin_password="", db_name="aadhya", db_user="aadhya", check=False)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture
def fake(monkeypatch):
    def _make(users, *, interactive=False, login="amitjain", typed=()):
        server = _FakeServer(users)
        monkeypatch.setattr(setup_db.psycopg, "connect", server.connect)
        monkeypatch.setattr(setup_db, "_login_name", lambda: login)
        monkeypatch.setattr(setup_db.sys.stdin, "isatty", lambda: interactive, raising=False)
        answers = iter(typed)
        server.prompts = []

        def ask(prompt):
            server.prompts.append(prompt)
            return next(answers)

        monkeypatch.setattr(setup_db.getpass, "getpass", ask)
        return server
    return _make


def test_mac_postgres_app_needs_no_password_and_no_flags(fake):
    server = fake({"amitjain": None})  # Postgres.app: login name, no password, no 'postgres' user
    args = _args()
    assert setup_db._admin_connection(args) == "connected as amitjain"
    assert server.prompts == [] and args.admin_user == "amitjain"
    assert [u for u, _ in server.calls] == ["postgres", "amitjain"]


def test_windows_asks_for_the_postgres_password(fake):
    server = fake({"postgres": "secret"}, interactive=True, typed=["wrong", "secret"])
    assert setup_db._admin_connection(_args()) == "connected as postgres"
    assert len(server.prompts) == 2 and "'postgres'" in server.prompts[0]


def test_three_wrong_passwords_stop(fake):
    fake({"postgres": "secret"}, interactive=True, typed=["a", "b", "c", "d"])
    with pytest.raises(setup_db.SetupError, match="did not accept that password for the user 'postgres'"):
        setup_db._admin_connection(_args())


def test_scripts_are_told_to_pass_the_password(fake):
    fake({"postgres": "secret"}, interactive=False)
    with pytest.raises(setup_db.SetupError, match="--admin-password"):
        setup_db._admin_connection(_args())
    fake({"postgres": "secret"}, interactive=False)
    assert setup_db._admin_connection(_args(admin_password="secret")) == "connected as postgres"


def test_no_known_administrator_is_explained(fake):
    fake({"someone-else": None})
    with pytest.raises(setup_db.SetupError) as stop:
        setup_db._admin_connection(_args())
    assert "no administrator user called 'postgres' or 'amitjain'" in str(stop.value)
    assert "--admin-user" in str(stop.value) and "Can't reach" not in str(stop.value)


def test_an_explicit_admin_user_is_the_only_one_tried(fake):
    server = fake({"postgres": None, "boss": None})
    assert setup_db._admin_connection(_args(admin_user="boss")) == "connected as boss"
    assert [u for u, _ in server.calls] == ["boss"]


def test_a_missing_user_is_not_called_unreachable():
    detail = 'connection failed: connection to server at "127.0.0.1", port 5432 failed: FATAL:  role "postgres" does not exist'
    assert not database.looks_unreachable(detail)
    assert "has no user 'postgres'" in database.explain(URL, RuntimeError(detail))


# ---------- waiting for PostgreSQL at login (start.command) ----------

def test_start_waits_for_postgres_that_is_still_starting(monkeypatch, capsys):
    calls = []

    def check(url):
        calls.append(url)
        if len(calls) < 3:
            raise database.DatabaseUnavailable("Can't reach PostgreSQL (PostgreSQL at 127.0.0.1:5432). ...")
        return "PostgreSQL 16.4"

    monkeypatch.setattr(database, "check_connection", check)
    monkeypatch.setattr(setup_db.time, "sleep", lambda s: None)
    assert setup_db._check_waiting(URL, 120) == "PostgreSQL 16.4"
    assert len(calls) == 3 and capsys.readouterr().out.count("Waiting for PostgreSQL") == 1


def test_waiting_gives_up_and_never_waits_for_other_problems(monkeypatch):
    clock = iter([0, 0, 50, 130, 200])
    monkeypatch.setattr(setup_db.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(setup_db.time, "sleep", lambda s: None)

    def down(url):
        raise database.DatabaseUnavailable("Can't reach PostgreSQL (somewhere).")

    monkeypatch.setattr(database, "check_connection", down)
    with pytest.raises(database.DatabaseUnavailable):
        setup_db._check_waiting(URL, 120)

    tries = []

    def wrong_password(url):
        tries.append(1)
        raise database.DatabaseUnavailable("PostgreSQL refused the user name or password (x).")

    monkeypatch.setattr(database, "check_connection", wrong_password)
    monkeypatch.setattr(setup_db.time, "monotonic", lambda: 0)
    with pytest.raises(database.DatabaseUnavailable):
        setup_db._check_waiting(URL, 120)
    assert len(tries) == 1  # a wrong password is reported at once
