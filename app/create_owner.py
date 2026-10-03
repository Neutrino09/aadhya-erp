"""Create the first owner login, or give an owner a new password when it is lost.

    .venv/bin/python -m app.create_owner --username amitjain --name "Aadish Jain"
    .venv/bin/python -m app.create_owner --username amitjain --reset     (forgot the password)

It asks for the password twice (nothing is shown while typing). There is no default
password. For scripts, the password can come from the environment variable OWNER_PASSWORD
(set it for that one command only; never write it into .env, where it would stay on disk).
Run it on the computer or server where the app runs; it uses DATABASE_URL from .env.

--reset is the way back in when nothing else works: it also clears the wrong-password lock,
switches the login on, and makes the person an owner again (for example if the last owner was
switched off by mistake).
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import select

from . import audit, auth, database, migrate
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
    parser.add_argument("--reset", action="store_true",
                        help="new password for an existing user, who becomes an active owner; clears the wrong-password lock")
    parser.add_argument("--yes", action="store_true", help="with --reset: don't ask before making a non-owner an owner")
    args = parser.parse_args(argv)

    url = settings.require_database_url()
    database.configure(url)
    migrate.upgrade(url)
    db = database.write_session()
    try:
        existing = db.execute(select(User).where(User.username_key == args.username.strip().lower())).scalar_one_or_none()
        if args.reset:
            if existing is None:
                raise SystemExit(f"There is no user called '{args.username}'.")
            was = existing.role
            if was != OWNER and not args.yes:
                answer = input(f"{existing.username} ({existing.full_name}) is '{was}', not an owner. Make them an owner? (y/N) ")
                if answer.strip().lower() not in {"y", "yes"}:
                    raise SystemExit("Nothing changed.")
            existing.password_hash = auth.hash_password(_ask_password(existing.username))
            existing.must_change_password = False
            existing.is_active = True
            existing.role = OWNER
            auth.end_all_sessions(db, existing.id)
            auth.clear_attempts(db, existing.username_key)
            audit.write(db, action="user.reset", user_id=None, username=audit.SERVER, entity_id=existing.id,
                        summary=f"On the server: new password for {existing.username}, login switched on"
                        + (f", made owner (was {was})" if was != OWNER else ""),
                        details={"username": existing.username, "role_before": was})
            db.commit()
            print(f"New password set for {existing.username}. Every browser where they were logged in is logged out.")
            if was != OWNER:
                print(f"{existing.username} was '{was}' and is now an owner.")
            return 0
        if existing is not None:
            raise SystemExit(f"'{existing.username}' already exists. Use --reset to give them a new password.")
        if not args.name.strip():
            raise SystemExit('Give the full name too, for example:  --name "Aadish Jain"')
        username = users.clean_username(args.username)
        user = users.create_user(
            db, username=username, full_name=args.name, role=OWNER, password=_ask_password(username), must_change=False
        )
        audit.write(db, action="user.create", user_id=None, username=audit.SERVER, entity_id=user.id,
                    summary=f"On the server: created owner {user.username} ({user.full_name})",
                    details={"username": user.username, "full_name": user.full_name, "role": OWNER})
        db.commit()
        print(f"Owner '{user.username}' created. Log in at the app's address with this user name and password.")
        return 0
    except AppError as exc:
        raise SystemExit(exc.message) from None
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
