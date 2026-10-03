"""Run Alembic migrations from Python (the app does this on every start)."""
from __future__ import annotations

from alembic import command
from alembic.config import Config

from .config import BASE_DIR


def alembic_config(url: str) -> Config:
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    cfg.attributes["skip_logging"] = True
    return cfg


def upgrade(url: str) -> None:
    command.upgrade(alembic_config(url), "head")
