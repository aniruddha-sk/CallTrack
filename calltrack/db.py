"""Thin database layer.

Production engine is MySQL (mysql-connector-python, pooled connections).
A SQLite engine exists only for local development and the automated tests;
all SQL is written with %s placeholders and translated for SQLite.

Datetimes are always passed and stored as 'YYYY-MM-DD HH:MM:SS' strings so
both engines compare and return them identically.
"""
import re
import sqlite3
from contextlib import contextmanager

from flask import current_app, g

_pool = None


# --------------------------------------------------------------------------- schema
MYSQL_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        username VARCHAR(32) NOT NULL,
        password_hash VARCHAR(255) NOT NULL,
        contact_seq INT UNSIGNED NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL,
        UNIQUE KEY uq_users_username (username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS contacts (
        id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        uid CHAR(11) NOT NULL,
        contact_no INT UNSIGNED NULL,
        mobile CHAR(10) NOT NULL,
        sort_order INT NOT NULL DEFAULT 0,
        message_done TINYINT(1) NOT NULL DEFAULT 0,
        message_at DATETIME NULL,
        call1_review TEXT NULL, call1_at DATETIME NULL,
        call2_review TEXT NULL, call2_at DATETIME NULL,
        call3_review TEXT NULL, call3_at DATETIME NULL,
        final_done TINYINT(1) NOT NULL DEFAULT 0,
        final_at DATETIME NULL,
        rejected TINYINT(1) NOT NULL DEFAULT 0,
        rejected_at DATETIME NULL,
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL,
        UNIQUE KEY uq_contacts_uid (uid),
        UNIQUE KEY uq_contacts_user_mobile (user_id, mobile),
        UNIQUE KEY uq_contacts_user_no (user_id, contact_no),
        KEY ix_contacts_order (user_id, sort_order, id),
        KEY ix_contacts_created (user_id, created_at),
        KEY ix_contacts_message (user_id, message_at),
        KEY ix_contacts_call1 (user_id, call1_at),
        KEY ix_contacts_call2 (user_id, call2_at),
        KEY ix_contacts_call3 (user_id, call3_at),
        KEY ix_contacts_final (user_id, final_at),
        KEY ix_contacts_rejected (user_id, rejected_at),
        CONSTRAINT fk_contacts_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS activity (
        id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        contact_id INT UNSIGNED NOT NULL,
        action VARCHAR(24) NOT NULL,
        detail TEXT NULL,
        occurred_at DATETIME NOT NULL,
        created_at DATETIME NOT NULL,
        KEY ix_activity_contact (contact_id, id),
        CONSTRAINT fk_activity_contact FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
        CONSTRAINT fk_activity_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
]


# Columns added after the first release. Each is added to an existing table only if
# missing, so start-up upgrades old databases without losing rows.
ADDED_COLUMNS = [
    ("contacts", "rejected", "TINYINT(1) NOT NULL DEFAULT 0"),
    ("contacts", "rejected_at", "DATETIME NULL"),
    ("contacts", "contact_no", "INT UNSIGNED NULL"),
    ("users", "contact_seq", "INT UNSIGNED NOT NULL DEFAULT 0"),
]
ADDED_INDEXES = [
    ("ix_contacts_rejected", "INDEX ix_contacts_rejected (user_id, rejected_at)"),
    ("uq_contacts_user_no", "UNIQUE INDEX uq_contacts_user_no (user_id, contact_no)"),
]
# Contacts are displayed as CT001, CT002, ... (contact_no, per user). users.contact_seq is the
# last number handed out; it only ever goes up, so a deleted contact's number is never reused.
NUMBER_OLD_CONTACTS = (
    "SELECT c.id, u.contact_seq + ROW_NUMBER() OVER (PARTITION BY c.user_id ORDER BY c.id) AS no "
    "FROM contacts c JOIN users u ON u.id = c.user_id WHERE c.contact_no IS NULL")
SYNC_COUNTERS = (
    "UPDATE users SET contact_seq = (SELECT MAX(contact_no) FROM contacts WHERE user_id = users.id) "
    "WHERE contact_seq < (SELECT COALESCE(MAX(contact_no), 0) FROM contacts WHERE user_id = users.id)")


def _migrate_mysql(cur):
    # One worker upgrades at a time; the others wait and then find nothing to do.
    cur.execute("SELECT GET_LOCK('calltrack_migrate', 60)")
    if cur.fetchone()[0] != 1:
        raise RuntimeError("Another CallTrack process is still upgrading the database.")
    try:
        cur.execute("SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE()")
        have = set(cur.fetchall())
        for table, name, spec in ADDED_COLUMNS:
            if (table, name) not in have:
                cur.execute(f"ALTER TABLE {table} ADD COLUMN {name} {spec}")
        cur.execute("SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'contacts'")
        have = {r[0] for r in cur.fetchall()}
        for name, spec in ADDED_INDEXES:
            if name not in have:
                cur.execute(f"ALTER TABLE contacts ADD {spec}")
        cur.execute(f"UPDATE contacts JOIN ({NUMBER_OLD_CONTACTS}) t ON t.id = contacts.id "
                    "SET contacts.contact_no = t.no")
        cur.execute(SYNC_COUNTERS)
        cur.execute("COMMIT")
    finally:
        cur.execute("SELECT RELEASE_LOCK('calltrack_migrate')")
        cur.fetchall()


def _migrate_sqlite(conn):
    for table, name, spec in ADDED_COLUMNS:
        if name not in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {spec}")
    conn.execute(f"UPDATE contacts SET contact_no = t.no FROM ({NUMBER_OLD_CONTACTS}) AS t WHERE contacts.id = t.id")
    conn.execute(SYNC_COUNTERS)


def _sqlite_schema():
    """Return (create-table statements, create-index statements)."""
    out, indexes = [], []
    for stmt in MYSQL_SCHEMA:
        s = stmt.split(") ENGINE=")[0] + ")"
        s = s.replace("BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
        s = s.replace("INT UNSIGNED AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
        s = s.replace("UNSIGNED", "").replace("TINYINT(1)", "INTEGER")
        s = re.sub(r"\s+KEY ix_\w+ \([^)]*\),?", "", s)
        s = re.sub(r"\s+UNIQUE KEY uq_contacts_user_no \([^)]*\),", "", s)      # created as an index below
        s = re.sub(r"UNIQUE KEY \w+ \(", "UNIQUE (", s)
        s = re.sub(r"CONSTRAINT \w+ FOREIGN KEY", "FOREIGN KEY", s)
        s = re.sub(r",\s*\)$", ")", s.strip())
        out.append(s)
    for table, col in [("contacts", "sort_order, id"), ("contacts", "created_at"),
                       ("contacts", "message_at"), ("contacts", "call1_at"),
                       ("contacts", "call2_at"), ("contacts", "call3_at"),
                       ("contacts", "final_at"), ("contacts", "rejected_at")]:
        name = "ix_%s_%s" % (table, col.split(",")[0])
        indexes.append(f"CREATE INDEX IF NOT EXISTS {name} ON {table} (user_id, {col})")
    indexes.append("CREATE UNIQUE INDEX IF NOT EXISTS uq_contacts_user_no ON contacts (user_id, contact_no)")
    indexes.append("CREATE INDEX IF NOT EXISTS ix_activity_contact ON activity (contact_id, id)")
    return out, indexes


# --------------------------------------------------------------------------- connections
def engine():
    return current_app.config["DB_ENGINE"]


def _mysql_pool(cfg):
    global _pool
    if _pool is None:
        from mysql.connector import pooling
        _pool = pooling.MySQLConnectionPool(
            pool_name="calltrack",
            pool_size=cfg.get("DB_POOL_SIZE", 8),
            pool_reset_session=True,
            host=cfg["DB_HOST"], port=cfg["DB_PORT"], user=cfg["DB_USER"],
            password=cfg["DB_PASSWORD"], database=cfg["DB_NAME"],
            charset="utf8mb4", collation="utf8mb4_unicode_ci",
            autocommit=False,
        )
    return _pool


def _sqlite_connect(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_conn():
    if "db" not in g:
        cfg = current_app.config
        if cfg["DB_ENGINE"] == "mysql":
            g.db = _mysql_pool(cfg).get_connection()
        else:
            g.db = _sqlite_connect(cfg["SQLITE_PATH"])
    return g.db


def close_conn(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        try:
            conn.rollback()
        except Exception:
            pass
        conn.close()


def _sql(sql):
    return sql.replace("%s", "?") if engine() == "sqlite" else sql


def _cursor(conn):
    if engine() == "mysql":
        return conn.cursor(dictionary=True)
    return conn.cursor()


def _row(r):
    if r is None:
        return None
    return dict(r)


# --------------------------------------------------------------------------- helpers
def query(sql, params=(), one=False):
    cur = _cursor(get_conn())
    try:
        cur.execute(_sql(sql), tuple(params))
        rows = cur.fetchall()
    finally:
        cur.close()
    rows = [_row(r) for r in rows]
    return (rows[0] if rows else None) if one else rows


def execute(sql, params=()):
    """Run a write statement; returns lastrowid. Caller commits via `transaction`."""
    cur = _cursor(get_conn())
    try:
        cur.execute(_sql(sql), tuple(params))
        return cur.lastrowid, cur.rowcount
    finally:
        cur.close()


def executemany(sql, seq):
    if not seq:
        return
    cur = _cursor(get_conn())
    try:
        cur.executemany(_sql(sql), [tuple(p) for p in seq])
    finally:
        cur.close()


@contextmanager
def transaction():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def is_integrity_error(exc):
    if isinstance(exc, sqlite3.IntegrityError):
        return True
    try:
        from mysql.connector import errors
        return isinstance(exc, errors.IntegrityError)
    except ImportError:  # pragma: no cover
        return False


def init_db(app):
    """Create the database and tables if missing, then add any newer columns."""
    cfg = app.config
    if cfg["DB_ENGINE"] == "mysql":
        import mysql.connector
        conn = mysql.connector.connect(
            host=cfg["DB_HOST"], port=cfg["DB_PORT"], user=cfg["DB_USER"],
            password=cfg["DB_PASSWORD"], charset="utf8mb4",
        )
        cur = conn.cursor()
        name = cfg["DB_NAME"]
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            raise ValueError("DB_NAME may only contain letters, digits and underscores")
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{name}` "
                    "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        cur.execute(f"USE `{name}`")
        for stmt in MYSQL_SCHEMA:
            cur.execute(stmt)
        _migrate_mysql(cur)
        conn.commit()
        cur.close()
        conn.close()
    else:
        conn = _sqlite_connect(cfg["SQLITE_PATH"])
        tables, indexes = _sqlite_schema()
        for stmt in tables:
            conn.execute(stmt)
        _migrate_sqlite(conn)
        for stmt in indexes:
            conn.execute(stmt)
        conn.commit()
        conn.close()
