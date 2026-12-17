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
        created_at DATETIME NOT NULL,
        UNIQUE KEY uq_users_username (username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS contacts (
        id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        user_id INT UNSIGNED NOT NULL,
        uid CHAR(11) NOT NULL,
        mobile CHAR(10) NOT NULL,
        sort_order INT NOT NULL DEFAULT 0,
        message_done TINYINT(1) NOT NULL DEFAULT 0,
        message_at DATETIME NULL,
        call1_review TEXT NULL, call1_at DATETIME NULL,
        call2_review TEXT NULL, call2_at DATETIME NULL,
        call3_review TEXT NULL, call3_at DATETIME NULL,
        final_done TINYINT(1) NOT NULL DEFAULT 0,
        final_at DATETIME NULL,
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL,
        UNIQUE KEY uq_contacts_uid (uid),
        UNIQUE KEY uq_contacts_user_mobile (user_id, mobile),
        KEY ix_contacts_order (user_id, sort_order, id),
        KEY ix_contacts_created (user_id, created_at),
        KEY ix_contacts_message (user_id, message_at),
        KEY ix_contacts_call1 (user_id, call1_at),
        KEY ix_contacts_call2 (user_id, call2_at),
        KEY ix_contacts_call3 (user_id, call3_at),
        KEY ix_contacts_final (user_id, final_at),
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


def _sqlite_schema():
    out = []
    for stmt in MYSQL_SCHEMA:
        s = stmt.split(") ENGINE=")[0] + ")"
        s = s.replace("BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
        s = s.replace("INT UNSIGNED AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
        s = s.replace("UNSIGNED", "").replace("TINYINT(1)", "INTEGER")
        s = re.sub(r"\s+KEY ix_\w+ \([^)]*\),?", "", s)
        s = re.sub(r"UNIQUE KEY \w+ \(", "UNIQUE (", s)
        s = re.sub(r"CONSTRAINT \w+ FOREIGN KEY", "FOREIGN KEY", s)
        s = re.sub(r",\s*\)$", ")", s.strip())
        out.append(s)
    for table, col in [("contacts", "sort_order, id"), ("contacts", "created_at"),
                       ("contacts", "message_at"), ("contacts", "call1_at"),
                       ("contacts", "call2_at"), ("contacts", "call3_at"),
                       ("contacts", "final_at")]:
        name = "ix_%s_%s" % (table, col.split(",")[0])
        out.append(f"CREATE INDEX IF NOT EXISTS {name} ON {table} (user_id, {col})")
    out.append("CREATE INDEX IF NOT EXISTS ix_activity_contact ON activity (contact_id, id)")
    return out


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
    """Create the database (MySQL) and tables if they do not exist."""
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
        conn.commit()
        cur.close()
        conn.close()
    else:
        conn = _sqlite_connect(cfg["SQLITE_PATH"])
        for stmt in _sqlite_schema():
            conn.execute(stmt)
        conn.commit()
        conn.close()
