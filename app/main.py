"""Aadhya ERP web application (FastAPI).

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import json
import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from . import __version__, auth, database, db_roles, migrate, seed
from .config import WEB_DIR, settings
from .models import OWNER
from .permissions import NOT_ALLOWED, SAFE_DOWNLOADS, CurrentUser, hide_money_and_customers, sees_money
from .routers import audit as audit_routes
from .routers import auth as auth_routes
from .routers import inventory, items, meta, parties, parts, production, reorder, sales, sets
from .schemas import FIELD_LABELS
from .audit import indian
from .services.common import AppError

log = logging.getLogger("aadhya")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if database.state.engine is None:
        database.configure(settings.require_database_url())
    owner_url = settings.migration_database_url
    if owner_url and settings.cookie_secure and db_roles.separate_logins(owner_url, database.state.url):
        # Online, the owner login belongs only in the upgrade step (pre-deploy job), never in the running app:
        # whoever held the app process could otherwise switch the audit trail's guard off.
        raise database.DatabaseUnavailable(
            "MIGRATION_DATABASE_URL is set for the running app. Online it belongs only in the upgrade step "
            "(python -m app.prepare_db, the pre-deploy job). Remove it from the web service's settings and deploy again."
        )
    try:
        if owner_url:  # the owner login is here (the Mac or a test): upgrade with it, then set the app's rights
            db_roles.prepare(owner_url, database.state.url)
        else:  # one login (the Mac), or online where a separate step already upgraded (app/db_roles.py)
            migrate.upgrade(database.state.url)
    except OperationalError as exc:  # server off, wrong password, missing database: say so in plain words
        raise database.DatabaseUnavailable(database.explain(database.state.url, exc)) from None
    except db_roles.RoleProblem as problem:
        raise database.DatabaseUnavailable(str(problem)) from None
    except ProgrammingError as exc:
        if "permission denied" in str(exc).lower() or "must be owner" in str(exc).lower():
            if owner_url:  # the owner login itself can't create tables
                raise database.DatabaseUnavailable(
                    "The owner login in MIGRATION_DATABASE_URL isn't allowed to create tables. As the database "
                    "administrator run once: GRANT USAGE, CREATE ON SCHEMA public TO <owner login>;"
                ) from None
            raise database.DatabaseUnavailable(
                "The database needs an upgrade, and the app's own login isn't allowed to do it. "
                "Run the upgrade step with the owner login first: python -m app.prepare_db"
            ) from None
        raise
    if not settings.cookie_secure:
        log.warning("COOKIE_SECURE is false: fine on the Mac, but set COOKIE_SECURE=true once the app is online with HTTPS.")
    if settings.auto_seed:
        seeded = seed.seed_if_empty()
        if seeded:
            log.info("Loaded starter data: %s", seeded)
    _warn_about_clashing_columns()
    yield


def _warn_about_clashing_columns() -> None:
    """A custom column made before its name became a standard one (e.g. "State" on parties, 13 Oct 2026) still works but
    shows twice and is not read by the imports. Say so at start, so it can be renamed under Settings → Columns."""
    try:
        from .models import CustomField
        from .services.fields import ENTITIES, is_standard

        db = database.write_session()
        try:
            clashing = [f"{ENTITIES.get(f.entity, f.entity)}: {f.label}" for f in db.query(CustomField).all()
                        if f.entity in ENTITIES and is_standard(f.entity, f.label)]
        finally:
            db.close()
        if clashing:
            log.warning("These custom columns have the name of a standard column and show twice: %s. "
                        "Rename them under Settings → Columns.", "; ".join(clashing))
    except Exception:  # noqa: BLE001 - a warning must never stop the app from starting
        log.debug("Couldn't check the custom column names", exc_info=True)


# The API description lives under /api/ too, so it needs a login like everything else there.
app = FastAPI(
    title="Aadhya ERP", version=__version__, lifespan=lifespan,
    docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json",
)

CLIENT_HEADER = "aadhya-erp"


# Open without a login. Everything else under /api/ needs one.
PUBLIC_API = {"/api/health", "/api/auth/login", "/api/auth/logout"}
# The API description lists every route: for the owner only.
OWNER_ONLY_API = {"/api/docs", "/api/openapi.json", "/api/docs/oauth2-redirect"}
# What someone with a temporary password may do before choosing their own.
TEMPORARY_PASSWORD_API = {"/api/auth/me", "/api/auth/password", "/api/auth/logout"}


def _lookup(token: str | None) -> CurrentUser | None:
    db = database.state.write_session()
    try:
        found = auth.session_user(db, token)
        if found is None:
            return None
        _sess, user = found
        return CurrentUser(user.id, user.username, user.full_name, user.role, user.must_change_password, token or "")
    finally:
        db.close()


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    is_api = path.startswith("/api/")
    # Changes must come from the app itself (blocks cross-site form posts, login included).
    if is_api and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if request.headers.get("x-requested-with") != CLIENT_HEADER:
            return _with_headers(JSONResponse({"detail": "Request blocked: open the app in the browser and try again."}, 403))
    if is_api and path not in PUBLIC_API:
        try:
            user = await run_in_threadpool(_lookup, request.cookies.get(auth.COOKIE_NAME))
        except (OperationalError, PoolTimeout) as exc:
            return _with_headers(await database_unavailable_handler(request, exc))
        if user is None:
            return _with_headers(JSONResponse({"detail": "Please log in.", "login_required": True}, 401))
        if user.must_change_password and path not in TEMPORARY_PASSWORD_API:
            return _with_headers(JSONResponse(
                {"detail": "Choose a new password before using the app.", "password_change_required": True}, 403
            ))
        if path in OWNER_ONLY_API and user.role != OWNER:
            return _with_headers(JSONResponse({"detail": NOT_ALLOWED}, 403))
        request.state.user = user
    response = await call_next(request)
    user = getattr(request.state, "user", None)
    if user is not None and not sees_money(user):
        if response.headers.get("content-type", "").startswith("application/json"):
            response = await _without_money(response)
        elif response.status_code < 400 and path not in SAFE_DOWNLOADS and response.status_code != 204:
            # fail closed: a new download (Excel, CSV, PDF) is not for Floor or Viewer until it is checked.
            # This runs after the route, so a route that CHANGES data must answer in JSON (see permissions.py).
            return _with_headers(JSONResponse({"detail": NOT_ALLOWED}, 403))
    response.headers["Cache-Control"] = "no-store" if is_api else "no-cache"
    _security_headers(response)
    return response


async def _without_money(response):
    """Floor and Viewer: the same answer without money, sales or customer fields (permissions.py)."""
    body = b"".join([chunk async for chunk in response.body_iterator])
    try:
        data = json.loads(body) if body else None
    except ValueError:
        data = None
    out = JSONResponse(hide_money_and_customers(data), status_code=response.status_code)
    # keep every header as sent (repeated ones such as Set-Cookie too), except the old length
    kept = [(k, v) for k, v in response.raw_headers if k.lower() not in (b"content-length", b"content-type")]
    out.raw_headers = [(k, v) for k, v in out.raw_headers if k.lower() in (b"content-length", b"content-type")] + kept
    return out


def _with_headers(response):
    response.headers["Cache-Control"] = "no-store"
    _security_headers(response)
    return response


def _security_headers(response) -> None:
    """No framing of the app by other sites, no content-type guessing, no app addresses leaked to other sites."""
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if settings.cookie_secure:  # online behind HTTPS: browsers must always use HTTPS for this address
        response.headers["Strict-Transport-Security"] = "max-age=31536000"


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError):
    return JSONResponse({"detail": exc.message, **exc.data}, status_code=exc.status_code)


@app.exception_handler(OperationalError)
@app.exception_handler(PoolTimeout)
async def database_unavailable_handler(_request: Request, exc: Exception):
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


def _n(number: str) -> str:
    """A limit in a message: whole numbers in Indian format (10,00,000), anything else as it is."""
    return indian(number) if number.isdigit() else number


_MESSAGES = [
    (re.compile(r"^Field required$"), "is required"),
    (re.compile(r"^String should have at least 1 character"), "is required"),
    (re.compile(r"^String should have at most (\d+) characters?"), lambda m: f"is too long (max {_n(m[1])} characters)"),
    (re.compile(r"^Input should be greater than 0$"), "must be greater than 0"),
    (re.compile(r"^Input should be greater than or equal to 0$"), "can't be negative"),
    (re.compile(r"^Input should be greater than or equal to (\S+)$"), lambda m: f"can't be less than {_n(m[1])}"),
    (re.compile(r"^Input should be less than or equal to (\S+)$"), lambda m: f"can't be more than {_n(m[1])}"),
    (re.compile(r"^Input should be greater than (\S+)$"), lambda m: f"must be more than {_n(m[1])}"),
    (re.compile(r"^Input should be less than (\S+)$"), lambda m: f"must be less than {_n(m[1])}"),
    (re.compile(r"^List should have at least 1 item.*"), "needs at least one entry"),
    (re.compile(r"^List should have at most (\d+) items?.*"), lambda m: f"can't have more than {_n(m[1])} entries"),
    (re.compile(r"^Input should be a valid number.*"), "must be a number"),
    (re.compile(r"^Input should be a finite number.*"), "must be a number"),  # NaN, Infinity
    (re.compile(r"^Input should be a valid list.*"), "must be a list"),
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
        # the field's own name, not a position in a list ("part_ids", not "0" for part_ids[0])
        loc = [str(p) for p in err.get("loc", []) if p not in ("body", "query", "path") and not isinstance(p, int)]
        field = FIELD_LABELS.get(loc[-1], loc[-1].replace("_", " ").capitalize()) if loc else ""
        message = _friendly(err.get("msg", "Invalid value"))
        errors.append(f"{field} {message}".strip() if field else message)
    return JSONResponse({"detail": errors[0] if errors else "Invalid input", "errors": errors}, status_code=422)


app.include_router(auth_routes.router)
app.include_router(auth_routes.users_router)
app.include_router(audit_routes.router)
for module in (meta, parts, parties, items, inventory, production, sets, sales, reorder):
    app.include_router(module.router)

app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
