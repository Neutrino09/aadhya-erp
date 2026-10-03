"""People who log in: add, change, switch off, reset passwords.

Rules: user names are unique (ignoring capitals); there is always at least one active owner;
nobody can switch off their own login; a user is never deleted, only switched off, so the
audit trail always knows who did what.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth
from ..models import OWNER, ROLES, User, utcnow
from .common import Conflict, Invalid, NotFound

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,39}$")

ROLE_LABELS = {
    "owner": "Owner",
    "floor": "Floor",
    "accounts": "Accounts",
    "viewer": "Viewer",
}


def clean_username(value: str) -> str:
    value = (value or "").strip()
    if not USERNAME_RE.match(value):
        raise Invalid("The user name must be 3 to 40 letters or numbers (. _ - allowed, no spaces).")
    return value


def clean_full_name(value: str) -> str:
    value = re.sub(r"\s+", " ", value or "").strip()
    if not value:
        raise Invalid("Full name is required.")
    if len(value) > 120:
        raise Invalid("Full name is too long (max 120 characters).")
    return value


def check_role(role: str) -> str:
    if role not in ROLES:
        raise Invalid("Choose a role: Owner, Floor, Accounts or Viewer.")
    return role


def check_password(password: str, username: str) -> str:
    problem = auth.password_problem(password, username)
    if problem:
        raise Invalid(problem)
    return password


def get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    return user


def list_users(db: Session) -> list[User]:
    return list(db.execute(select(User).order_by(User.is_active.desc(), User.username_key)).scalars())


def _other_active_owners(db: Session, user_id: int) -> int:
    """Counted with the owners' rows locked (PostgreSQL), so two owners can't remove each other at the same moment."""
    owners = db.execute(
        select(User.id).where(User.role == OWNER, User.is_active.is_(True)).order_by(User.id).with_for_update()
    ).scalars().all()
    return sum(1 for owner_id in owners if owner_id != user_id)


def create_user(db: Session, *, username: str, full_name: str, role: str, password: str, must_change: bool = True) -> User:
    """A new login. The owner gives a temporary password; the person chooses their own at first login."""
    username = clean_username(username)
    key = username.lower()
    if db.execute(select(User.id).where(User.username_key == key)).first():
        raise Conflict(f"The user name '{username}' is already used.")
    user = User(
        username=username,
        username_key=key,
        full_name=clean_full_name(full_name),
        role=check_role(role),
        password_hash=auth.hash_password(check_password(password, username)),
        is_active=True,
        must_change_password=must_change,
    )
    db.add(user)
    db.flush()
    return user


def update_user(db: Session, user: User, *, full_name: str, role: str, is_active: bool, acting_user_id: int) -> User:
    role = check_role(role)
    if user.id == acting_user_id and not is_active:
        raise Conflict("You can't switch off your own login.")
    stops_being_owner = user.role == OWNER and user.is_active and (role != OWNER or not is_active)
    if stops_being_owner and _other_active_owners(db, user.id) == 0:
        raise Conflict("There must always be at least one active owner. Make someone else an owner first.")
    user.full_name = clean_full_name(full_name)
    user.role = role
    if user.is_active and not is_active:
        auth.end_all_sessions(db, user.id)  # logged out everywhere at once
    user.is_active = is_active
    user.updated_at = utcnow()
    db.flush()
    return user


def reset_password(db: Session, user: User, password: str) -> User:
    """The owner sets a temporary password; the person must choose a new one at next login."""
    user.password_hash = auth.hash_password(check_password(password, user.username))
    user.must_change_password = True
    user.updated_at = utcnow()
    auth.end_all_sessions(db, user.id)
    auth.clear_attempts(db, user.username_key)  # a fresh start after a lock-out
    db.flush()
    return user


def change_own_password(db: Session, user: User, *, current: str, new: str, ip: str, keep_token: str | None) -> User:
    """A person changes their own password. Other logged-in browsers of theirs are logged out."""
    now = utcnow()
    auth.serialize_logins(db, user.username_key)
    auth.check_not_locked(db, user.username_key, ip, now)
    if not auth.verify_password(current, user.password_hash):
        auth.record_attempt(db, user.username_key, ip, False, now)
        db.commit()
        raise Invalid("Your current password is wrong.")
    if new == current:
        raise Invalid("Choose a password different from the current one.")
    user.password_hash = auth.hash_password(check_password(new, user.username))
    user.must_change_password = False
    user.updated_at = now
    auth.end_all_sessions(db, user.id, keep_token=keep_token)
    db.flush()
    return user


def user_out(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "role": user.role,
        "role_label": ROLE_LABELS[user.role],
        "is_active": user.is_active,
        "must_change_password": user.must_change_password,
        "last_login_at": auth.aware(user.last_login_at).isoformat() if user.last_login_at else None,
        "created_at": auth.aware(user.created_at).isoformat(),
    }
