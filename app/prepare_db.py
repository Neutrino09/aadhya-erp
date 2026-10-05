"""Upgrade the database and set the app login's rights (online, before each deploy).

    python -m app.prepare_db

See app/db_roles.py. Needs MIGRATION_DATABASE_URL (owner) and DATABASE_URL (app login).
"""
import sys

from .db_roles import main

if __name__ == "__main__":
    sys.exit(main())
