"""Logins, sessions, the wrong-password limit and managing users (Phase 1, task 1)."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import auth, database
from app.main import app
from app.models import LoginAttempt, User, UserSession, utcnow

from conftest import HEADERS, PASSWORD, add_user, client_as, log_in


def login(c, username, password):
    return c.post("/api/auth/login", json={"username": username, "password": password})


def fresh_browser():
    return TestClient(app, headers=HEADERS)


def db_rows(model):
    db = database.state.read_session()
    try:
        return list(db.execute(select(model)).scalars())
    finally:
        db.close()


def run_sql(statement):
    db = database.write_session()
    try:
        db.execute(statement)
        db.commit()
    finally:
        db.close()


# ---------- nothing without a login ----------

def test_everything_under_api_needs_a_login(anon):
    r = anon.get("/api/parts")
    assert r.status_code == 401 and r.json()["login_required"] is True
    for path in ("/api/dashboard", "/api/inventory", "/api/sales", "/api/meta", "/api/users", "/api/auth/me",
                 "/api/openapi.json", "/api/docs"):
        assert anon.get(path).status_code == 401, path
    assert anon.post("/api/parts", json={}).status_code == 401
    assert anon.get("/api/health").status_code == 200
    assert anon.get("/").status_code == 200  # the login screen itself
    assert anon.get("/openapi.json").status_code != 200  # no API description outside /api/


def test_login_needs_the_app_header(anon):
    add_user("ravi", "floor")
    bare = TestClient(app)
    assert bare.post("/api/auth/login", json={"username": "ravi", "password": PASSWORD}).status_code == 403


# ---------- logging in and out ----------

def test_login_sets_a_safe_cookie_and_stores_only_hashes(anon):
    add_user("Ravi", "floor")
    r = login(anon, "RAVI", PASSWORD)  # user names ignore capitals
    assert r.status_code == 200
    body = r.json()
    assert body["username"] == "Ravi" and body["role"] == "floor"
    assert "password" not in str(body).lower().replace("must_change_password", "")
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    token = anon.cookies.get(auth.COOKIE_NAME)
    assert token and len(token) >= 40

    user = db_rows(User)[0]
    assert user.password_hash.startswith("scrypt$") and PASSWORD not in user.password_hash
    sessions = db_rows(UserSession)
    assert len(sessions) == 1 and sessions[0].token_hash != token and len(sessions[0].token_hash) == 64
    assert anon.get("/api/auth/me").json()["username"] == "Ravi"
    assert anon.get("/api/parts").status_code == 200


def test_wrong_password_and_unknown_user_get_the_same_answer(anon):
    add_user("ravi", "floor")
    wrong = login(anon, "ravi", "not-the-password")
    nobody = login(anon, "nobody", PASSWORD)
    assert wrong.status_code == nobody.status_code == 401
    assert wrong.json()["detail"] == nobody.json()["detail"] == "Wrong user name or password."
    assert auth.COOKIE_NAME not in anon.cookies


def test_logout_ends_the_session(client):
    token = client.cookies.get(auth.COOKIE_NAME)
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/parts").status_code == 401
    stolen = TestClient(app, headers=HEADERS, cookies={auth.COOKIE_NAME: token})
    assert stolen.get("/api/parts").status_code == 401  # the old token is gone from the server too
    assert fresh_browser().post("/api/auth/logout").status_code == 200  # logging out twice is harmless


def test_made_up_cookie_is_refused(anon):
    fake = TestClient(app, headers=HEADERS, cookies={auth.COOKIE_NAME: "x" * 43})
    assert fake.get("/api/parts").status_code == 401


def test_sessions_expire(client):
    run_sql(update(UserSession).values(last_seen_at=utcnow() - timedelta(days=15)))
    assert client.get("/api/parts").status_code == 401
    log_in(client, "owner")
    run_sql(update(UserSession).values(created_at=utcnow() - timedelta(days=31)))
    assert client.get("/api/parts").status_code == 401
    assert db_rows(UserSession) == []  # expired sessions are cleaned up


# ---------- wrong-password limit ----------

def test_five_wrong_passwords_lock_that_user_name_for_15_minutes(anon):
    add_user("ravi", "floor")
    add_user("meena", "accounts")
    for _ in range(5):
        assert login(anon, "ravi", "wrong-password-1").status_code == 401
    locked = login(anon, "ravi", PASSWORD)  # even the right password waits
    assert locked.status_code == 429 and "15 minutes" in locked.json()["detail"]
    assert login(fresh_browser(), "meena", PASSWORD).status_code == 200  # others are not affected

    run_sql(update(LoginAttempt).values(at=utcnow() - timedelta(minutes=16)))
    assert login(anon, "ravi", PASSWORD).status_code == 200


def test_a_good_login_clears_the_count(anon):
    add_user("ravi", "floor")
    for _ in range(4):
        login(anon, "ravi", "wrong-password-1")
    assert login(anon, "ravi", PASSWORD).status_code == 200
    for _ in range(4):
        login(anon, "ravi", "wrong-password-1")
    assert login(anon, "ravi", PASSWORD).status_code == 200


def test_many_wrong_passwords_from_one_address_are_stopped(anon):
    for i in range(auth.IP_LOCK_AFTER):
        login(anon, f"guess{i}", "wrong-password-1")
    add_user("ravi", "floor")
    assert login(anon, "ravi", PASSWORD).status_code == 429


# ---------- owner manages users ----------

def new_user(c, username="ravi", role="floor", password="temporary-pass-1", full_name="Ravi Kumar"):
    return c.post("/api/users", json={"username": username, "full_name": full_name, "role": role, "password": password})


def test_owner_adds_a_user_who_must_choose_a_password(client):
    r = new_user(client)
    assert r.status_code == 201, r.text
    assert r.json()["must_change_password"] is True and r.json()["role_label"] == "Floor"

    ravi = client_as("ravi", "temporary-pass-1")
    blocked = ravi.get("/api/parts")
    assert blocked.status_code == 403 and blocked.json()["password_change_required"] is True
    assert ravi.get("/api/auth/me").status_code == 200

    weak = ravi.post("/api/auth/password", json={"current_password": "temporary-pass-1", "new_password": "short"})
    assert weak.status_code == 422 and "at least 10" in weak.json()["detail"]
    same = ravi.post("/api/auth/password", json={"current_password": "temporary-pass-1", "new_password": "temporary-pass-1"})
    assert same.status_code == 422
    ok = ravi.post("/api/auth/password", json={"current_password": "temporary-pass-1", "new_password": "ravi-own-pass-9"})
    assert ok.status_code == 200 and ok.json()["must_change_password"] is False
    assert ravi.get("/api/parts").status_code == 200
    assert login(fresh_browser(), "ravi", "ravi-own-pass-9").status_code == 200


@pytest.mark.parametrize(
    "body, message",
    [
        ({"username": "ab"}, "3 to 40"),
        ({"username": "has space"}, "3 to 40"),
        ({"password": "short"}, "at least 10"),
        ({"username": "ravi.k", "password": "Ravi.K"}, "at least 10"),
        ({"username": "ravikumar1", "password": "RaviKumar1"}, "same as the user name"),
        ({"password": "aaaaaaaaaaaa"}, "too easy"),
        ({"full_name": "   "}, "Full name"),
    ],
)
def test_bad_user_details_are_explained(client, body, message):
    full = {"username": "ravi", "full_name": "Ravi Kumar", "role": "floor", "password": "temporary-pass-1", **body}
    r = client.post("/api/users", json=full)
    assert r.status_code == 422, r.text
    assert message in r.json()["detail"]


def test_user_names_are_unique_ignoring_capitals(client):
    assert new_user(client, "Ravi").status_code == 201
    r = new_user(client, "RAVI")
    assert r.status_code == 409 and "already used" in r.json()["detail"]


def test_only_the_owner_manages_users(client):
    for role in ("floor", "accounts", "viewer"):
        add_user(f"{role}1", role)
        other = client_as(f"{role}1")
        assert other.get("/api/users").status_code == 403
        assert new_user(other, f"x{role}").status_code == 403
        assert other.put("/api/users/1", json={"full_name": "X", "role": "floor", "is_active": False}).status_code == 403
        assert other.post("/api/users/1/password", json={"password": "another-pass-1"}).status_code == 403
    assert len(client.get("/api/users").json()) == 4


def test_switching_a_user_off_logs_them_out_at_once(client):
    uid = new_user(client).json()["id"]
    client.post(f"/api/users/{uid}/password", json={"password": "temporary-pass-2"})
    ravi = client_as("ravi", "temporary-pass-2")
    assert ravi.get("/api/auth/me").status_code == 200
    r = client.put(f"/api/users/{uid}", json={"full_name": "Ravi Kumar", "role": "floor", "is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert ravi.get("/api/auth/me").status_code == 401
    off = login(fresh_browser(), "ravi", "temporary-pass-2")
    assert off.status_code == 401 and off.json()["detail"] == "Wrong user name or password."  # no hint that the old password still works
    client.put(f"/api/users/{uid}", json={"full_name": "Ravi Kumar", "role": "floor", "is_active": True})
    assert login(fresh_browser(), "ravi", "temporary-pass-2").status_code == 200


def test_owner_resets_a_forgotten_password(client):
    uid = new_user(client).json()["id"]
    ravi = client_as("ravi", "temporary-pass-1")
    ravi.post("/api/auth/password", json={"current_password": "temporary-pass-1", "new_password": "ravi-own-pass-9"})
    r = client.post(f"/api/users/{uid}/password", json={"password": "reset-pass-123"})
    assert r.status_code == 200 and r.json()["must_change_password"] is True
    assert ravi.get("/api/auth/me").status_code == 401  # logged out everywhere
    assert login(fresh_browser(), "ravi", "ravi-own-pass-9").status_code == 401
    assert login(fresh_browser(), "ravi", "reset-pass-123").status_code == 200


def test_changing_your_password_logs_out_your_other_browsers(client):
    phone = client_as("owner")
    r = client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "owner-new-pass-1"})
    assert r.status_code == 200
    assert client.get("/api/parts").status_code == 200  # this browser stays logged in
    assert phone.get("/api/parts").status_code == 401


def test_wrong_current_password_counts_towards_the_limit(client):
    for _ in range(5):
        r = client.post("/api/auth/password", json={"current_password": "wrong-password-1", "new_password": "owner-new-pass-1"})
        assert r.status_code == 422 and "current password is wrong" in r.json()["detail"]
    r = client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "owner-new-pass-1"})
    assert r.status_code == 429


def test_there_is_always_an_active_owner(client):
    me = client.get("/api/auth/me").json()
    off = client.put(f"/api/users/{me['id']}", json={"full_name": "Owner", "role": "owner", "is_active": False})
    assert off.status_code == 409 and "your own login" in off.json()["detail"]
    demote = client.put(f"/api/users/{me['id']}", json={"full_name": "Owner", "role": "viewer", "is_active": True})
    assert demote.status_code == 409 and "at least one active owner" in demote.json()["detail"]

    second = new_user(client, "partner", "owner").json()
    assert client.put(f"/api/users/{me['id']}", json={"full_name": "Owner", "role": "accounts", "is_active": True}).status_code == 200
    # now this browser belongs to an Accounts user: the owner pages are closed at once
    assert client.get("/api/users").status_code == 403
    partner = client_as("partner", "temporary-pass-1")
    partner.post("/api/auth/password", json={"current_password": "temporary-pass-1", "new_password": "partner-pass-12"})
    r = partner.put(f"/api/users/{second['id']}", json={"full_name": "Partner", "role": "floor", "is_active": True})
    assert r.status_code == 409


# ---------- first owner from the command line ----------

def test_create_owner_command(anon, monkeypatch, capsys):
    from app import create_owner
    from app.config import settings

    monkeypatch.setattr(settings, "database_url", database.state.url)
    monkeypatch.setattr(database, "configure", lambda url: None)  # keep the test's engine
    monkeypatch.setenv("OWNER_PASSWORD", "first-owner-pass")

    with pytest.raises(SystemExit, match="full name"):
        create_owner.main(["--username", "aadish"])
    assert create_owner.main(["--username", "aadish", "--name", "Aadish Jain"]) == 0
    me = log_in(fresh_browser(), "aadish", "first-owner-pass").get("/api/auth/me").json()
    assert me["role"] == "owner" and me["must_change_password"] is False and me["full_name"] == "Aadish Jain"

    with pytest.raises(SystemExit, match="already exists"):
        create_owner.main(["--username", "AADISH", "--name", "Again"])
    monkeypatch.setenv("OWNER_PASSWORD", "short")
    with pytest.raises(SystemExit, match="at least 10"):
        create_owner.main(["--username", "aadish", "--reset"])

    monkeypatch.setenv("OWNER_PASSWORD", "second-owner-pass")
    assert create_owner.main(["--username", "aadish", "--reset"]) == 0
    assert login(fresh_browser(), "aadish", "first-owner-pass").status_code == 401
    assert login(fresh_browser(), "aadish", "second-owner-pass").status_code == 200
    with pytest.raises(SystemExit, match="no user"):
        create_owner.main(["--username", "nobody", "--reset"])


# ======================================================================
# Added by the tester: gaps in the checks above
# ======================================================================

import threading  # noqa: E402

from conftest import TEST_DATABASE_URL  # noqa: E402

needs_postgresql = pytest.mark.skipif(not TEST_DATABASE_URL, reason="row and advisory locks: PostgreSQL only")


def browser_at(ip):
    """A browser on another network address."""
    return TestClient(app, headers=HEADERS, client=(ip, 50000))


def user_id(username):
    return next(u.id for u in db_rows(User) if u.username_key == username.lower())


def failures_recorded(username):
    return sum(1 for a in db_rows(LoginAttempt) if a.username_key == username and not a.success)


# ---------- sessions of people who are switched off or change role ----------

def test_cookie_of_a_user_switched_off_outside_the_app_stops_working(client):
    """Even when is_active is changed without ending the sessions (by hand, a script), the cookie is refused."""
    add_user("ravi", "floor")
    ravi = client_as("ravi")
    assert ravi.get("/api/auth/me").status_code == 200
    run_sql(update(User).where(User.username_key == "ravi").values(is_active=False))
    r = ravi.get("/api/parts")
    assert r.status_code == 401 and r.json()["login_required"] is True
    assert all(s.user_id != user_id("ravi") for s in db_rows(UserSession))  # the session was deleted
    run_sql(update(User).where(User.username_key == "ravi").values(is_active=True))
    assert ravi.get("/api/parts").status_code == 401  # switching on again doesn't bring the old cookie back


def test_switched_off_user_gets_the_wrong_password_answer(client):
    add_user("ravi", "floor")
    client.put(f"/api/users/{user_id('ravi')}", json={"full_name": "Ravi", "role": "floor", "is_active": False})
    right = login(fresh_browser(), "ravi", PASSWORD)
    wrong = login(fresh_browser(), "ravi", "wrong-password-1")
    assert right.status_code == wrong.status_code == 401
    assert right.json()["detail"] == wrong.json()["detail"] == "Wrong user name or password."
    assert auth.COOKIE_NAME not in right.cookies


def test_role_change_takes_effect_without_logging_in_again(client):
    add_user("ravi", "floor")
    ravi = client_as("ravi")
    uid = user_id("ravi")
    assert ravi.get("/api/users").status_code == 403
    assert client.put(f"/api/users/{uid}", json={"full_name": "Ravi", "role": "owner", "is_active": True}).status_code == 200
    assert ravi.get("/api/auth/me").json()["role"] == "owner"  # same cookie, new role
    assert ravi.get("/api/users").status_code == 200
    assert client.put(f"/api/users/{uid}", json={"full_name": "Ravi", "role": "viewer", "is_active": True}).status_code == 200
    assert ravi.get("/api/users").status_code == 403  # taken away at once, too
    assert ravi.get("/api/auth/me").json()["role"] == "viewer"


# ---------- people on a temporary password ----------

def test_temporary_password_user_sees_only_their_own_details(client):
    new_user(client, "ravi", "floor", "temporary-pass-1", "Ravi Kumar")
    ravi = client_as("ravi", "temporary-pass-1")
    me = ravi.get("/api/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["username"] == "ravi" and body["full_name"] == "Ravi Kumar" and body["role"] == "floor"
    assert body["must_change_password"] is True and body["is_active"] is True
    assert "password_hash" not in body
    for path in ("/api/parts", "/api/inventory", "/api/dashboard", "/api/users", "/api/api/docs", "/api/openapi.json"):
        r = ravi.get(path)
        assert r.status_code == 403 and r.json()["password_change_required"] is True, path
    assert ravi.post("/api/parts", json={"part_no": "X1", "part_name": "X", "unit": "Nos", "category": "C"}).status_code == 403
    assert ravi.post("/api/auth/logout").status_code == 200
    assert ravi.get("/api/auth/me").status_code == 401


def test_an_owner_on_a_temporary_password_cannot_manage_users_yet(client):
    new_user(client, "partner", "owner")
    partner = client_as("partner", "temporary-pass-1")
    assert partner.get("/api/users").status_code == 403
    r = new_user(partner, "sneaky", "owner")
    assert r.status_code == 403 and r.json()["password_change_required"] is True
    assert "sneaky" not in [u["username"] for u in client.get("/api/users").json()]


def test_wrong_current_password_on_first_login_is_refused(client):
    new_user(client, "ravi", "floor", "temporary-pass-1")
    ravi = client_as("ravi", "temporary-pass-1")
    r = ravi.post("/api/auth/password", json={"current_password": "not-the-temp-1", "new_password": "ravi-own-pass-9"})
    assert r.status_code == 422 and "current password is wrong" in r.json()["detail"]
    assert ravi.get("/api/auth/me").json()["must_change_password"] is True
    assert login(fresh_browser(), "ravi", "ravi-own-pass-9").status_code == 401


# ---------- bad login requests are 4xx, never 500 ----------

@pytest.mark.parametrize(
    "body",
    [
        {"username": "r" * 41, "password": PASSWORD},
        {"username": "ravi", "password": "p" * 129},
        {"username": "ravi"},
        {"password": PASSWORD},
        {},
        {"username": None, "password": PASSWORD},
        {"username": ["ravi"], "password": PASSWORD},
        {"username": "ravi", "password": 12345678901},
    ],
)
def test_malformed_login_is_422(anon, body):
    add_user("ravi", "floor")
    r = anon.post("/api/auth/login", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]
    assert auth.COOKIE_NAME not in anon.cookies


def test_login_body_that_is_not_json_is_422(anon):
    r = anon.post("/api/auth/login", content=b"username=ravi&password=x",
                  headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 422


@pytest.mark.parametrize("username, password", [("", ""), ("", PASSWORD), ("ravi", ""), ("   ", PASSWORD),
                                                ("रवि", PASSWORD), ("ravi'; drop table users; --", PASSWORD)])
def test_empty_or_odd_login_fields_are_refused_without_error(anon, username, password):
    add_user("ravi", "floor")
    r = login(anon, username, password)
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Wrong user name or password."
    assert len(db_rows(User)) == 1  # still there


def test_user_name_with_spaces_around_it_logs_in(anon):
    add_user("ravi", "floor")
    assert login(anon, "  Ravi ", PASSWORD).status_code == 200
    assert login(fresh_browser(), "ravi", " " + PASSWORD).status_code == 401  # passwords are never trimmed


def test_very_long_browser_name_is_cut_not_an_error(anon):
    add_user("ravi", "floor")
    r = anon.post("/api/auth/login", json={"username": "ravi", "password": PASSWORD}, headers={"User-Agent": "X" * 2000})
    assert r.status_code == 200
    assert len(db_rows(UserSession)[0].user_agent) == 255


# ---------- the wrong-password limit ----------

def test_wrong_tries_for_an_unknown_user_name_still_count(anon):
    """Someone guessing a name before it exists (or a mistyped name) is locked the same way."""
    for _ in range(auth.LOCK_AFTER):
        assert login(anon, "ghost", "wrong-password-1").status_code == 401
    assert failures_recorded("ghost") == auth.LOCK_AFTER
    add_user("ghost", "floor")
    assert login(anon, "ghost", PASSWORD).status_code == 429


def test_lock_ignores_capitals_in_the_user_name(anon):
    add_user("ravi", "floor")
    for name in ("RAVI", "Ravi", " ravi", "rAvI", "ravi "):
        assert login(anon, name, "wrong-password-1").status_code == 401
    assert login(anon, "ravi", PASSWORD).status_code == 429


def test_locked_tries_are_not_recorded_and_do_not_extend_the_lock(anon):
    add_user("ravi", "floor")
    for _ in range(auth.LOCK_AFTER):
        login(anon, "ravi", "wrong-password-1")
    for _ in range(3):
        assert login(anon, "ravi", "wrong-password-1").status_code == 429
    assert failures_recorded("ravi") == auth.LOCK_AFTER


def test_lock_is_per_address_so_a_stranger_cannot_lock_someone_out(anon):
    add_user("ravi", "floor")
    stranger = browser_at("203.0.113.9")
    for _ in range(auth.LOCK_AFTER):
        assert login(stranger, "ravi", "wrong-password-1").status_code == 401
    assert login(stranger, "ravi", PASSWORD).status_code == 429
    assert login(browser_at("198.51.100.20"), "ravi", PASSWORD).status_code == 200  # Ravi's own phone


def test_address_lock_covers_every_user_name(anon):
    add_user("ravi", "floor")
    attacker = browser_at("203.0.113.9")
    for i in range(auth.IP_LOCK_AFTER):
        assert login(attacker, f"guess{i}", "wrong-password-1").status_code == 401
    r = login(attacker, "ravi", PASSWORD)
    assert r.status_code == 429 and "network" in r.json()["detail"]
    assert login(browser_at("198.51.100.20"), "ravi", PASSWORD).status_code == 200


def test_guessing_one_name_from_many_addresses_locks_that_name(anon):
    add_user("ravi", "floor")
    now = utcnow()
    db = database.write_session()
    try:
        for i in range(auth.NAME_LOCK_AFTER):  # 4 tries from each of many addresses: under the per-address limit
            auth.record_attempt(db, "ravi", f"10.0.{i // 4}.1", False, now - timedelta(minutes=1))
        db.commit()
    finally:
        db.close()
    r = login(browser_at("198.51.100.20"), "ravi", PASSWORD)
    assert r.status_code == 429 and "user name" in r.json()["detail"]
    assert login(browser_at("198.51.100.20"), "other", "wrong-password-1").status_code == 401  # other names fine


def test_owner_reset_clears_the_lock(client):
    uid = new_user(client).json()["id"]
    for _ in range(auth.LOCK_AFTER):
        login(fresh_browser(), "ravi", "wrong-password-1")
    assert login(fresh_browser(), "ravi", "temporary-pass-1").status_code == 429
    assert client.post(f"/api/users/{uid}/password", json={"password": "reset-pass-123"}).status_code == 200
    assert login(fresh_browser(), "ravi", "reset-pass-123").status_code == 200


def test_switched_off_user_logging_in_counts_as_a_wrong_try(client):
    """It gets the wrong-password answer, and is counted like one (no way to probe which logins are off)."""
    add_user("ravi", "floor")
    client.put(f"/api/users/{user_id('ravi')}", json={"full_name": "Ravi", "role": "floor", "is_active": False})
    for _ in range(auth.LOCK_AFTER):
        assert login(fresh_browser(), "ravi", PASSWORD).status_code == 401
    assert login(fresh_browser(), "ravi", PASSWORD).status_code == 429
    assert not any(a.success for a in db_rows(LoginAttempt) if a.username_key == "ravi")


def test_create_owner_reset_clears_lock_switches_on_and_promotes(anon, monkeypatch):
    from app import create_owner
    from app.config import settings

    monkeypatch.setattr(settings, "database_url", database.state.url)
    monkeypatch.setattr(database, "configure", lambda url: None)
    add_user("ravi", "floor")
    run_sql(update(User).where(User.username_key == "ravi").values(is_active=False))
    for _ in range(auth.LOCK_AFTER):
        login(anon, "ravi", "wrong-password-1")
    monkeypatch.setenv("OWNER_PASSWORD", "ravi-owner-pass-1")
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")  # a typo in the name must not make someone owner
    with pytest.raises(SystemExit, match="Nothing changed"):
        create_owner.main(["--username", "RAVI", "--reset"])
    assert failures_recorded("ravi") == auth.LOCK_AFTER
    assert create_owner.main(["--username", "RAVI", "--reset", "--yes"]) == 0
    assert failures_recorded("ravi") == 0
    me = log_in(fresh_browser(), "ravi", "ravi-owner-pass-1").get("/api/auth/me").json()
    assert me["role"] == "owner" and me["is_active"] is True and me["must_change_password"] is False


# ---------- sessions ----------

def test_a_session_used_within_14_days_stays_alive(client):
    run_sql(update(UserSession).values(last_seen_at=utcnow() - timedelta(days=13), created_at=utcnow() - timedelta(days=20)))
    assert client.get("/api/parts").status_code == 200
    seen = auth.aware(db_rows(UserSession)[0].last_seen_at)
    assert utcnow() - seen < timedelta(minutes=1)  # the use was recorded, so the idle clock restarted


def test_expired_sessions_of_others_are_deleted_at_login(client):
    add_user("ravi", "floor")
    client_as("ravi")
    run_sql(update(UserSession).values(last_seen_at=utcnow() - timedelta(days=15)))
    assert len(db_rows(UserSession)) == 2
    client_as("owner")
    sessions = db_rows(UserSession)
    assert len(sessions) == 1 and sessions[0].user_id == user_id("owner")


def test_session_cookie_has_no_value_left_after_logout(client):
    r = client.post("/api/auth/logout")
    assert auth.COOKIE_NAME in r.headers.get("set-cookie", "")
    assert db_rows(UserSession) == []


# ---------- the guard can't be stepped around ----------

@pytest.mark.parametrize("path", ["/api/parts/", "/api//parts", "//api/parts", "/API/parts", "/api/Parts",
                                  "/api/auth/login/../../parts", "/api/auth/me/", "/api/users/", "/api/parts?x=1",
                                  "/api/%70arts", "/api/parts%2F"])
def test_odd_paths_never_return_data_without_a_login(anon, path):
    add_user("ravi", "floor")
    r = anon.get(path, follow_redirects=True)
    assert r.status_code in (401, 404, 405, 307, 308), (path, r.status_code, r.text[:200])
    if r.status_code != 401:
        assert not r.headers.get("content-type", "").startswith("application/json") or "detail" in r.json()


def test_users_are_never_deleted(client):
    add_user("ravi", "floor")
    r = client.delete(f"/api/users/{user_id('ravi')}")
    assert r.status_code == 405
    assert "ravi" in [u["username"] for u in client.get("/api/users").json()]


def test_unknown_user_id_is_404(client):
    assert client.put("/api/users/9999", json={"full_name": "X", "role": "floor", "is_active": True}).status_code == 404
    assert client.post("/api/users/9999/password", json={"password": "another-pass-1"}).status_code == 404


def test_unknown_role_is_refused(client):
    r = client.post("/api/users", json={"username": "ravi", "full_name": "Ravi", "role": "admin",
                                        "password": "temporary-pass-1"})
    assert r.status_code == 422
    add_user("ravi", "floor")
    r = client.put(f"/api/users/{user_id('ravi')}", json={"full_name": "Ravi", "role": "superuser", "is_active": True})
    assert r.status_code == 422


# ---------- security headers ----------

def test_security_headers_on_every_kind_of_response(client, monkeypatch):
    from app.config import settings

    responses = {
        "api 200": client.get("/api/parts"),
        "guard 401": fresh_browser().get("/api/parts"),
        "blocked 403": TestClient(app).post("/api/parts", json={}),
        "app error 409": client.put(f"/api/users/{user_id('owner')}",
                                    json={"full_name": "Owner", "role": "owner", "is_active": False}),
        "validation 422": client.post("/api/auth/login", json={}),
        "page": client.get("/"),
        "health": client.get("/api/health"),
    }
    for name, r in responses.items():
        assert r.headers.get("x-frame-options") == "DENY", name
        assert r.headers.get("x-content-type-options") == "nosniff", name
        assert r.headers.get("referrer-policy") == "same-origin", name
        assert "strict-transport-security" not in r.headers, name  # plain http on the Mac
    assert responses["api 200"].headers["cache-control"] == "no-store"
    assert responses["guard 401"].headers["cache-control"] == "no-store"

    monkeypatch.setattr(settings, "cookie_secure", True)
    assert "max-age=" in fresh_browser().get("/api/health").headers.get("strict-transport-security", "")
    add_user("ravi", "floor")
    r = login(fresh_browser(), "ravi", PASSWORD)
    assert "secure" in r.headers["set-cookie"].lower()


# ---------- tries at the same moment (PostgreSQL locks) ----------

@needs_postgresql
def test_wrong_passwords_sent_at_once_cannot_slip_past_the_limit(anon):
    add_user("ravi", "floor")
    results, start = [], threading.Barrier(12)

    def attempt():
        db = database.write_session()
        try:
            start.wait()
            auth.authenticate(db, "ravi", "wrong-password-1", "203.0.113.9", "test")
        except (auth.LoginFailed, auth.TooManyTries) as exc:
            results.append(type(exc).__name__)
        finally:
            db.close()

    threads = [threading.Thread(target=attempt) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert sorted(results) == ["LoginFailed"] * auth.LOCK_AFTER + ["TooManyTries"] * (12 - auth.LOCK_AFTER)
    assert failures_recorded("ravi") == auth.LOCK_AFTER


@needs_postgresql
def test_two_owners_cannot_remove_each_other_at_the_same_moment(client):
    from app.services import users
    from app.services.common import Conflict

    add_user("partner", "owner")
    a, b = user_id("owner"), user_id("partner")
    first = database.write_session()
    outcome = {}

    def second_owner():
        db = database.write_session()
        try:
            users.update_user(db, users.get_user(db, a), full_name="Owner", role="accounts", is_active=True,
                              acting_user_id=b)
            db.commit()
            outcome["second"] = "saved"
        except Conflict as exc:
            outcome["second"] = exc.message
        finally:
            db.close()

    try:
        users.update_user(first, users.get_user(first, b), full_name="Partner", role="accounts", is_active=True,
                          acting_user_id=a)  # flushed, not yet committed
        t = threading.Thread(target=second_owner)
        t.start()
        t.join(1.0)
        assert t.is_alive(), "the second change should wait for the first"
        first.commit()
        t.join(30)
    finally:
        first.close()
    assert "at least one active owner" in outcome["second"]
    owners = [u for u in db_rows(User) if u.role == "owner" and u.is_active]
    assert [u.id for u in owners] == [a]


# ---------- second review: known browsers, IPv6, load ----------

def _record_failures(username, addresses, minutes_ago=1):
    db = database.write_session()
    try:
        for ip in addresses:
            auth.record_attempt(db, username, ip, False, utcnow() - timedelta(minutes=minutes_ago))
        db.commit()
    finally:
        db.close()


def test_a_browser_that_logged_in_before_gets_past_the_name_wide_lock(anon):
    add_user("ravi", "floor")
    phone = browser_at("198.51.100.7")
    first = login(phone, "ravi", PASSWORD)
    assert first.status_code == 200
    device_cookie = [c for c in first.headers.get_list("set-cookie") if c.startswith(auth.DEVICE_COOKIE + "=")]
    assert device_cookie and "httponly" in device_cookie[0].lower()
    # afterwards someone guesses from many addresses (4 each, under the per-address limit)
    _record_failures("ravi", [f"10.0.{i // 4}.1" for i in range(auth.NAME_LOCK_AFTER)], minutes_ago=0)
    assert login(browser_at("198.51.100.20"), "ravi", PASSWORD).status_code == 429  # an unknown browser waits
    phone_elsewhere = TestClient(app, headers=HEADERS, client=("203.0.113.9", 50000),
                                 cookies={auth.DEVICE_COOKIE: phone.cookies.get(auth.DEVICE_COOKIE)})
    assert login(phone_elsewhere, "ravi", PASSWORD).status_code == 200  # Ravi's own phone, even on another network


def test_a_known_browser_is_forgotten_after_30_days(anon):
    add_user("ravi", "floor")
    phone = browser_at("198.51.100.7")
    assert login(phone, "ravi", PASSWORD).status_code == 200
    run_sql(update(LoginAttempt).where(LoginAttempt.success.is_(True)).values(at=utcnow() - timedelta(days=31)))
    _record_failures("ravi", [f"10.0.{i // 4}.1" for i in range(auth.NAME_LOCK_AFTER)])
    assert login(phone, "ravi", PASSWORD).status_code == 429


def test_ipv6_addresses_count_per_64_network(anon):
    add_user("ravi", "floor")
    for i in range(auth.LOCK_AFTER):
        assert login(browser_at(f"2001:db8:0:1::{i + 1}"), "ravi", "wrong-password-1").status_code == 401
    assert login(browser_at("2001:db8:0:1::99"), "ravi", PASSWORD).status_code == 429  # same /64: same "address"
    assert login(browser_at("2001:db8:0:2::1"), "ravi", PASSWORD).status_code == 200  # another /64


@pytest.mark.parametrize("ip, key", [
    ("203.0.113.5", "203.0.113.5"),
    ("2001:db8:0:1:aaaa:bbbb:cccc:dddd", "2001:db8:0:1::/64"),
    ("::ffff:203.0.113.5", "203.0.113.5"),
    ("testclient", "testclient"),
    ("", ""),
])
def test_address_key(ip, key):
    assert auth.address_key(ip) == key


def test_a_flood_of_logins_gets_a_busy_answer_not_a_stuck_server(anon, monkeypatch):
    import threading as _threading

    add_user("ravi", "floor")
    monkeypatch.setattr(auth, "LOGIN_SLOTS", _threading.BoundedSemaphore(1))
    monkeypatch.setattr(auth, "LOGIN_WAIT_SECONDS", 0.05)
    auth.LOGIN_SLOTS.acquire()  # every slot taken by other logins
    try:
        r = login(anon, "ravi", PASSWORD)
        assert r.status_code == 429 and "busy" in r.json()["detail"]
    finally:
        auth.LOGIN_SLOTS.release()
    assert login(anon, "ravi", PASSWORD).status_code == 200


def test_no_free_database_connection_gives_the_plain_message(client, monkeypatch):
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    def busy():
        raise PoolTimeout("QueuePool limit of size 5 overflow 10 reached")

    monkeypatch.setattr(database.state, "write_session", busy)
    r = client.get("/api/parts")
    assert r.status_code == 503 and "database is not available" in r.json()["detail"]
    assert r.headers["x-frame-options"] == "DENY"


def test_a_copied_device_cookie_gets_only_a_few_tries(anon):
    """Third review: a known browser's cookie copied off a shared PC must not lift the name-wide lock for good."""
    add_user("ravi", "floor")
    shared_pc = browser_at("198.51.100.7")
    assert login(shared_pc, "ravi", PASSWORD).status_code == 200
    cookie = shared_pc.cookies.get(auth.DEVICE_COOKIE)
    _record_failures("ravi", [f"10.0.{i // 4}.1" for i in range(auth.NAME_LOCK_AFTER)], minutes_ago=0)
    for i in range(auth.LOCK_AFTER):  # the thief guesses from a new address each time
        thief = TestClient(app, headers=HEADERS, client=(f"203.0.113.{i + 1}", 50000), cookies={auth.DEVICE_COOKIE: cookie})
        assert login(thief, "ravi", "wrong-password-1").status_code == 401
    thief = TestClient(app, headers=HEADERS, client=("203.0.113.200", 50000), cookies={auth.DEVICE_COOKIE: cookie})
    assert login(thief, "ravi", PASSWORD).status_code == 429


def test_start_script_reads_the_proxy_address_like_the_app(tmp_path):
    import subprocess
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / "start.sh"
    start = 'if [ -z "${FORWARDED_ALLOW_IPS:-}" ]'
    block = start + script.read_text().split(start, 1)[1].split("\nfi\n", 1)[0] + "\nfi\n"
    for line in ('FORWARDED_ALLOW_IPS="10.0.0.5"', "FORWARDED_ALLOW_IPS='10.0.0.5'", "FORWARDED_ALLOW_IPS = 10.0.0.5 ",
                 'FORWARDED_ALLOW_IPS="10.0.0.5"\r'):
        (tmp_path / ".env").write_bytes(f"COMPANY_NAME=X\r\n{line}\n".encode())
        out = subprocess.run(["sh", "-c", "unset FORWARDED_ALLOW_IPS\n" + block + 'printf "[%s]" "$FORWARDED_ALLOW_IPS"'],
                             cwd=tmp_path, capture_output=True, text=True, check=True).stdout
        assert out == "[10.0.0.5]", (line, out)
