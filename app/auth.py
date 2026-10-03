"""Logins: password hashing, sessions and the wrong-password limit.

Passwords are hashed with scrypt (Python's standard library, no extra package). Each hash
carries its own random salt and cost settings, so the settings can be raised later without
breaking old hashes.

A login creates a session: a random token goes to the browser in an HttpOnly cookie and
only its SHA-256 is stored, so a copy of the database can't be used to log in. A session
ends after SESSION_IDLE_DAYS without use, SESSION_MAX_DAYS after login, at logout, or
when the person's password is changed or reset or their login is switched off.

Wrong passwords (kept in the database, so a restart doesn't reset them), within LOCK_MINUTES:
- LOCK_AFTER wrong tries for one user name from one address: that address waits for that name.
  Someone guessing elsewhere can't lock a person out of their own phone or PC this way.
- IP_LOCK_AFTER wrong tries from one address across all names: that address waits.
- NAME_LOCK_AFTER wrong tries for one name from all addresses together: that name waits. This
  stops guessing spread over many addresses. A browser that logged in as that name in the last
  KNOWN_DEVICE_DAYS (it carries a device cookie) is not stopped by this one, so someone with many
  addresses can't keep a person out of their own phone or PC.
IPv6 addresses count per /64 network (one home or one server usually has a whole /64).
A password reset (owner in the app, or `python -m app.create_owner --reset`) clears the count.

Load: a password check costs 32 MB and some CPU. At most LOGIN_SLOTS logins are handled at the
same moment; one more waits up to LOGIN_WAIT_SECONDS and then gets "the server is busy", so a
flood of logins can't use up the database connections everyone else needs.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from .config import settings
from .models import LoginAttempt, User, UserSession, utcnow
from .services.common import AppError

COOKIE_NAME = "aadhya_session"
DEVICE_COOKIE = "aadhya_device"
KNOWN_DEVICE_DAYS = 30

LOCK_AFTER = 5
IP_LOCK_AFTER = 30
NAME_LOCK_AFTER = 50
LOCK_MINUTES = 15
ATTEMPTS_KEPT_DAYS = 7  # wrong tries; good logins are kept KNOWN_DEVICE_DAYS
LOGIN_SLOTS = threading.BoundedSemaphore(4)
LOGIN_WAIT_SECONDS = 2
TOUCH_EVERY = timedelta(minutes=5)  # how often last_seen_at is written (not on every request)

PASSWORD_MIN = 10
PASSWORD_MAX = 128

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 1
_SCRYPT_MAXMEM = 64 * 1024 * 1024
HASH_SLOTS = threading.BoundedSemaphore(4)


class LoginFailed(AppError):
    status_code = 401


class TooManyTries(AppError):
    status_code = 429


class ServerBusy(AppError):
    status_code = 429


# ---------- passwords ----------

def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    with HASH_SLOTS:
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, maxmem=_SCRYPT_MAXMEM, dklen=32
        )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        with HASH_SLOTS:
            actual = hashlib.scrypt(
                password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                maxmem=_SCRYPT_MAXMEM, dklen=len(expected),
            )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Checked against when the user name doesn't exist, so a wrong name takes as long as a wrong password.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def password_problem(password: str, username: str = "") -> str | None:
    """Why a new password can't be used, in plain words, or None when it's fine."""
    if len(password) < PASSWORD_MIN:
        return f"The password must be at least {PASSWORD_MIN} characters long."
    if len(password) > PASSWORD_MAX:
        return f"The password can be at most {PASSWORD_MAX} characters long."
    if username and password.strip().lower() == username.strip().lower():
        return "The password can't be the same as the user name."
    if len(set(password)) < 4:
        return "The password is too easy to guess. Use a mix of letters, numbers or words."
    return None


# ---------- time ----------

def aware(value: datetime) -> datetime:
    """SQLite gives dates back without a time zone; they are stored in UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# ---------- wrong-password limit ----------

class login_slot:
    """`with login_slot():` around a whole login, taken before a database connection is opened."""

    def __enter__(self):
        if not LOGIN_SLOTS.acquire(timeout=LOGIN_WAIT_SECONDS):
            raise ServerBusy("The server is busy. Try again in a moment.")
        return self

    def __exit__(self, *exc):
        LOGIN_SLOTS.release()
        return False


def address_key(ip: str) -> str:
    """The address the limits count by: IPv4 as it is, IPv6 by its /64 network."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return (ip or "")[:64]
    if addr.version == 4:
        return str(addr)
    if addr.ipv4_mapped:  # ::ffff:203.0.113.5 is the IPv4 address 203.0.113.5
        return str(addr.ipv4_mapped)
    return str(ipaddress.ip_network(f"{addr}/64", strict=False))


def device_hash(device_token: str | None) -> str | None:
    return hashlib.sha256(device_token.encode("utf-8")).hexdigest() if device_token else None

def _failures_since(db: Session, since: datetime, **where) -> int:
    query = select(func.count()).select_from(LoginAttempt).where(LoginAttempt.success.is_(False), LoginAttempt.at >= since)
    for column, value in where.items():
        query = query.where(getattr(LoginAttempt, column) == value)
    return db.execute(query).scalar_one()


def _last_success(db: Session, username_key: str, **where) -> datetime | None:
    query = select(func.max(LoginAttempt.at)).where(LoginAttempt.username_key == username_key, LoginAttempt.success.is_(True))
    for column, value in where.items():
        query = query.where(getattr(LoginAttempt, column) == value)
    last = db.execute(query).scalar_one()
    return aware(last) if last else None


def serialize_logins(db: Session, username_key: str) -> None:
    """On PostgreSQL, one login check per user name at a time, until commit: tries sent at the same
    moment can't all slip past the count before any of them is recorded."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "aadhya-login:" + username_key})


def check_not_locked(db: Session, username_key: str, ip: str, now: datetime, device: str | None = None) -> None:
    """Raise TooManyTries when this try must wait. `device` is the browser's device_hash, if any."""
    ip = address_key(ip)
    window = now - timedelta(minutes=LOCK_MINUTES)
    wait = f"Wait {LOCK_MINUTES} minutes and try again"
    # a good login for this name from this address clears this address's count for the name
    since = max(window, _last_success(db, username_key, ip=ip) or window)
    if _failures_since(db, since, username_key=username_key, ip=ip) >= LOCK_AFTER:
        raise TooManyTries(f"Too many wrong passwords for this user name. {wait}, or ask the owner to reset your password.")
    if ip and _failures_since(db, window, ip=ip) >= IP_LOCK_AFTER:
        raise TooManyTries(f"Too many wrong passwords from this network. {wait}.")
    since = max(window, _last_success(db, username_key) or window)
    if _failures_since(db, since, username_key=username_key) >= NAME_LOCK_AFTER:
        # A known browser still gets in, but only while it isn't guessing itself: a device cookie copied off a
        # shared PC gets LOCK_AFTER tries per window, however many addresses it is used from.
        known = device and _last_success(db, username_key, device_hash=device)
        fresh = known and now - known <= timedelta(days=KNOWN_DEVICE_DAYS)
        if not fresh or _failures_since(db, window, username_key=username_key, device_hash=device) >= LOCK_AFTER:
            raise TooManyTries(
                f"Too many wrong passwords for this user name. {wait}, or ask the owner to reset your password."
            )


def clear_attempts(db: Session, username_key: str) -> None:
    """After a password reset the person starts with a clean count."""
    db.execute(delete(LoginAttempt).where(LoginAttempt.username_key == username_key))


def record_attempt(
    db: Session, username_key: str, ip: str, success: bool, now: datetime, device: str | None = None
) -> None:
    db.add(LoginAttempt(username_key=username_key[:40], ip=address_key(ip), success=success, at=now, device_hash=device))
    db.execute(delete(LoginAttempt).where(
        (LoginAttempt.success.is_(False) & (LoginAttempt.at < now - timedelta(days=ATTEMPTS_KEPT_DAYS)))
        | (LoginAttempt.at < now - timedelta(days=KNOWN_DEVICE_DAYS))
    ))


# ---------- sessions ----------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def authenticate(
    db: Session, username: str, password: str, ip: str, user_agent: str, device_token: str | None = None
) -> tuple[User, str]:
    """Check a login and start a session. Returns the user and the token for the cookie. A wrong login is
    committed here (the try must count); a good one is left for the caller to commit.

    `device_token` is the browser's device cookie (the caller makes one when the browser has none);
    a good login remembers it, so this browser gets past the name-wide lock later."""
    now = utcnow()
    key = username.strip().lower()
    device = device_hash(device_token)
    serialize_logins(db, key)
    check_not_locked(db, key, ip, now, device)
    user = db.execute(select(User).where(User.username_key == key)).scalar_one_or_none() if key else None
    good = verify_password(password, user.password_hash if user else _DUMMY_HASH) and user is not None
    # A switched-off login gets the same answer as a wrong password: it doesn't tell an ex-employee
    # that their old password still works.
    good = good and user.is_active
    record_attempt(db, key, ip, good, now, device)
    if not good:
        db.commit()
        raise LoginFailed("Wrong user name or password.")
    _delete_expired_sessions(db, now)
    token = secrets.token_urlsafe(32)
    db.add(UserSession(token_hash=_token_hash(token), user_id=user.id, created_at=now, last_seen_at=now,
                       ip=ip[:64], user_agent=user_agent[:255]))
    user.last_login_at = now
    db.flush()  # the caller commits, together with the audit record of this login
    return user, token


def _delete_expired_sessions(db: Session, now: datetime) -> None:
    db.execute(delete(UserSession).where(
        (UserSession.last_seen_at < now - timedelta(days=settings.session_idle_days))
        | (UserSession.created_at < now - timedelta(days=settings.session_max_days))
    ))


def session_user(db: Session, token: str | None) -> tuple[UserSession, User] | None:
    """The session and user for a cookie token, or None when it is missing, expired or switched off.

    Writes last_seen_at at most every TOUCH_EVERY; expired sessions are deleted. Commits when it writes.
    """
    if not token:
        return None
    row = db.execute(
        select(UserSession, User).join(User, User.id == UserSession.user_id).where(UserSession.token_hash == _token_hash(token))
    ).one_or_none()
    if row is None:
        return None
    sess, user = row
    now = utcnow()
    expired = (
        now - aware(sess.last_seen_at) > timedelta(days=settings.session_idle_days)
        or now - aware(sess.created_at) > timedelta(days=settings.session_max_days)
    )
    if expired or not user.is_active:
        db.delete(sess)
        db.commit()
        return None
    if now - aware(sess.last_seen_at) > TOUCH_EVERY:
        # a plain UPDATE: if the session was ended a moment ago (reset, switched off) it simply touches nothing
        db.execute(update(UserSession).where(UserSession.id == sess.id).values(last_seen_at=now))
        db.commit()
    return sess, user


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))


def end_all_sessions(db: Session, user_id: int, keep_token: str | None = None) -> None:
    query = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_token:
        query = query.where(UserSession.token_hash != _token_hash(keep_token))
    db.execute(query)
