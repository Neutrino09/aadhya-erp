"""Rehearse a restore: prove that a backup of the database really comes back, without touching the real one.

    python -m app.rehearse_restore                      the app's database (DATABASE_URL in .env)
    python -m app.rehearse_restore --source URL         another one (for example the live one, read-only)

It takes a backup of the source (read-only: pg_dump never changes it), restores that backup into a new,
empty, temporary database on THIS computer's PostgreSQL, upgrades it with the app's own migrations, checks
that it holds together, and then removes the temporary database. Do it now and then, and after changing
anything about backups: a backup nobody has restored is only a hope.

The checks (each says PASS or FAIL):
  * every table has as many rows as the source (the source may grow while the backup is taken: a table is
    allowed to hold between its count before and after, and that is said);
  * the database version is the same as the source's;
  * the audit trail's guard (it refuses to change or delete entries) came back and still works;
  * the app's own migrations run on it (a restore of an older backup is brought up to date);
  * stock adds up: every part's stock is the sum of its movements, none is negative;
  * document numbers: each counter is at least as high as the highest number used.

Nothing is written to the source. The temporary database is removed at the end, always, by its exact name.
It is made on a local server only (127.0.0.1): a remote one is refused.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL, make_url

from . import backup, migrate
from .config import settings

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def default_admin_url() -> str:
    """The local PostgreSQL's administrator: REHEARSAL_ADMIN_URL, else this computer's login name (Postgres.app)."""
    given = os.getenv("REHEARSAL_ADMIN_URL", "").strip()
    if given:
        return given
    return str(URL.create("postgresql+psycopg", username=getpass.getuser(), host="127.0.0.1", port=5432, database="postgres"))


def _read_only(url: str) -> psycopg.Connection:
    """A connection that cannot change anything (the server refuses writes on it)."""
    conn = backup._connect(url, options="-c default_transaction_read_only=on")
    conn.autocommit = True
    return conn


def _tables(conn: psycopg.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]


def _counts(conn: psycopg.Connection, tables: list[str]) -> dict[str, int]:
    return {t: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))).fetchone()[0] for t in tables}


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[bool, str]] = []

    def check(self, ok: bool, text: str) -> bool:
        self.rows.append((ok, text))
        print(("  PASS  " if ok else "  FAIL  ") + text, flush=True)
        return ok

    @property
    def ok(self) -> bool:
        return bool(self.rows) and all(ok for ok, _ in self.rows)


def _check_data(conn: psycopg.Connection, report: Report) -> None:
    names = set(_tables(conn))
    if {"inventory", "stock_transactions"} <= names:
        bad = conn.execute(
            "SELECT p.part_no, i.qty_on_hand, COALESCE(s.total, 0) FROM inventory i JOIN parts p ON p.id = i.part_id "
            "LEFT JOIN (SELECT part_id, sum(qty) AS total FROM stock_transactions GROUP BY part_id) s ON s.part_id = i.part_id "
            "WHERE i.qty_on_hand <> COALESCE(s.total, 0) ORDER BY 1 LIMIT 5"
        ).fetchall()
        report.check(not bad, "stock adds up: every part's stock equals the sum of its movements"
                     + (f" (first mismatches: {[(r[0], str(r[1]), str(r[2])) for r in bad]}; "
                        "in a database older than the stock ledger, or edited by hand, this can be old data)" if bad else ""))
        negative = conn.execute("SELECT count(*) FROM inventory WHERE qty_on_hand < 0").fetchone()[0]
        report.check(negative == 0, f"no part has negative stock ({negative} found)")
    if "doc_counters" in names:
        problems = []
        for name, table in (("PRD", "production_orders"), ("SAL", "sales")):
            if table not in names:
                continue
            last = conn.execute("SELECT last_value FROM doc_counters WHERE name = %s", (name,)).fetchone()
            top = conn.execute(sql.SQL("SELECT COALESCE(max(doc_no), 0) FROM {}").format(sql.Identifier(table))).fetchone()[0]
            if last is None or last[0] < top:
                problems.append(f"{name}: counter {None if last is None else last[0]} is below the highest number {top}")
        report.check(not problems, "document numbers: counters are at or above the highest number used" + (f" ({problems})" if problems else ""))


def _check_audit_guard(url: str, report: Report) -> None:
    with backup._connect(url) as conn:
        if "audit_log" not in set(_tables(conn)):
            report.check(True, "audit trail: this backup is from before it existed (nothing to check)")
            return
        triggers = conn.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgrelid = 'audit_log'::regclass AND NOT tgisinternal"
        ).fetchone()[0]
        report.check(triggers >= 1, f"audit trail: its guard came back ({triggers} triggers on audit_log)")
        rows = conn.execute("SELECT count(*) FROM audit_log").fetchone()[0]
        if rows:
            refused = False
            try:
                conn.execute("DELETE FROM audit_log")
            except psycopg.Error:
                refused = True
            finally:
                conn.rollback()
            report.check(refused, "audit trail: deleting its entries is refused, as it should be")


def _first_line(exc: BaseException) -> str:
    """A short, plain reason from an error (psycopg's messages never carry the password)."""
    text = str(exc).strip().splitlines()
    return text[0] if text else type(exc).__name__


def rehearse(source: str, admin_url: str) -> bool:
    started = time.time()
    admin = make_url(admin_url)
    if admin.host not in LOOPBACK:  # an empty host would mean "whatever PGHOST says": refused too
        raise SystemExit("The temporary database is made on this computer only. Point REHEARSAL_ADMIN_URL at the "
                         "local PostgreSQL and name its host as 127.0.0.1.")
    if make_url(source).get_backend_name() != "postgresql":
        raise SystemExit("This rehearses PostgreSQL backups. The database is not PostgreSQL.")
    src = make_url(source)
    print(f"Source: {src.host or 'this computer'}:{src.port or 5432}/{src.database}  (only read)", flush=True)
    report = Report()
    scratch_name = f"aadhya_rehearsal_{datetime.now():%Y%m%d%H%M%S}_{os.getpid()}"
    scratch_url = str(admin.set(database=scratch_name))
    created = False
    with tempfile.TemporaryDirectory(prefix="aadhya-rehearsal-") as tmp:
        dump = Path(tmp) / "rehearsal.dump"
        try:
            try:
                with _read_only(source) as conn:
                    before_tables = _tables(conn)
                    before = _counts(conn, before_tables)
                    if "alembic_version" not in before_tables:
                        report.check(False, "the source does not look like an Aadhya ERP database "
                                            "(it has no alembic_version table), so there is nothing to rehearse")
                        return False
                    version_before = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            except psycopg.Error as exc:
                report.check(False, f"can't read the source database: {_first_line(exc)}")
                return False
            try:
                backup._pg_dump(source, dump)  # read-only for the source; checked with pg_restore --list
            except SystemExit as exc:
                report.check(False, f"backup of the source failed: {exc}")
                return False
            report.check(True, f"backup taken and checked ({dump.stat().st_size / 1024:.0f} KB)")
            try:
                with _read_only(source) as conn:
                    after = _counts(conn, before_tables)
                with backup._connect(admin_url) as conn:
                    conn.autocommit = True
                    conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(scratch_name)))
                created = True
            except psycopg.Error as exc:
                report.check(False, f"can't create the temporary database on this computer "
                                    f"(check REHEARSAL_ADMIN_URL): {_first_line(exc)}")
                return False
            args, env = backup._pg_args(scratch_url)
            result = backup._run([backup._pg_tool("pg_restore"), *args, "--no-owner", "--no-privileges",
                                  "--single-transaction", str(dump)], env)
            if not report.check(result.returncode == 0, "restored into a new temporary database"
                                + ("" if result.returncode == 0 else f": {(result.stderr or '').strip().splitlines()[-1:]}")):
                return False
            with backup._connect(scratch_url) as conn:
                conn.autocommit = True
                restored_tables = _tables(conn)
                missing = sorted(set(before_tables) - set(restored_tables))
                report.check(not missing, f"every table came back ({len(restored_tables)} tables)"
                             + (f"; missing: {missing}" if missing else ""))
                restored = _counts(conn, [t for t in before_tables if t in restored_tables])
                differ, grew = [], []
                for t in before_tables:
                    if t not in restored:
                        continue
                    low, high = min(before[t], after[t]), max(before[t], after[t])
                    if not low <= restored[t] <= high:
                        differ.append(f"{t}: backup has {restored[t]}, source has {before[t]}")
                    elif before[t] != after[t]:
                        grew.append(t)
                report.check(not differ, "row counts match the source" + (f" ({differ})" if differ else "")
                             + (f" (the source changed while the backup was taken: {grew})" if grew and not differ else ""))
                version_after = conn.execute("SELECT version_num FROM alembic_version").fetchone()
                report.check(version_after == version_before, f"database version is the same as the source's ({version_after[0] if version_after else None})")
            _check_audit_guard(scratch_url, report)
            try:
                migrate.upgrade(scratch_url)
                report.check(True, "the app's own migrations run on the restored copy")
            except Exception as exc:  # noqa: BLE001 - any failure is a failed check, with its reason
                report.check(False, f"the app's own migrations run on the restored copy: {type(exc).__name__}: {str(exc)[:200]}")
            with backup._connect(scratch_url) as conn:
                conn.autocommit = True
                _check_data(conn, report)
        finally:
            if created:  # exactly the database made above, never by pattern
                try:
                    with backup._connect(admin_url) as conn:
                        conn.autocommit = True
                        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(scratch_name)))
                    print(f"  (temporary database {scratch_name} removed)", flush=True)
                except psycopg.Error as exc:
                    print(f"  WARNING: could not remove the temporary database {scratch_name}: {_first_line(exc)}", flush=True)
            print(f"\n{'RESTORE REHEARSAL PASSED' if report.ok else 'RESTORE REHEARSAL FAILED'} in {time.time() - started:.0f} s", flush=True)
    return report.ok


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.rehearse_restore", description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", help="database to back up (default: DATABASE_URL from .env)")
    parser.add_argument("--admin-url", help="the local PostgreSQL administrator for the temporary database "
                                            "(default: REHEARSAL_ADMIN_URL, else this computer's login on 127.0.0.1)")
    args = parser.parse_args(argv)
    source = args.source or settings.require_database_url()
    sys.exit(0 if rehearse(source, args.admin_url or default_admin_url()) else 1)


if __name__ == "__main__":
    main()
