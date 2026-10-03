"""Who is asking. The request guard in main.py puts the logged-in person on request.state.user;
routes ask for it with Depends(current_user) or a role check such as Depends(require_owner)."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from .models import OWNER
from .services.common import AppError


class LoginRequired(AppError):
    status_code = 401

    def __init__(self) -> None:
        super().__init__("Please log in.", data={"login_required": True})


class NotAllowed(AppError):
    status_code = 403


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    full_name: str
    role: str
    must_change_password: bool
    token: str


def current_user(request: Request) -> CurrentUser:
    user = getattr(request.state, "user", None)
    if user is None:
        raise LoginRequired()
    return user


def require_owner(request: Request) -> CurrentUser:
    user = current_user(request)
    if user.role != OWNER:
        raise NotAllowed("Only the owner can do this.")
    return user
