"""Two database logins online: an owner and the app.

    owner login   owns the tables. Used only to upgrade the database (migrations) and to restore
                  backups: MIGRATION_DATABASE_URL.
    app login     what the running app uses (DATABASE_URL). It can read and change the business data,
                  but on audit_log it can only add and read: no UPDATE, DELETE or TRUNCATE. It owns
                  nothing, so it can't switch the audit trail's guard (the triggers) off, change
                  tables or drop them. alembic_version is read-only to it.

Online (DigitalOcean) the upgrade runs as its own step before each deploy, with the owner login:

    python -m app.prepare_db          (reads MIGRATION_DATABASE_URL and DATABASE_URL)

and the running app is given only DATABASE_URL, so even someone who took over the app process
couldn't rewrite the audit trail. The permissions are set again after every upgrade and restore, so
a restore (which loads tables without their permissions) can't leave them missing.

On the Mac there is one login (MIGRATION_DATABASE_URL empty): nothing here applies, as before.
"""
from __future__ import annotations

import sys

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from . import migrate
from .config import settings


class RoleProblem(RuntimeError):
    """The two logins are not set up right; the message says what to fix."""


def username(url: str) -> str:
    return make_url(url).username or ""


def separate_logins(owner_url: str, app_url: str) -> bool:
    """True when the app uses its own login, different from the owner's (PostgreSQL only)."""
    return bool(owner_url and app_url) and not owner_url.startswith("sqlite") and username(owner_url) != username(app_url)


def _libpq(url: str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def grant_app_login(owner_url: str, app_user: str) -> None:
    """Give the app login exactly what it needs. Run as the owner; safe to run again."""
    role = sql.Identifier(app_user)
    with psycopg.connect(_libpq(owner_url), autocommit=False) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app_user,)).fetchone()
        if not exists:
            raise RoleProblem(f"The app login '{app_user}' doesn't exist in PostgreSQL. Create it first "
                              "(online: the database's Users page), then run this again.")
        owned = conn.execute(
            "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = %s", (app_user,)
        ).fetchone()[0]
        if owned:
            raise RoleProblem(f"The app login '{app_user}' owns {owned} tables, so it could switch the audit "
                              "trail's guard off. Use a separate login for the app (see app/db_roles.py).")
        dbname = conn.execute("SELECT current_database()").fetchone()[0]
        for statement in (
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(dbname), role),
            sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role),
            sql.SQL("REVOKE CREATE ON SCHEMA public FROM {}").format(role),
            sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(role),
            sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(role),
            # the audit trail: add and read only
            sql.SQL("REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON audit_log FROM {}").format(role),
            # which database version this is: the app only reads it
            sql.SQL("REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM {}").format(role),
            # tables that future migrations add get the normal rights automatically
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}").format(role),
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {}").format(role),
        ):
            conn.execute(statement)
        conn.commit()


def prepare(owner_url: str, app_url: str) -> None:
    """Upgrade the database with the owner login, then set the app login's rights."""
    migrate.upgrade(owner_url)
    if separate_logins(owner_url, app_url):
        grant_app_login(owner_url, username(app_url))


def main() -> int:
    owner_url = settings.migration_database_url
    app_url = settings.require_database_url()
    if not owner_url:
        raise SystemExit("MIGRATION_DATABASE_URL is empty: set it to the owner login (online only).")
    if not separate_logins(owner_url, app_url):
        raise SystemExit("DATABASE_URL uses the same login as MIGRATION_DATABASE_URL. The app needs its own login.")
    try:
        prepare(owner_url, app_url)
    except RoleProblem as problem:
        raise SystemExit(str(problem)) from None
    print(f"Database upgraded. The app login '{username(app_url)}' can change data but only add to the audit trail.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
