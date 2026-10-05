"""Runtime settings, read from environment variables or a .env file (see .env.example)."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"


def _load_env_file(path: Path) -> None:
    """Read KEY=VALUE lines from .env. Real environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("AADHYA_DATA_DIR") or str(BASE_DIR / "data"))

NOT_CONFIGURED = (
    "The database is not set up yet: DATABASE_URL is empty.\n"
    "  First start:  run start.bat (Windows) or ./start.sh. It sets up PostgreSQL for you.\n"
    "  By hand:      python -m app.setup_db\n"
    "  Quick test:   DATABASE_URL=sqlite:///data/aadhya.db (SQLite, for trying things out only)"
)


def normalise_database_url(url: str) -> str:
    """Accept the URL forms people copy from PostgreSQL tools and use the psycopg 3 driver for them."""
    url = (url or "").strip()
    for prefix in ("postgresql://", "postgres://"):
        if url.lower().startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _bool(name: str, default: bool) -> bool:
    value = (os.getenv(name) or "").strip().lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    value = (os.getenv(name) or "").strip()
    try:
        return int(value) if value else default
    except ValueError:
        raise SystemExit(f"{name} in .env must be a whole number, not '{value}'.") from None


class Settings:
    def __init__(self) -> None:
        # PostgreSQL, e.g. postgresql+psycopg://aadhya:password@127.0.0.1:5432/aadhya
        # (start.bat / start.sh / python -m app.setup_db create the database and write this line to .env).
        # Empty = not set up yet; the app then refuses to start instead of quietly using another database.
        self.database_url: str = normalise_database_url(os.getenv("DATABASE_URL", ""))
        # Online only: the owner login, for upgrading the database and restoring backups (app/db_roles.py).
        # Empty (the Mac): DATABASE_URL does everything, as before.
        self.migration_database_url: str = normalise_database_url(os.getenv("MIGRATION_DATABASE_URL", ""))
        # Load the T2 hatrack starter data the first time the database is empty.
        self.auto_seed: bool = _bool("AUTO_SEED", True)
        self.company_name: str = os.getenv("COMPANY_NAME") or "Aadhya"
        # Logins (each person has their own; see app/auth.py). A login lasts this many days without use,
        # and at most SESSION_MAX_DAYS in all.
        self.session_idle_days: int = _int("SESSION_IDLE_DAYS", 14)
        self.session_max_days: int = _int("SESSION_MAX_DAYS", 30)
        # Send the login cookie only over HTTPS. Must be true online; false on the Mac (plain http://localhost).
        self.cookie_secure: bool = _bool("COOKIE_SECURE", False)

    def require_database_url(self) -> str:
        if not self.database_url:
            raise SystemExit(NOT_CONFIGURED)
        return self.database_url


settings = Settings()
