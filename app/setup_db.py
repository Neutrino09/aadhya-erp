"""Check the database, and on the very first start create it (PostgreSQL).

    python -m app.setup_db            check the database; if none is set up yet, create one
    python -m app.setup_db --check    only check (never asks, never creates anything)

start.bat and start.sh run this before every start.

The first time, it logs in as the PostgreSQL administrator: the user "postgres" (Windows,
Linux; it asks once for the password chosen when PostgreSQL was installed) or, on a Mac with
Postgres.app or Homebrew, your login name (usually no password). It creates the database
"aadhya" with its own user and a random password, and saves the connection in .env. The
administrator password is used once and is never stored.

For scripts:  python -m app.setup_db --admin-password SECRET   (or set PGPASSWORD)
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import secrets
import sys
import time
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL

from . import database
from .config import BASE_DIR, DATA_DIR, settings

DEFAULT_NAME = "aadhya"
ENV_FILE = BASE_DIR / ".env"
ENV_TEMPLATE = BASE_DIR / ".env.example"


class SetupError(Exception):
    """A problem, explained in plain words."""


def build_url(host: str, port: int, user: str, password: str, dbname: str) -> str:
    """A DATABASE_URL with the special characters in the password escaped."""
    url = URL.create("postgresql+psycopg", username=user, password=password, host=host, port=port, database=dbname)
    return url.render_as_string(hide_password=False)


def write_env(database_url: str, path: Path = ENV_FILE, template: Path = ENV_TEMPLATE) -> None:
    """Put DATABASE_URL into .env (created from .env.example if missing). Every other line stays as it is."""
    if path.is_file():
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    elif template.is_file():
        lines = template.read_text(encoding="utf-8-sig").splitlines()
    else:
        lines = []
    out: list[str] = []
    done = False
    for line in lines:
        if re.match(r"\s*DATABASE_URL\s*=", line):
            if not done:
                out.append(f"DATABASE_URL={database_url}")
                done = True
            continue
        out.append(line)
    if not done:
        out.append(f"DATABASE_URL={database_url}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)  # the file holds the database password
    except OSError:
        pass


def provision(conn: psycopg.Connection, db_name: str, db_user: str, db_password: str) -> bool:
    """Create the app's user and database if they are missing. Safe to run again.

    The user always gets the new password (an existing one is reset), so a lost .env can be recreated
    without losing data. Returns True when the database was new.
    """
    ident = sql.Identifier
    role_exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (db_user,)).fetchone() is not None
    conn.execute(
        sql.SQL("{} ROLE {} WITH LOGIN PASSWORD {}").format(
            sql.SQL("ALTER" if role_exists else "CREATE"), ident(db_user), sql.Literal(db_password)
        )
    )
    row = conn.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (db_name,)).fetchone()
    if row is None:
        # template0 + UTF8: Hindi or other non-English text in part or party names must always be storable
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(ident(db_name), ident(db_user))
        )
        return True
    if row[0] != db_user:
        conn.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(ident(db_name), ident(db_user)))
    return False


def probe(host: str, port: int, user: str, password: str, dbname: str) -> str:
    """Log in as the app user and make sure it can create tables. Returns the server version."""
    with psycopg.connect(host=host, port=port, user=user, password=password, dbname=dbname, connect_timeout=5) as conn:
        conn.execute("CREATE TABLE aadhya_setup_probe (id integer)")
        conn.rollback()
        return conn.execute("SHOW server_version").fetchone()[0].split()[0]


def _login_name() -> str:
    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - no login name available
        return ""


def _admin_candidates(args: argparse.Namespace) -> list[str]:
    """Who to try as the PostgreSQL administrator.

    Windows and Linux installers create the user 'postgres' (with a password). Postgres.app and Homebrew on a Mac
    create a user named after the Mac login instead, usually without a password. Both are tried, in that order.
    """
    if args.admin_user:
        return [args.admin_user]
    users = ["postgres"]
    login = _login_name()
    if login and login not in users:
        users.append(login)
    return users


def _unreachable(args: argparse.Namespace) -> str:
    if database.IS_WINDOWS:
        install = ("Install PostgreSQL 16 or newer from https://www.postgresql.org/download/windows/\n"
                   "                      (keep the port 5432, and remember the password you set for the user 'postgres').")
        port_cmd = r"python -m app.setup_db --port 5433"
    elif database.IS_MAC:
        install = ("Install Postgres.app from https://postgresapp.com/ (move it to Applications, open it,\n"
                   "                      click Initialize), or with Homebrew: brew install postgresql@16.")
        port_cmd = ".venv/bin/python -m app.setup_db --port 5433"
    else:
        install = "Install PostgreSQL 16 or newer with your system's package manager."
        port_cmd = ".venv/bin/python -m app.setup_db --port 5433"
    return (
        f"Can't reach PostgreSQL on {args.host}:{args.port}.\n"
        f"  Not installed yet?  {install}\n"
        f"  Installed?          Make sure it is running: {database.how_to_start_postgres()}.\n"
        f"                      If it uses another port, run:  {port_cmd}\n"
        f"Then run {database.START} again."
    )


def _admin_connection(args: argparse.Namespace) -> psycopg.Connection:
    """Log in as the PostgreSQL administrator. Asks for a password only when the server wants one."""
    interactive = sys.stdin.isatty()
    missing: list[str] = []
    for user in _admin_candidates(args):
        password = args.admin_password
        prompts = 0
        while True:
            try:
                conn = psycopg.connect(
                    host=args.host, port=args.port, user=user, password=password or None,
                    dbname="postgres", connect_timeout=5, autocommit=True,
                )
                args.admin_user = user
                return conn
            except psycopg.OperationalError as exc:
                detail = str(exc)
                low = detail.lower()
                if database.missing_role(detail):
                    missing.append(user)
                    break  # try the next likely administrator
                if "password authentication failed" in low or "no password supplied" in low:
                    if not interactive:
                        if password:
                            raise SetupError(f"PostgreSQL did not accept that password for the user '{user}'.") from None
                        raise SetupError(
                            f"PostgreSQL needs the password of the user '{user}'. "
                            "Give it with --admin-password (or the PGPASSWORD variable)."
                        ) from None
                    if prompts == 3:
                        raise SetupError(f"PostgreSQL did not accept that password for the user '{user}'.") from None
                    if password:
                        print("That password was not accepted. Try again.")
                    password = getpass.getpass(
                        f"Password of the PostgreSQL user '{user}' (set when PostgreSQL was installed; typing is hidden): "
                    )
                    prompts += 1
                    continue
                if database.looks_unreachable(detail):
                    raise SetupError(_unreachable(args)) from None
                first = detail.strip().splitlines()[0]
                raise SetupError(f"Can't log in to PostgreSQL on {args.host}:{args.port}: {first}") from None
    names = " or ".join(f"'{u}'" for u in missing)
    raise SetupError(
        f"PostgreSQL has no administrator user called {names}.\n"
        "Run this again with the name of the PostgreSQL administrator, for example:\n"
        f"  python -m app.setup_db --admin-user yourname\n"
        f"Then run {database.START} again."
    )


def first_time_setup(args: argparse.Namespace) -> None:
    print("First start: setting up the PostgreSQL database for Aadhya ERP.")
    print("It creates a database called '%s' with its own user. Other databases are not touched." % args.db_name)
    old_file = DATA_DIR / "aadhya.db"
    if old_file.is_file():
        print(
            f"\nNote: an older SQLite database exists ({old_file}). The app no longer uses it, so it stays as it is.\n"
            "If it holds data you need, use the older version to export Part Master, Item Master Data and the "
            "stock count to Excel, then import them here.\n"
        )
    conn = _admin_connection(args)
    with conn:
        version = conn.execute("SHOW server_version").fetchone()[0].split()[0]
        db_password = secrets.token_urlsafe(24)
        try:
            created = provision(conn, args.db_name, args.db_user, db_password)
        except psycopg.errors.InsufficientPrivilege:
            raise SetupError(
                f"The PostgreSQL user '{args.admin_user}' is not allowed to create users and databases. "
                "Use the administrator user 'postgres'."
            ) from None
        except psycopg.Error as exc:
            first = str(exc).strip().splitlines()[0]
            raise SetupError(f"PostgreSQL could not create the database: {first}") from None
    try:
        probe(args.host, args.port, args.db_user, db_password, args.db_name)
    except psycopg.Error as exc:
        first = str(exc).strip().splitlines()[0]
        raise SetupError(f"The new database was created but the app user can't use it: {first}") from None
    url = build_url(args.host, args.port, args.db_user, db_password, args.db_name)
    try:
        write_env(url)
    except OSError as exc:
        raise SetupError(f"The database is ready but the settings file .env could not be written ({exc}). Run this again.") from None
    what = "created" if created else "found (its data is kept)"
    print(f"Database '{args.db_name}' {what} on PostgreSQL {version}.")
    print("The connection is saved in the file .env. Keep that file private: it holds the database password.")


def _check_waiting(url: str, wait: float) -> str:
    """Check the database; if PostgreSQL isn't up yet (just after login), keep trying for `wait` seconds."""
    deadline = time.monotonic() + max(wait, 0)
    told = False
    while True:
        try:
            return database.check_connection(url)
        except database.DatabaseUnavailable as exc:
            if time.monotonic() >= deadline or not str(exc).startswith("Can't reach PostgreSQL"):
                raise
            if not told:
                print("Waiting for PostgreSQL to start...", flush=True)
                told = True
            time.sleep(3)


def run(args: argparse.Namespace) -> int:
    url = settings.database_url
    if url:
        try:
            version = _check_waiting(url, args.wait)
        except database.DatabaseUnavailable as exc:
            raise SetupError(str(exc)) from None
        print(f"Database OK: {version} ({database.describe(url)})")
        return 0
    if args.check:
        raise SetupError(f"The database is not set up yet. Run {database.START} (or: python -m app.setup_db) once.")
    first_time_setup(args)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.setup_db", description="Check the database; create it on the first start.")
    parser.add_argument("--check", action="store_true", help="only check the database; never ask or create anything")
    parser.add_argument("--wait", type=float, default=0, metavar="SECONDS",
                        help="if PostgreSQL isn't running yet, keep trying this long (used at login)")
    parser.add_argument("--host", default="127.0.0.1", help="where PostgreSQL runs (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5432, help="PostgreSQL port (default 5432)")
    parser.add_argument("--admin-user", default="", help="PostgreSQL administrator (default: 'postgres', then your login name)")
    parser.add_argument("--admin-password", default=os.getenv("PGPASSWORD", ""), help="its password (default: ask, or PGPASSWORD)")
    parser.add_argument("--db-name", default=DEFAULT_NAME, help="database to create (default aadhya)")
    parser.add_argument("--db-user", default=DEFAULT_NAME, help="user the app logs in as (default aadhya)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # old Windows consoles can't print every character
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    try:
        return run(args)
    except SetupError as exc:
        print(f"\n{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
