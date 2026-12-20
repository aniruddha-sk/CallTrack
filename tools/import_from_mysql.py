"""One-time copy of an old CallTrack MySQL database into PostgreSQL (Supabase).

    pip install mysql-connector-python        # needed only for this script
    python tools/import_from_mysql.py         # trial run: copies, checks, then undoes everything
    python tools/import_from_mysql.py --save  # the same, and keeps the result

Reads the old DB_HOST, DB_PORT, DB_USER, DB_PASSWORD and DB_NAME plus the new DATABASE_URL from .env
or the environment. MySQL is opened read-only and never changed. The whole import is one PostgreSQL
transaction that is kept only if every copied row matches its source, so a failed run leaves nothing
behind and can simply be repeated. It refuses to run on a database that already has users.

The app itself does not use MySQL. Delete this file once your data is across.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg                                                             # noqa: E402

from calltrack import load_env, required_env                               # noqa: E402
from calltrack.db import ConfigError, connection_params, migrate           # noqa: E402

REVIEWS = ((1, "FIRST"), (2, "SECOND"), (3, "THIRD"))
COLUMNS = {
    "users": ("id", "username", "password_hash", "contact_seq", "created_at", "updated_at"),
    "contacts": ("id", "user_id", "contact_code", "uid", "mobile_number", "sort_order",
                 "message_status", "message_completed_at", "final_status", "final_completed_at",
                 "is_rejected", "rejected_at", "created_at", "updated_at"),
    "call_reviews": ("contact_id", "user_id", "review_type", "review_text", "reviewed_at", "created_at", "updated_at"),
    "contact_activity": ("id", "contact_id", "user_id", "action_type", "detail", "occurred_at", "created_at"),
}


def read_mysql():
    """Return {table: [row, ...]} from one consistent, read-only snapshot."""
    try:
        import mysql.connector
    except ImportError:
        sys.exit("Run this first:  pip install mysql-connector-python")
    try:
        conn = mysql.connector.connect(
            host=os.environ.get("DB_HOST", "127.0.0.1"), port=int(os.environ.get("DB_PORT", "3306")),
            user=os.environ.get("DB_USER", "root"), password=os.environ.get("DB_PASSWORD", ""),
            database=os.environ.get("DB_NAME", "calltrack"), charset="utf8mb4")
    except mysql.connector.Error as exc:
        sys.exit(f"Could not open the old MySQL database: {exc}")
    try:
        conn.start_transaction(consistent_snapshot=True, readonly=True)
        cur = conn.cursor(dictionary=True)
        out = {}
        for table in ("users", "contacts", "activity"):
            cur.execute(f"SELECT * FROM {table} ORDER BY id")
            out[table] = cur.fetchall()
        return out
    finally:
        conn.close()


def convert(old):
    """Map the MySQL rows to the PostgreSQL tables. Works for databases from every earlier version."""
    last = {u["id"]: u.get("contact_seq") or 0 for u in old["users"]}
    for c in old["contacts"]:
        last[c["user_id"]] = max(last[c["user_id"]], c.get("contact_no") or 0)

    contacts, reviews, problems = [], [], []
    for c in old["contacts"]:
        number = c.get("contact_no")
        if not number:                       # from before CT001-style IDs: number in the order added
            number = last[c["user_id"]] = last[c["user_id"]] + 1
        code = "CT%03d" % number
        contacts.append((c["id"], c["user_id"], code, c["uid"], c["mobile"], c["sort_order"],
                         "DONE" if c["message_done"] else "UNDONE", c["message_at"],
                         "DONE" if c["final_done"] else "PENDING", c["final_at"],
                         bool(c.get("rejected")), c.get("rejected_at"), c["created_at"], c["updated_at"]))
        for flag, at in (("message_done", "message_at"), ("final_done", "final_at"), ("rejected", "rejected_at")):
            if bool(c.get(flag)) != (c.get(at) is not None):
                problems.append(f"contact {c['id']}: {flag} and {at} do not agree")
        for n, kind in REVIEWS:
            text, at = c[f"call{n}_review"], c[f"call{n}_at"]
            if text and at:
                reviews.append((c["id"], c["user_id"], kind, text, at, at, c["updated_at"]))
            elif text or at:
                problems.append(f"contact {c['id']}: call {n} has a note or a date but not both")
    if problems:
        sys.exit("Nothing was imported. Fix these rows in MySQL first:\n  " + "\n  ".join(problems[:50]))
    return {
        "users": [(u["id"], u["username"], u["password_hash"], last[u["id"]], u["created_at"], u["created_at"])
                  for u in old["users"]],
        "contacts": contacts,
        "call_reviews": reviews,
        "contact_activity": [(a["id"], a["contact_id"], a["user_id"], a["action"], a["detail"],
                              a["occurred_at"], a["created_at"]) for a in old["activity"]],
    }


def copy_and_check(conn, tables):
    for table, columns in COLUMNS.items():
        names = ", ".join(columns)
        with conn.cursor().copy(f"COPY {table} ({names}) FROM STDIN") as copy:
            for row in tables[table]:
                copy.write_row(row)
        # Not a sample: every value of every row must read back the same. Constraints and foreign
        # keys have already been enforced by the database while copying.
        stored = conn.execute(f"SELECT {names} FROM {table}").fetchall()
        if len(stored) != len(tables[table]) or set(stored) != set(tables[table]):
            raise SystemExit(f"Nothing was imported: {table} does not match its source.")
        print(f"  {table:<17}{len(stored):>8} rows, all identical")
        if table != "call_reviews":          # ids were copied, so new rows must continue after them
            conn.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                         f"(SELECT COALESCE(MAX(id), 1) FROM {table}), EXISTS (SELECT FROM {table}))")


def main(save):
    load_env()
    url = required_env("DATABASE_URL")
    tables = convert(read_mysql())
    migrate(url)
    with psycopg.connect(**connection_params(url)) as conn:
        conn.execute("LOCK TABLE users IN EXCLUSIVE MODE")       # nobody can register meanwhile
        if conn.execute("SELECT EXISTS (SELECT FROM users)").fetchone()[0]:
            sys.exit("Nothing was imported: the PostgreSQL database already has users.")
        copy_and_check(conn, tables)
        if not save:
            conn.rollback()
    print("Imported and saved. MySQL was not changed." if save
          else "Trial run passed; nothing was kept. Run again with --save to import.")


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--save"]):
        sys.exit(__doc__)
    try:
        main(save="--save" in sys.argv)
    except ConfigError as exc:
        sys.exit(str(exc))
    except psycopg.Error as exc:
        sys.exit(f"Nothing was imported. PostgreSQL said: {exc}")
