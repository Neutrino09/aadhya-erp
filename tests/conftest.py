"""Test fixtures.

By default every test gets a fresh SQLite file. To run the same tests against
PostgreSQL, point TEST_DATABASE_URL at an empty test database, e.g.

    TEST_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/aadhya_test pytest

Its public schema is wiped before each test, so never use a real database.
"""
import os
import warnings

import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app import database  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402

HEADERS = {"X-Requested-With": "aadhya-erp"}
PASSWORD = "test-password-123"
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "")


def _fresh_database_url(tmp_path) -> str:
    if not TEST_DATABASE_URL:
        return f"sqlite:///{tmp_path / 'test.db'}"
    if database.state.engine is not None:
        database.state.engine.dispose()  # release pooled connections before dropping tables
    engine = create_engine(TEST_DATABASE_URL)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    return TEST_DATABASE_URL


def _client(tmp_path, seed: bool):
    database.configure(_fresh_database_url(tmp_path))
    settings.auto_seed = seed
    settings.cookie_secure = False  # the test client talks plain http
    return TestClient(app, headers=HEADERS)


def add_user(username: str, role: str, password: str = PASSWORD, must_change: bool = False) -> None:
    """A login straight in the database (the app must have started, so the tables exist)."""
    from app.services import users

    db = database.write_session()
    try:
        users.create_user(db, username=username, full_name=username.title(), role=role, password=password,
                          must_change=must_change)
        db.commit()
    finally:
        db.close()


def log_in(c: TestClient, username: str, password: str = PASSWORD) -> TestClient:
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return c


def client_as(username: str, password: str = PASSWORD) -> TestClient:
    """Another browser, logged in as someone else (the app is already running)."""
    return log_in(TestClient(app, headers=HEADERS), username, password)


@pytest.fixture
def client(tmp_path):
    """App with the T2 starter data loaded, logged in as the owner."""
    with _client(tmp_path, True) as c:
        add_user("owner", "owner")
        yield log_in(c, "owner")


@pytest.fixture
def empty_client(tmp_path):
    """App with an empty database, logged in as the owner."""
    with _client(tmp_path, False) as c:
        add_user("owner", "owner")
        yield log_in(c, "owner")


@pytest.fixture
def anon(tmp_path):
    """App with an empty database and nobody logged in yet (no users either)."""
    with _client(tmp_path, False) as c:
        yield c


@pytest.fixture
def make_part(empty_client):
    def _make(part_no, name=None, unit="Nos", category="Hardware"):
        r = empty_client.post(
            "/api/parts", json={"part_no": part_no, "part_name": name or part_no, "unit": unit, "category": category}
        )
        assert r.status_code == 201, r.text
        return r.json()

    return _make
