"""Database engines and sessions.

PostgreSQL is the database (DATABASE_URL). SQLite still works and is used by the
automatic tests and for quick experiments; nothing else in the app depends on it.

Stock must never go negative, even when two people post at the same moment.
With PostgreSQL that guarantee comes from SELECT ... FOR UPDATE row locks in the
inventory service. With SQLite every write transaction starts with BEGIN
IMMEDIATE, so writes run one after another.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class DatabaseUnavailable(RuntimeError):
    """The database can't be used; the message is written for the person running the app."""


class Base(DeclarativeBase):
    pass


class _State:
    url: str = ""
    engine: Engine | None = None
    write_engine: Engine | None = None
    read_session: sessionmaker | None = None
    write_session: sessionmaker | None = None


state = _State()


def is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def describe(url: str) -> str:
    """Where the database is, without the password."""
    u = make_url(url)
    if u.get_backend_name() == "sqlite":
        return f"SQLite file {u.database}"
    return f"PostgreSQL at {u.host or 'localhost'}:{u.port or 5432}, database '{u.database}'"


_UNREACHABLE = (
    "connection refused", "could not connect", "timeout expired", "could not translate host name",
    "name or service not known", "no route to host", "timed out", "starting up", "server closed the connection",
    "network is unreachable", "failed to resolve host",
)

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
START = "start.bat" if IS_WINDOWS else "./start.sh"


def how_to_start_postgres() -> str:
    """Where to switch PostgreSQL on, in the words of this computer's system."""
    if IS_WINDOWS:
        return "press Win+R, type services.msc, find 'postgresql-x64-16' and click Start"
    if IS_MAC:
        return "open Postgres.app and click Start; with Homebrew: brew services start postgresql@16"
    return "for example: sudo systemctl start postgresql"


def missing_role(detail: str) -> str | None:
    """The user name in 'role "x" does not exist', else None."""
    found = re.search(r'role "([^"]+)" does not exist', detail)
    return found.group(1) if found else None


def looks_unreachable(detail: str) -> bool:
    """True when the error text means the server could not be reached at all."""
    low = detail.lower()
    return any(marker in low for marker in _UNREACHABLE)


def known_problem(url: str, detail: str) -> str | None:
    """A plain sentence for the usual connection problems (wrong password, server off, no such database), else None."""
    low = detail.lower()
    where = describe(url)
    if "password authentication failed" in low or "no password supplied" in low or "authentication failed" in low:
        return (
            f"PostgreSQL refused the user name or password ({where}). Check DATABASE_URL in the .env file. "
            f"To set the database up again, delete the DATABASE_URL line from .env and run {START} again."
        )
    role = missing_role(detail)
    if role:
        return (
            f"PostgreSQL has no user '{role}' ({where}). Check DATABASE_URL in the .env file. "
            f"To set the database up again, delete the DATABASE_URL line from .env and run {START} again."
        )
    if "database" in low and "does not exist" in low:
        return (
            f"The database is missing ({where}). Delete the DATABASE_URL line from .env and run {START} "
            "again; it creates the database."
        )
    if looks_unreachable(detail):
        return (
            f"Can't reach PostgreSQL ({where}). Make sure PostgreSQL is installed and running "
            f"({how_to_start_postgres()}), then try again."
        )
    return None


def explain(url: str, exc: Exception) -> str:
    """Turn a connection error into one plain sentence about what to check."""
    detail = str(getattr(exc, "orig", None) or exc).strip()
    known = known_problem(url, detail)
    if known:
        return known
    first = detail.splitlines()[0] if detail else exc.__class__.__name__
    return f"Can't open the database ({describe(url)}): {first}"


def check_connection(url: str) -> str:
    """Connect once and return the server version. Raises DatabaseUnavailable with a plain message."""
    engine = create_engine(url, pool_pre_ping=False, **_engine_args(url))
    try:
        with engine.connect() as conn:
            if is_sqlite(url):
                return "SQLite " + conn.execute(text("select sqlite_version()")).scalar_one()
            return "PostgreSQL " + conn.execute(text("show server_version")).scalar_one().split()[0]
    except Exception as exc:  # noqa: BLE001 - every driver error becomes the same plain message
        raise DatabaseUnavailable(explain(url, exc)) from None
    finally:
        engine.dispose()


def _engine_args(url: str) -> dict:
    """Driver options: fail in 10 s (not minutes) when the server is off; name the connection for DBAs."""
    if is_sqlite(url):
        return {}
    return {"connect_args": {"connect_timeout": 10, "application_name": "aadhya-erp"}}


def _ensure_sqlite_dir(url: str) -> None:
    database = make_url(url).database
    if database and database != ":memory:":
        Path(database).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def _sqlite_pragmas(dbapi_conn) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


def configure(url: str) -> None:
    """Create (or re-create) the engines for a database URL."""
    if state.engine is not None:
        state.engine.dispose()
        if state.write_engine is not None and state.write_engine is not state.engine:
            state.write_engine.dispose()

    if is_sqlite(url):
        _ensure_sqlite_dir(url)
        args = {"check_same_thread": False, "timeout": 30}
        engine = create_engine(url, connect_args=args)
        write_engine = create_engine(url, connect_args=args)

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_conn, _record):  # pragma: no cover - trivial
            _sqlite_pragmas(dbapi_conn)

        @event.listens_for(write_engine, "connect")
        def _on_write_connect(dbapi_conn, _record):  # pragma: no cover - trivial
            dbapi_conn.isolation_level = None  # let SQLAlchemy emit BEGIN itself
            _sqlite_pragmas(dbapi_conn)

        @event.listens_for(write_engine, "begin")
        def _on_begin(conn):  # pragma: no cover - trivial
            conn.exec_driver_sql("BEGIN IMMEDIATE")
    else:
        # pool_pre_ping replaces a connection that PostgreSQL closed (restart, network blip) before it is used
        engine = create_engine(url, pool_pre_ping=True, **_engine_args(url))
        write_engine = engine

    state.url = url
    state.engine = engine
    state.write_engine = write_engine
    state.read_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    state.write_session = sessionmaker(bind=write_engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Session for read-only requests."""
    db = state.read_session()
    try:
        yield db
    finally:
        db.close()


def get_write_db() -> Iterator[Session]:
    """Session for requests that change data. Endpoints call db.commit()."""
    db = state.write_session()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def write_session() -> Session:
    """A write session for scripts (seed, backup, migrations helpers)."""
    return state.write_session()
