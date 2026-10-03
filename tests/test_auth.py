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
    assert off.status_code == 401 and "switched off" in off.json()["detail"]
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
    with pytest.raises(SystemExit, match="no owner"):
        create_owner.main(["--username", "nobody", "--reset"])
