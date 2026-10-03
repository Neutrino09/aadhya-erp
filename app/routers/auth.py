"""Logging in and out, your own password, and (owner only) managing users."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from .. import auth
from ..config import settings
from ..database import get_db, get_write_db
from ..permissions import CurrentUser, current_user, require_owner
from ..schemas import LoginIn, PasswordChangeIn, PasswordResetIn, UserIn, UserUpdate
from ..services import users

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
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_write_db)):
    user, token = auth.authenticate(
        db, body.username, body.password, client_ip(request), request.headers.get("user-agent", "")
    )
    _set_cookie(response, token)
    return users.user_out(user)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_write_db)):
    auth.end_session(db, request.cookies.get(auth.COOKIE_NAME))
    db.commit()
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    return users.user_out(users.get_user(db, user.id))


@router.post("/password")
def change_password(
    body: PasswordChangeIn, request: Request, me: CurrentUser = Depends(current_user), db: Session = Depends(get_write_db)
):
    user = users.change_own_password(
        db, users.get_user(db, me.id), current=body.current_password, new=body.new_password,
        ip=client_ip(request), keep_token=me.token,
    )
    db.commit()
    return users.user_out(user)


# ---------- owner: users ----------

@users_router.get("")
def list_users(_owner: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    return [users.user_out(u) for u in users.list_users(db)]


@users_router.post("", status_code=201)
def create_user(body: UserIn, _owner: CurrentUser = Depends(require_owner), db: Session = Depends(get_write_db)):
    user = users.create_user(db, username=body.username, full_name=body.full_name, role=body.role, password=body.password)
    db.commit()
    return users.user_out(user)


@users_router.put("/{user_id}")
def update_user(
    user_id: int, body: UserUpdate, owner: CurrentUser = Depends(require_owner), db: Session = Depends(get_write_db)
):
    user = users.update_user(
        db, users.get_user(db, user_id), full_name=body.full_name, role=body.role, is_active=body.is_active,
        acting_user_id=owner.id,
    )
    db.commit()
    return users.user_out(user)


@users_router.post("/{user_id}/password")
def reset_password(
    user_id: int, body: PasswordResetIn, _owner: CurrentUser = Depends(require_owner), db: Session = Depends(get_write_db)
):
    user = users.reset_password(db, users.get_user(db, user_id), body.password)
    db.commit()
    return users.user_out(user)
