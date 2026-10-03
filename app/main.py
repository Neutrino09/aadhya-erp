"""Aadhya ERP web application (FastAPI).

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import base64
import logging
import re
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError

from . import __version__, database, migrate, seed
from .config import WEB_DIR, settings
from .routers import inventory, items, meta, parties, parts, production, sales, sets
from .schemas import FIELD_LABELS
from .services.common import AppError

log = logging.getLogger("aadhya")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if database.state.engine is None:
        database.configure(settings.require_database_url())
    try:
        migrate.upgrade(database.state.url)
    except OperationalError as exc:  # server off, wrong password, missing database: say so in plain words
        raise database.DatabaseUnavailable(database.explain(database.state.url, exc)) from None
    if settings.auto_seed:
        seeded = seed.seed_if_empty()
        if seeded:
            log.info("Loaded starter data: %s", seeded)
    yield


app = FastAPI(title="Aadhya ERP", version=__version__, lifespan=lifespan, docs_url="/api/docs", redoc_url=None)

CLIENT_HEADER = "aadhya-erp"


def _authorized(request: Request) -> bool:
    if not (settings.app_username and settings.app_password):
        return True
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return False
    try:
        user, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return secrets.compare_digest(user, settings.app_username) and secrets.compare_digest(
        password, settings.app_password
    )


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path != "/api/health" and not _authorized(request):
        return Response("Login required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Aadhya ERP"'})
    # Changes must come from the app itself (blocks cross-site form posts).
    if path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if request.headers.get("x-requested-with") != CLIENT_HEADER:
            return JSONResponse({"detail": "Request blocked: open the app in the browser and try again."}, 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else "no-cache"
    return response


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError):
    return JSONResponse({"detail": exc.message, **exc.data}, status_code=exc.status_code)


@app.exception_handler(OperationalError)
async def database_unavailable_handler(_request: Request, exc: OperationalError):
    # PostgreSQL switched off or restarting, a dropped connection, a deadlock: tell the user in plain words
    # (the app window shows the technical reason for whoever runs the computer)
    log.error("Database problem: %s", database.explain(database.state.url, exc))
    return JSONResponse(
        {
            "detail": "The database is not available right now. Nothing was lost, but anything you just tried to save was not saved. "
            "Try again in a minute. If it keeps happening, ask whoever runs the app computer to check that PostgreSQL is running."
        },
        status_code=503,
    )


_MESSAGES = [
    (re.compile(r"^Field required$"), "is required"),
    (re.compile(r"^String should have at least 1 character"), "is required"),
    (re.compile(r"^String should have at most (\d+) characters?"), r"is too long (max \1 characters)"),
    (re.compile(r"^Input should be greater than 0$"), "must be greater than 0"),
    (re.compile(r"^Input should be greater than or equal to 0$"), "can't be negative"),
    (re.compile(r"^Input should be a valid number.*"), "must be a number"),
    (re.compile(r"^Input should be a valid integer.*"), "must be a whole number"),
    (re.compile(r"^Input should be a valid date.*"), "must be a date"),
    (re.compile(r"^Value error, "), ""),
]


def _friendly(msg: str) -> str:
    for pattern, replacement in _MESSAGES:
        if pattern.search(msg):
            return pattern.sub(replacement, msg)
    return msg


@app.exception_handler(RequestValidationError)
async def validation_handler(_request: Request, exc: RequestValidationError):
    errors = []
    for err in exc.errors():
        loc = [str(p) for p in err.get("loc", []) if p not in ("body", "query", "path")]
        field = FIELD_LABELS.get(loc[-1], loc[-1].replace("_", " ").capitalize()) if loc else ""
        message = _friendly(err.get("msg", "Invalid value"))
        errors.append(f"{field} {message}".strip() if field else message)
    return JSONResponse({"detail": errors[0] if errors else "Invalid input", "errors": errors}, status_code=422)


for module in (meta, parts, parties, items, inventory, production, sets, sales):
    app.include_router(module.router)

app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
