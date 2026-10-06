"""Back up or restore the database.

    python -m app.backup                      save a backup in data/backups/ and keep the latest 30
    python -m app.backup --dir D:\\Backups     save it somewhere else (a USB drive, a synced folder)
    python -m app.backup --keep 90            keep more backups
    python -m app.backup --restore FILE       put a backup back (stop the app first)

PostgreSQL (the normal setup) is backed up with pg_dump and restored with pg_restore. They come
with PostgreSQL (the installer's "Command Line Tools"); this finds them by itself, or set PG_BIN_DIR
in .env to the folder that holds them. A backup can be taken while the app is running.

SQLite (only used for trying things out) is copied with SQLite's online backup.
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from . import database
from . import db_roles
from .config import DATA_DIR, settings
from .database import is_sqlite

APP_NAME = "aadhya-erp"  # the application_name the app connects with (see database.py)


def _unique(path: Path) -> Path:
    """A name that isn't taken yet, so a backup or safety copy never overwrites an earlier one."""
    candidate, n = path, 1
    while candidate.exists():
        n += 1
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")  # "_" sorts after "." so pruning keeps the newest
    return candidate


# ---------- PostgreSQL ----------

def _pg_tool(name: str) -> str:
    """pg_dump / pg_restore: PG_BIN_DIR, then PATH, then the usual install folders (newest version first)."""
    exe = name + (".exe" if os.name == "nt" else "")
    chosen = os.getenv("PG_BIN_DIR", "").strip()
    if chosen and (Path(chosen) / exe).is_file():
        return str(Path(chosen) / exe)
    on_path = shutil.which(name)
    if on_path:
        return on_path
    if os.name == "nt":
        roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), r"C:\Program Files", r"C:\Program Files (x86)"]
        patterns = [str(Path(r) / "PostgreSQL" / "*" / "bin" / exe) for r in roots if r]
    else:
        patterns = [
            f"/usr/lib/postgresql/*/bin/{exe}",
            f"/opt/homebrew/opt/postgresql@*/bin/{exe}",
            f"/usr/local/opt/postgresql@*/bin/{exe}",
            f"/Applications/Postgres.app/Contents/Versions/*/bin/{exe}",
            f"/Library/PostgreSQL/*/bin/{exe}",
        ]

    def major(path: str) -> int:
        found = re.search(r"(\d+)", Path(path).parent.parent.name)
        return int(found.group(1)) if found else 0

    candidates = sorted({p for pattern in patterns for p in glob.glob(pattern)}, key=major, reverse=True)
    if candidates:
        return candidates[0]
    raise SystemExit(
        f"Can't find {name}. It comes with PostgreSQL (in the installer, keep 'Command Line Tools' ticked).\n"
        "If PostgreSQL is installed, set PG_BIN_DIR in the .env file to its bin folder, "
        "for example  PG_BIN_DIR=C:\\Program Files\\PostgreSQL\\16\\bin"
    )


def _pg_args(url: str) -> tuple[list[str], dict[str, str]]:
    """Connection flags for the pg_* tools. The password goes in the environment, not on the command line."""
    u = make_url(url)
    args: list[str] = ["-w"]  # never stop to ask for a password (this may run from Task Scheduler)
    if u.host:
        args += ["-h", u.host]
    if u.port:
        args += ["-p", str(u.port)]
    if u.username:
        args += ["-U", u.username]
    args += ["-d", u.database or "postgres"]
    env = {**os.environ, "PGCONNECT_TIMEOUT": "10", "PGOPTIONS": "-c lock_timeout=15000"}
    if u.password:
        env["PGPASSWORD"] = u.password
    if _sslmode(u):
        env["PGSSLMODE"] = _sslmode(u)  # pg_dump / pg_restore don't read ?sslmode from the address
    return args, env


def _run(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)


def _failure(url: str, action: str, result: subprocess.CompletedProcess) -> str:
    text = ((result.stderr or "") + (result.stdout or "")).strip()
    known = database.known_problem(url, text)
    if known:
        return f"{action} failed. {known}"
    if "server version mismatch" in text.lower():
        return (
            f"{action} failed: the PostgreSQL command-line tools are older than the server. Install the tools "
            "of the same version (they come with the PostgreSQL installer), or set PG_BIN_DIR in .env to the newer bin folder."
        )
    last = text.splitlines()[-1] if text else f"exit code {result.returncode}"
    return f"{action} failed: {last}"


def _verify_dump(path: Path) -> None:
    result = _run([_pg_tool("pg_restore"), "--list", str(path)], os.environ.copy())
    if result.returncode != 0 or not result.stdout.strip():
        raise SystemExit(f"{path.name} is not a usable backup ({(result.stderr or 'empty file').strip()}). Choose another one.")


def _pg_dump(url: str, target: Path) -> None:
    args, env = _pg_args(url)
    cmd = [_pg_tool("pg_dump"), *args, "--format=custom", "--no-owner", "--no-privileges", "--file", str(target)]
    result = _run(cmd, env)
    if result.returncode != 0:
        target.unlink(missing_ok=True)
        raise SystemExit(_failure(url, "Backup", result))
    try:
        _verify_dump(target)
    except SystemExit:
        target.unlink(missing_ok=True)
        raise SystemExit("The backup failed its check. Nothing was kept; try again.") from None


def _backup_pg(out_dir: Path, keep: int, url: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    target = _unique(out_dir / f"aadhya-{datetime.now():%Y%m%d-%H%M%S}.dump")
    _pg_dump(url, target)
    if keep > 0:
        for old in sorted(out_dir.glob("aadhya-*.dump"))[:-keep]:
            old.unlink()
    return target


def _sslmode(u) -> str | None:
    """The `?sslmode=require` of a connection address (a managed database asks for it), if there is one."""
    value = u.query.get("sslmode")
    if isinstance(value, (tuple, list)):
        value = value[-1] if value else None
    return value or None


def _connect(url: str, **extra) -> psycopg.Connection:
    u = make_url(url)
    ssl = {"sslmode": _sslmode(u)} if _sslmode(u) else {}
    return psycopg.connect(
        host=u.host, port=u.port, user=u.username, password=u.password, dbname=u.database, connect_timeout=10,
        **ssl, **extra
    )


def _app_is_running(url: str) -> bool:
    try:
        with _connect(url) as conn:
            row = conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND application_name = %s AND pid <> pg_backend_pid()",
                (APP_NAME,),
            ).fetchone()
    except psycopg.OperationalError as exc:
        raise SystemExit(database.explain(url, exc)) from None
    return bool(row and row[0])


def _replace_pg(url: str, dump: Path) -> None:
    """Remove the app's tables, then load the backup in one transaction (all or nothing)."""
    try:
        with _connect(url, options="-c lock_timeout=15000") as conn:
            tables = [r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
            for name in tables:  # also removes tables a newer version of the app added
                conn.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(name)))
            # and the app's own functions (e.g. the audit trail's read-only guard): a backup from before they
            # existed doesn't remove them, and the migration that makes them would then fail at the next start
            functions = [r[0] for r in conn.execute(
                "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proowner = (SELECT oid FROM pg_roles WHERE rolname = current_user) "
                "AND p.prokind = 'f' "  # plain functions only (not procedures or aggregates)
                "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')"  # not an extension's
            )]
            for signature in functions:  # regprocedure text is already a safely quoted name and argument list
                conn.execute(sql.SQL("DROP FUNCTION IF EXISTS {} CASCADE").format(sql.SQL(signature)))
    except psycopg.errors.LockNotAvailable:
        raise SystemExit("The database is in use. Stop the app first, then run the restore again.") from None
    except psycopg.errors.InsufficientPrivilege:
        raise SystemExit("A restore needs the database's owner login: set MIGRATION_DATABASE_URL to it "
                         "(the app's own login can't replace tables). Nothing was changed.") from None
    args, env = _pg_args(url)
    cmd = [_pg_tool("pg_restore"), *args, "--clean", "--if-exists", "--no-owner", "--no-privileges", "--single-transaction", str(dump)]
    result = _run(cmd, env)
    if result.returncode != 0:
        raise SystemExit(_failure(url, "Restore", result))


def _restore_pg(dump: Path, url: str, safety_dir: Path) -> Path:
    _verify_dump(dump)
    if _app_is_running(url):
        raise SystemExit("Aadhya ERP is still running. Close its window (or stop it), then run the restore again.")
    safety_dir.mkdir(parents=True, exist_ok=True)
    safety = _unique(safety_dir / f"before-restore-{datetime.now():%Y%m%d-%H%M%S}.dump")
    _pg_dump(url, safety)  # everything that is there now, so nothing is ever lost by a restore
    try:
        _replace_pg(url, dump)
    except SystemExit as failed:
        try:
            _replace_pg(url, safety)
        except SystemExit:
            raise SystemExit(f"{failed}\nPutting the previous data back failed too. It is saved in {safety}.") from None
        raise SystemExit(f"{failed}\nThe previous data was put back; nothing changed.") from None
    return safety


# ---------- SQLite (trying things out) ----------

def _sqlite_path(url: str) -> Path:
    database_file = make_url(url).database
    if not database_file or database_file == ":memory:":
        raise SystemExit("The database is in memory; there is nothing to back up.")
    return Path(database_file).expanduser().resolve()


def _integrity(path: Path) -> str:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()


def _backup_sqlite(out_dir: Path, keep: int, url: str) -> Path:
    db_path = _sqlite_path(url)
    if not db_path.is_file():
        raise SystemExit(f"No database at {db_path} yet. Start the app once first.")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = _unique(out_dir / f"aadhya-{datetime.now():%Y%m%d-%H%M%S}.db")
    src = sqlite3.connect(db_path, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    result = _integrity(target)
    if result != "ok":
        target.unlink(missing_ok=True)
        raise SystemExit(f"The copy failed its check ({result}). Nothing was kept; try again.")
    if keep > 0:
        for old in sorted(out_dir.glob("aadhya-*.db"))[:-keep]:
            old.unlink()
    return target


def _restore_sqlite(backup_file: Path, url: str) -> Path:
    db_path = _sqlite_path(url)
    result = _integrity(backup_file)
    if result != "ok":
        raise SystemExit(f"That backup is damaged ({result}). Choose another one.")
    # Keep the current database (and its -wal/-shm journal files) aside, then put the backup in place.
    # A stale -wal file left next to a restored database would corrupt it, so it must move too.
    aside = _unique(db_path.parent / "backups" / f"before-restore-{datetime.now():%Y%m%d-%H%M%S}")
    aside.mkdir(parents=True, exist_ok=True)
    try:
        for suffix in ("", "-wal", "-shm"):
            current = Path(f"{db_path}{suffix}")
            if current.exists():
                shutil.move(str(current), str(aside / current.name))
    except PermissionError:
        raise SystemExit("The database is in use. Stop the app first, then run the restore again.") from None
    shutil.copy2(backup_file, db_path)
    return aside


# ---------- public functions and command line ----------

def backup(out_dir: Path, keep: int = 30, url: str | None = None) -> Path:
    """Save a backup into out_dir and return its path."""
    url = url or settings.require_database_url()
    return _backup_sqlite(out_dir, keep, url) if is_sqlite(url) else _backup_pg(out_dir, keep, url)


def restore(backup_file: Path, url: str | None = None, safety_dir: Path | None = None) -> Path:
    # A restore drops and re-creates the tables: that needs the owner login when there are two
    # (app/db_roles.py). With one login (the Mac), DATABASE_URL is the owner.
    """Replace the current data with a backup. Returns where the previous data was kept.

    The app must be stopped. PostgreSQL: the previous data is saved as a backup file first, and put back
    automatically if loading the backup fails. SQLite: the old files are moved aside.
    """
    if url is None:
        app_url = settings.require_database_url()
        url = settings.migration_database_url or app_url
        if not is_sqlite(url) and not db_roles.same_database(url, app_url):  # never restore into another database
            raise SystemExit(f"MIGRATION_DATABASE_URL ({db_roles.where(url)}) and DATABASE_URL ({db_roles.where(app_url)}) "
                             "point at different databases. Fix .env first; nothing was changed.")
    backup_file = backup_file.expanduser().resolve()
    if not backup_file.is_file():
        raise SystemExit(f"Backup file not found: {backup_file}")
    if is_sqlite(url):
        aside = _restore_sqlite(backup_file, url)
    else:
        aside = _restore_pg(backup_file, url, safety_dir or DATA_DIR / "backups")
    try:
        _record_restore(url, backup_file, aside)
    except Exception as exc:  # noqa: BLE001 - the data IS restored; say so plainly, with where the old data is
        raise SystemExit(
            f"The backup {backup_file.name} was restored, and the previous data is kept in {aside}.\n"
            f"But the restore could not be noted in the audit trail ({str(exc).splitlines()[0]}).\n"
            "Don't run the restore again. Start the app and check it; if it doesn't start, ask for help with this message."
        ) from None
    return aside


def _record_restore(url: str, backup_file: Path, aside: Path) -> None:
    """Bring the restored database up to this version and say in the audit trail that a restore happened:
    everything after the backup's time is no longer in the trail (it is in the copy kept aside)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from . import audit, db_roles, migrate

    migrate.upgrade(url)
    app_url = settings.database_url
    if db_roles.separate_logins(url, app_url):  # a restore loads the tables without their permissions
        db_roles.grant_app_login(url, db_roles.username(app_url))
    engine = create_engine(url)
    try:
        with Session(engine) as db:
            audit.write(db, action="system.restore", user_id=None, username=audit.SERVER,
                        summary=f"On the server: restored the backup '{backup_file.name}'. Data and audit entries "
                                f"made after that backup are no longer here; they are kept in '{aside}'. "
                                "Production and sale numbers used after that backup will be given out again.",
                        details={"backup": str(backup_file), "previous_data_kept_in": str(aside)})
            db.commit()
    finally:
        engine.dispose()


def database_name(url: str) -> str:
    """Which database a restore would replace, in plain words."""
    return f"the SQLite file {_sqlite_path(url)}" if is_sqlite(url) else db_roles.where(url)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.backup", description="Back up or restore the Aadhya ERP database.")
    parser.add_argument("--dir", type=Path, default=DATA_DIR / "backups", help="folder for backups (default: data/backups)")
    parser.add_argument("--keep", type=int, default=30, help="how many backups to keep in that folder (0 = all)")
    parser.add_argument("--restore", type=Path, metavar="FILE", help="restore this backup file (stop the app first)")
    parser.add_argument("--yes", action="store_true", help="don't ask before restoring")
    args = parser.parse_args(argv)

    if args.restore:
        target = settings.migration_database_url or settings.require_database_url()
        if not args.yes:
            answer = input(f"Replace the data in {database_name(target)} with {args.restore.name}? "
                           "The current data is kept aside. Type YES: ")
            if answer.strip() != "YES":
                print("Nothing changed.")
                return
        aside = restore(args.restore, safety_dir=args.dir)
        print(f"Restored {args.restore.name}. The previous data is kept in {aside}. Start the app again.")
        print("Note: production and sale numbers used after that backup will be given out again to new documents.")
        return

    target = backup(args.dir, args.keep)
    print(f"Backup saved: {target} ({target.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(1)
