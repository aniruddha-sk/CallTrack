"""Create or upgrade the CallTrack tables in the database named by DATABASE_URL.

The app does this itself at start-up; use this to do it (or check the connection) beforehand.
"""
import sys

from calltrack import load_env, required_env
from calltrack.db import ConfigError, migrate

if __name__ == "__main__":
    load_env()
    try:
        applied = migrate(required_env("DATABASE_URL"))
    except ConfigError as exc:
        sys.exit(f"Migration failed: {exc}")
    print("Applied: " + ", ".join(applied) if applied else "Database is already up to date.")
