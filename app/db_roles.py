"""Two database logins online: an owner and the app.

    owner login   owns the tables. Used only to upgrade the database (migrations) and to restore
                  backups: MIGRATION_DATABASE_URL.
    app login     what the running app uses (DATABASE_URL). It can read and change the business data,
                  but on audit_log it can only add and read: no UPDATE, DELETE or TRUNCATE. It owns
                  nothing, so it can't switch the audit trail's guard (the triggers) off, change
                  tables or drop them. alembic_version is read-only to it. It must not be a superuser, create logins,
                  belong to the owner login or be able to create objects: grant_app_login refuses it.
                  (A table added later that needs the same protection as audit_log needs its own REVOKE
                  here: the default privileges give new tables UPDATE and DELETE.)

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


def same_database(a: str, b: str) -> bool:
    """Both URLs point at the same server and database (the logins may differ)."""
    ua, ub = make_url(a), make_url(b)
    return (ua.host or "localhost", ua.port or 5432, ua.database) == (ub.host or "localhost", ub.port or 5432, ub.database)


def where(url: str) -> str:
    u = make_url(url)
    return f"database '{u.database}' on {u.host or 'localhost'}"


def separate_logins(owner_url: str, app_url: str) -> bool:
    """True when the app uses its own login, different from the owner's (PostgreSQL only)."""
    return bool(owner_url and app_url) and not owner_url.startswith("sqlite") and username(owner_url) != username(app_url)


def check_same_database(owner_url: str, app_url: str) -> None:
    if not same_database(owner_url, app_url):
        raise RoleProblem(f"MIGRATION_DATABASE_URL ({where(owner_url)}) and DATABASE_URL ({where(app_url)}) point at "
                          "different databases. They must be the same database with two logins.")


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
        # Nobody but the owner may create objects in this database. Granted to PUBLIC by default before
        # PostgreSQL 15 (and kept in databases upgraded from older versions); taking it from PUBLIC needs the
        # schema's or database's owner, so try, and check the result below either way.
        for statement in ("REVOKE CREATE ON SCHEMA public FROM PUBLIC", f"REVOKE CREATE ON DATABASE {sql.Identifier(dbname).as_string(conn)} FROM PUBLIC"):
            try:
                with conn.transaction():
                    conn.execute(statement)
            except psycopg.errors.InsufficientPrivilege:
                pass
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
        _check_app_login(conn, app_user, dbname)
        conn.commit()


def _check_app_login(conn, app_user: str, dbname: str) -> None:
    """Refuse an app login that could get round the guard, however the server created it."""
    flags = conn.execute(
        "SELECT rolsuper, rolcreaterole, rolbypassrls FROM pg_roles WHERE rolname = %s", (app_user,)
    ).fetchone()
    problems = [name for name, on in zip(("superuser", "may create logins", "bypasses row security"), flags) if on]
    if conn.execute("SELECT pg_has_role(%s, current_user, 'MEMBER')", (app_user,)).fetchone()[0]:
        problems.append("is a member of the owner login (could switch to it)")
    if conn.execute("SELECT has_schema_privilege(%s, 'public', 'CREATE')", (app_user,)).fetchone()[0]:
        problems.append("may create objects in schema public")
    if conn.execute("SELECT has_database_privilege(%s, %s, 'CREATE')", (app_user, dbname)).fetchone()[0]:
        problems.append("may create schemas in the database")
    if problems:
        raise RoleProblem(f"The app login '{app_user}' {'; '.join(problems)}. Remove that (as the database administrator), "
                          "then run this again: otherwise it could get round the audit trail's guard.")


def prepare(owner_url: str, app_url: str) -> None:
    """Upgrade the database with the owner login, then set the app login's rights."""
    if separate_logins(owner_url, app_url):
        check_same_database(owner_url, app_url)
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
