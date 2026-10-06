"""More attempts to break the restore rehearsal (app/rehearse_restore.py). PostgreSQL only; the source is always
the test database (TEST_DATABASE_URL), never a real one. Nothing here drops a database by pattern: the only
databases dropped are ones this file made, by exact name."""
import os
import subprocess
import subprocess as sp
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app import backup, migrate, rehearse_restore
from test_rehearse_restore import ADMIN, SOURCE, _busy, _scratch_databases, _source_fingerprint, pg_tools  # noqa: F401

pytestmark = pytest.mark.skipif(not (SOURCE and ADMIN), reason="needs TEST_DATABASE_URL and TEST_PG_ADMIN_URL")
ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "SuperSecretPw9xyz"


def _set(url, **kw):
    return make_url(url).set(**kw).render_as_string(hide_password=False)


def _with_password(url):
    return _set(url, password=PASSWORD)


def _plain_url(url):
    return make_url(url).render_as_string(hide_password=False)


def _dump_text():
    """A plain-SQL dump of the source: the whole database content, to compare before and after."""
    args, env = backup._pg_args(SOURCE)
    r = sp.run([backup._pg_tool("pg_dump"), *args, "--format=plain", "--no-owner"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    # newer pg_dump adds a random \restrict token on every run
    return "\n".join(l for l in r.stdout.splitlines() if not l.startswith(("\\restrict", "\\unrestrict")))


def _exec(sql_text, url=SOURCE):
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            for s in sql_text.split(";;"):
                if s.strip():
                    conn.execute(text(s))
    finally:
        engine.dispose()


def _reset_source():
    from app import database

    if database.state.engine is not None:
        database.state.engine.dispose()
    _exec("DROP SCHEMA public CASCADE;;CREATE SCHEMA public")


def _cli(*args, env_extra=None):
    env = {k: v for k, v in os.environ.items() if k != "REHEARSAL_ADMIN_URL"}
    env.update(env_extra or {})
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return sp.run([sys.executable, "-m", "app.rehearse_restore", *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)


def _real_dump_failure(monkeypatch, which):
    """A pg_restore (the restore call, not the --list check) that fails, or a migration that fails."""
    real = backup._run

    def fake(cmd, env):
        if Path(str(cmd[0])).name == "pg_restore" and "--single-transaction" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "pg_restore: error: could not execute query: boom\n")
        return real(cmd, env)

    if which == "restore":
        monkeypatch.setattr(backup, "_run", fake)
    else:
        def bad(url):
            raise RuntimeError("migration exploded")
        monkeypatch.setattr(migrate, "upgrade", bad)


# ---------- the source is never changed ----------

def test_the_source_is_byte_for_byte_the_same_in_a_full_dump_after_a_run(client, pg_tools, capsys):
    _busy(client)
    before_dump, before_rows = _dump_text(), _source_fingerprint()
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is True
    assert _dump_text() == before_dump
    assert _source_fingerprint() == before_rows


def test_a_source_with_users_sessions_and_audit_rows_passes_and_its_secrets_are_not_printed(client, pg_tools, capsys):
    _busy(client)
    rows = _source_fingerprint()
    assert rows["users"] >= 1 and rows["user_sessions"] >= 1 and rows["audit_log"] >= 1
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is True
    out = capsys.readouterr().out
    assert "deleting its entries is refused" in out and "guard came back" in out
    assert "password" not in out.lower().replace("passwords", "")


def test_a_larger_database_passes(client, pg_tools, capsys):
    _busy(client)
    _exec("INSERT INTO parts (part_no, part_no_key, part_name, description, category, unit, status, extra, source, created_at, updated_at) "
          "SELECT 'BULK-' || g, 'bulk-' || g, 'Bulk part ' || g, '', 'Hardware', 'Nos', 'Active', '{}', '', now(), now() "
          "FROM generate_series(1, 3000) g;;"
          "INSERT INTO inventory (part_id, qty_on_hand, min_level, critical_level, rate, updated_at) "
          "SELECT id, 0, 0, 0, 0, now() FROM parts WHERE part_no LIKE 'BULK-%';;"
          "INSERT INTO audit_log (at, username, role, area, action, summary, details, ip) "
          "SELECT now(), 'bulk', 'owner', 'stock', 'x', 'bulk entry ' || g, '{}', '' FROM generate_series(1, 60000) g")
    rows = _source_fingerprint()
    assert rows["parts"] >= 3000 and rows["audit_log"] >= 60000
    dump = _dump_text()
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is True
    out = capsys.readouterr().out
    assert "FAIL" not in out and "row counts match the source" in out
    assert _source_fingerprint() == rows and _dump_text() == dump


# ---------- the temporary database is always removed ----------

@pytest.mark.parametrize("which", ["restore", "migration"])
def test_a_failing_restore_or_migration_fails_the_run_and_removes_the_temporary_database(client, pg_tools, monkeypatch, capsys, which):
    _busy(client)
    before_dbs, rows = _scratch_databases(), _source_fingerprint()
    _real_dump_failure(monkeypatch, which)
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is False
    out = capsys.readouterr().out
    assert "FAIL" in out
    assert ("could not execute query" in out) if which == "restore" else ("migration exploded" in out)
    assert _scratch_databases() == before_dbs, "temporary database left behind"
    assert _source_fingerprint() == rows


def test_an_unexpected_error_in_the_middle_still_removes_the_temporary_database(client, pg_tools, monkeypatch):
    before = _scratch_databases()

    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(rehearse_restore, "_check_audit_guard", boom)
    with pytest.raises(RuntimeError, match="disk full"):
        rehearse_restore.rehearse(SOURCE, ADMIN)
    assert _scratch_databases() == before


def test_the_temp_dump_folder_is_removed(client, pg_tools, monkeypatch, tmp_path):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    rehearse_restore.rehearse(SOURCE, ADMIN)
    assert not list(tmp_path.glob("aadhya-rehearsal-*"))


def test_a_database_that_already_has_a_rehearsal_name_is_never_touched(client, pg_tools):
    """Removal is by the exact name it made, never by pattern: a similarly named database of someone else stays."""
    decoy = "aadhya_rehearsal_decoy_keepme"
    _exec(f'DROP DATABASE IF EXISTS "{decoy}"', ADMIN)
    _exec(f'CREATE DATABASE "{decoy}"', ADMIN)
    try:
        assert rehearse_restore.rehearse(SOURCE, ADMIN) is True
        assert decoy in _scratch_databases()
    finally:
        _exec(f'DROP DATABASE IF EXISTS "{decoy}"', ADMIN)


def test_counters_below_the_highest_number_fail_the_run(client, pg_tools, capsys):
    _busy(client)
    _exec("UPDATE doc_counters SET last_value = 0 WHERE name = 'PRD'")
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is False
    assert "FAIL  document numbers" in capsys.readouterr().out


def test_negative_stock_in_the_source_fails_the_run(client, pg_tools, capsys):
    _busy(client)
    _exec("UPDATE inventory SET qty_on_hand = -1 WHERE part_id = (SELECT min(part_id) FROM inventory)")
    assert rehearse_restore.rehearse(SOURCE, ADMIN) is False
    assert "FAIL  no part has negative stock" in capsys.readouterr().out


# ---------- sources that are not a healthy Aadhya database ----------

def test_an_empty_source_fails_cleanly(pg_tools, capsys):
    _reset_source()
    before = _scratch_databases()
    try:
        ok = rehearse_restore.rehearse(SOURCE, ADMIN)
    except SystemExit as exc:
        ok = False
        assert isinstance(exc.code, str)  # a plain message, exit status 1
    assert ok is False
    assert _scratch_databases() == before


def test_a_source_that_is_not_an_aadhya_database_fails_cleanly(pg_tools):
    _reset_source()
    _exec("CREATE TABLE somebody_elses (id int);;INSERT INTO somebody_elses VALUES (1)")
    before = _scratch_databases()
    try:
        ok = rehearse_restore.rehearse(SOURCE, ADMIN)
    except SystemExit:
        ok = False
    assert ok is False
    assert _scratch_databases() == before
    assert _source_fingerprint() == {"somebody_elses": 1}


@pytest.mark.parametrize("shape", ["empty", "foreign"])
def test_command_line_on_an_empty_or_foreign_source_prints_no_traceback_and_exits_1(pg_tools, shape):
    _reset_source()
    if shape == "foreign":
        _exec("CREATE TABLE somebody_elses (id int)")
    r = _cli("--source", _plain_url(SOURCE), "--admin-url", _plain_url(ADMIN))
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "Traceback" not in r.stderr + r.stdout, (r.stdout, r.stderr)


def test_a_source_that_is_a_missing_database_fails_without_a_traceback(pg_tools):
    missing = _set(SOURCE, database="aadhya_does_not_exist_zzz")
    r = _cli("--source", missing, "--admin-url", _plain_url(ADMIN))
    assert r.returncode == 1
    assert "Traceback" not in r.stderr + r.stdout, (r.stdout, r.stderr)


def test_an_admin_url_that_cannot_connect_fails_without_a_traceback(client, pg_tools):
    bad_admin = _set(ADMIN, port=1)
    r = _cli("--source", _plain_url(SOURCE), "--admin-url", bad_admin)
    assert r.returncode == 1
    assert "Traceback" not in r.stderr + r.stdout, (r.stdout, r.stderr)


# ---------- command line, exit codes, passwords ----------

def test_command_line_pass_exits_0_and_a_remote_admin_exits_1(client, pg_tools):
    _busy(client)
    ok = _cli("--source", _plain_url(SOURCE), "--admin-url", _plain_url(ADMIN))
    assert ok.returncode == 0, (ok.stdout, ok.stderr)
    assert "RESTORE REHEARSAL PASSED" in ok.stdout
    remote = _cli("--source", _plain_url(SOURCE), "--admin-url", _set(ADMIN, host="db.example.com"))
    assert remote.returncode == 1 and "this computer only" in remote.stderr
    for odd in ("10.0.0.5", "0.0.0.0", "127.0.0.1.example.com", "localhost.evil.com"):
        r = _cli("--source", _plain_url(SOURCE), "--admin-url", _set(ADMIN, host=odd))
        assert r.returncode == 1 and "this computer only" in r.stderr, odd


def test_command_line_sqlite_source_exits_1(tmp_path):
    r = _cli("--source", f"sqlite:///{tmp_path / 'x.db'}", "--admin-url", _plain_url(ADMIN))
    assert r.returncode == 1 and "not PostgreSQL" in r.stderr


def test_command_line_failing_data_exits_1(client, pg_tools):
    _busy(client)
    _exec("UPDATE inventory SET qty_on_hand = qty_on_hand + 3 WHERE part_id = (SELECT min(part_id) FROM stock_transactions)")
    r = _cli("--source", _plain_url(SOURCE), "--admin-url", _plain_url(ADMIN))
    assert r.returncode == 1 and "RESTORE REHEARSAL FAILED" in r.stdout


def test_rehearsal_admin_url_from_the_environment_is_used(client, pg_tools):
    r = _cli("--source", _plain_url(SOURCE), env_extra={"REHEARSAL_ADMIN_URL": _plain_url(ADMIN)})
    assert r.returncode == 0, (r.stdout, r.stderr)
    # and a remote one from the environment is refused too
    r = _cli("--source", _plain_url(SOURCE), env_extra={"REHEARSAL_ADMIN_URL": _set(ADMIN, host="db.example.com")})
    assert r.returncode == 1


def _no_password(r):
    text_all = r.stdout + r.stderr
    assert PASSWORD not in text_all, text_all
    assert "%s" % PASSWORD[:8] not in text_all


def test_a_password_in_the_source_or_admin_url_is_never_printed(client, pg_tools):
    _busy(client)
    src, adm = _with_password(SOURCE), _with_password(ADMIN)
    assert PASSWORD in src
    # success
    _no_password(_cli("--source", src, "--admin-url", adm))
    # remote admin refused
    _no_password(_cli("--source", src, "--admin-url", _set(adm, host="db.example.com", password=PASSWORD)))
    # sqlite
    _no_password(_cli("--source", f"sqlite://:{PASSWORD}@/x.db", "--admin-url", adm))
    # missing database, wrong port (connection errors)
    _no_password(_cli("--source", _set(src, database="aadhya_nope_zzz", password=PASSWORD), "--admin-url", adm))
    _no_password(_cli("--source", _set(src, port=1, password=PASSWORD), "--admin-url", adm))
    _no_password(_cli("--source", src, "--admin-url", _set(adm, port=1, password=PASSWORD)))


def test_a_password_is_not_printed_when_the_restore_or_migration_fails(client, pg_tools, monkeypatch, capsys):
    _busy(client)
    src, adm = _with_password(SOURCE), _with_password(ADMIN)
    for which in ("restore", "migration"):
        with monkeypatch.context() as m:
            _real_dump_failure(m, which)
            assert rehearse_restore.rehearse(src, adm) is False
        out = capsys.readouterr()
        assert PASSWORD not in out.out + out.err
