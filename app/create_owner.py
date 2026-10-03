"""Create the first owner login, or give an owner a new password when it is lost.

    .venv/bin/python -m app.create_owner --username amitjain --name "Aadish Jain"
    .venv/bin/python -m app.create_owner --username amitjain --reset     (forgot the password)

It asks for the password twice (nothing is shown while typing). There is no default
password. For scripts, the password can come from the environment variable OWNER_PASSWORD.
Run it on the computer or server where the app runs; it uses DATABASE_URL from .env.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import select

from . import auth, database, migrate
from .config import settings
from .models import OWNER, User
from .services import users
from .services.common import AppError


def _ask_password(username: str) -> str:
    given = os.getenv("OWNER_PASSWORD")
    if given:
        problem = auth.password_problem(given, username)
        if problem:
            raise SystemExit(problem)
        return given
    for _ in range(3):
        first = getpass.getpass(f"New password for {username} (at least {auth.PASSWORD_MIN} characters): ")
        problem = auth.password_problem(first, username)
        if problem:
            print(problem)
            continue
        if getpass.getpass("Type it again: ") != first:
            print("The two passwords are different. Try again.")
            continue
        return first
    raise SystemExit("No password set. Run the command again when ready.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the first owner login, or reset an owner's password.")
    parser.add_argument("--username", required=True, help="the owner's user name, e.g. amitjain")
    parser.add_argument("--name", default="", help="full name shown in the app (new owner only)")
    parser.add_argument("--reset", action="store_true", help="give an existing owner a new password and switch the login on")
    args = parser.parse_args(argv)

    url = settings.require_database_url()
    database.configure(url)
    migrate.upgrade(url)
    db = database.write_session()
    try:
        existing = db.execute(select(User).where(User.username_key == args.username.strip().lower())).scalar_one_or_none()
        if args.reset:
            if existing is None or existing.role != OWNER:
                raise SystemExit(f"There is no owner called '{args.username}'.")
            existing.password_hash = auth.hash_password(_ask_password(existing.username))
            existing.must_change_password = False
            existing.is_active = True
            auth.end_all_sessions(db, existing.id)
            db.commit()
            print(f"New password set for {existing.username}. Every browser where they were logged in is logged out.")
            return 0
        if existing is not None:
            raise SystemExit(f"'{existing.username}' already exists. Use --reset to give them a new password.")
        if not args.name.strip():
            raise SystemExit('Give the full name too, for example:  --name "Aadish Jain"')
        username = users.clean_username(args.username)
        user = users.create_user(
            db, username=username, full_name=args.name, role=OWNER, password=_ask_password(username), must_change=False
        )
        db.commit()
        print(f"Owner '{user.username}' created. Log in at the app's address with this user name and password.")
        return 0
    except AppError as exc:
        raise SystemExit(exc.message) from None
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
