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


class Settings:
    def __init__(self) -> None:
        # PostgreSQL, e.g. postgresql+psycopg://aadhya:password@127.0.0.1:5432/aadhya
        # (start.bat / start.sh / python -m app.setup_db create the database and write this line to .env).
        # Empty = not set up yet; the app then refuses to start instead of quietly using another database.
        self.database_url: str = normalise_database_url(os.getenv("DATABASE_URL", ""))
        # Load the T2 hatrack starter data the first time the database is empty.
        self.auto_seed: bool = _bool("AUTO_SEED", True)
        self.company_name: str = os.getenv("COMPANY_NAME") or "Aadhya"
        # Optional single shared login (HTTP Basic). Leave empty on a trusted office network.
        self.app_username: str = os.getenv("APP_USERNAME", "")
        self.app_password: str = os.getenv("APP_PASSWORD", "")

    def require_database_url(self) -> str:
        if not self.database_url:
            raise SystemExit(NOT_CONFIGURED)
        return self.database_url


settings = Settings()
