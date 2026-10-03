"""Logging in and out, your own password, and (owner only) managing users."""
from __future__ import annotations

import logging
import secrets

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from .. import auth, database
from .. import audit as trail
from ..audit import Audit, auditor
from ..config import settings
from ..database import get_db, get_write_db
from ..permissions import CurrentUser, current_user, require_owner
from ..schemas import LoginIn, PasswordChangeIn, PasswordResetIn, UserIn, UserUpdate
from ..services import users

log = logging.getLogger("aadhya")

router = APIRouter(prefix="/api/auth", tags=["Login"])
users_router = APIRouter(prefix="/api/users", tags=["Users"])


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=settings.session_max_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    # The slot comes before the database connection: a flood of logins waits here (or is told the
    # server is busy) instead of holding connections that everyone else's screens need.
    device = request.cookies.get(auth.DEVICE_COOKIE) or secrets.token_urlsafe(32)
    with auth.login_slot():
        db = database.write_session()
        try:
            user, token = auth.authenticate(
                db, body.username, body.password, client_ip(request), request.headers.get("user-agent", ""), device
            )
            trail.write(db, action="login.in", summary=f"{user.full_name} logged in", user_id=user.id,
                        username=user.username, role=user.role, ip=client_ip(request), entity_id=user.id,
                        details={"browser": request.headers.get("user-agent", "")[:200]})
            db.commit()
            out = users.user_out(user)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    if settings.cookie_secure and request.url.scheme != "https":
        log.warning("COOKIE_SECURE=true but this login came over plain http: the browser will not keep the login. "
                    "Use the https:// address, or check the proxy headers (FORWARDED_ALLOW_IPS).")
    _set_cookie(response, token)
    response.set_cookie(auth.DEVICE_COOKIE, device, max_age=365 * 86400, httponly=True,
                        secure=settings.cookie_secure, samesite="lax", path="/")
    return out


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_write_db)):
    found = auth.session_user(db, request.cookies.get(auth.COOKIE_NAME))  # logout is open to all: find who it is
    auth.end_session(db, request.cookies.get(auth.COOKIE_NAME))
    if found:
        _sess, user = found
        trail.write(db, action="login.out", summary=f"{user.full_name} logged out", user_id=user.id,
                    username=user.username, role=user.role, ip=client_ip(request), entity_id=user.id)
    db.commit()
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    return users.user_out(users.get_user(db, user.id))


@router.post("/password")
def change_password(
    body: PasswordChangeIn, request: Request, me: CurrentUser = Depends(current_user),
    audit: Audit = Depends(auditor), db: Session = Depends(get_write_db),
):
    user = users.change_own_password(
        db, users.get_user(db, me.id), current=body.current_password, new=body.new_password,
        ip=client_ip(request), keep_token=me.token,
    )
    audit.log(db, "login.password", f"{user.full_name} changed their own password", entity_id=user.id)
    db.commit()
    return users.user_out(user)


# ---------- owner: users ----------

@users_router.get("")
def list_users(_owner: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    return [users.user_out(u) for u in users.list_users(db)]


@users_router.post("", status_code=201)
def create_user(
    body: UserIn, _owner: CurrentUser = Depends(require_owner), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    user = users.create_user(db, username=body.username, full_name=body.full_name, role=body.role, password=body.password)
    audit.log(db, "user.create", f"Added user {user.username} ({user.full_name}) as {users.ROLE_LABELS[user.role]}",
              entity_id=user.id, details={"username": user.username, "full_name": user.full_name, "role": user.role})
    db.commit()
    return users.user_out(user)


@users_router.put("/{user_id}")
def update_user(
    user_id: int, body: UserUpdate, owner: CurrentUser = Depends(require_owner), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    target = users.get_user(db, user_id)
    before = trail.snapshot(target, ("full_name", "role", "is_active"))
    user = users.update_user(
        db, target, full_name=body.full_name, role=body.role, is_active=body.is_active, acting_user_id=owner.id,
    )
    diff = trail.changed(before, user)
    audit.log(db, "user.update", f"User {user.username}: "
              f"{trail.changed_text(diff, {'full_name': 'Full name', 'role': 'Role', 'is_active': 'Login on'})}",
              entity_id=user.id, details={"changed": diff})
    db.commit()
    return users.user_out(user)


@users_router.post("/{user_id}/password")
def reset_password(
    user_id: int, body: PasswordResetIn, _owner: CurrentUser = Depends(require_owner), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    user = users.reset_password(db, users.get_user(db, user_id), body.password)
    audit.log(db, "user.reset", f"Reset the password of {user.username} ({user.full_name}); logged out everywhere",
              entity_id=user.id)
    db.commit()
    return users.user_out(user)
