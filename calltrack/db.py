"""PostgreSQL access (psycopg 3, pooled).

Every statement of a request runs inside a transaction that is restricted to the signed-in user:
the first statement switches to the role `calltrack_app` and sets `app.user_id`, which the
row-level security policies check. Both last only until the transaction ends, so nothing carries
over to the next request on the same connection, and it works with Supabase's transaction pooler.

  query / execute    run one parameterised statement as the signed-in user
  transaction()      commit on success, roll back on any error (writes must use this)
  unrestricted()     the same, without the restriction: only for sign-in and registration,
                     where there is no signed-in user yet
"""
from contextlib import contextmanager
from pathlib import Path

import psycopg
from flask import current_app, g
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

MIGRATIONS = Path(__file__).parent / "migrations"
_MIGRATE_LOCK = 7245110        # any fixed number; keeps two starting servers from migrating at once
_LOCAL = ("localhost", "127.0.0.1", "::1")

UniqueViolation = psycopg.errors.UniqueViolation
Unavailable = psycopg.OperationalError       # also covers the pool's PoolTimeout


class ConfigError(RuntimeError):
    """The app is not configured correctly. The message is safe to show in logs."""


def connection_params(url):
    """Turn DATABASE_URL into connect() arguments. Never echoes the URL, which holds the password."""
    try:
        params = conninfo_to_dict(url)
    except psycopg.Error:
        raise ConfigError("DATABASE_URL is not a valid PostgreSQL address. If the password contains "
                          "characters such as @ : / # ? % they must be URL-encoded.") from None
    if not params.get("host") or not params.get("user"):
        raise ConfigError("DATABASE_URL must look like postgresql://USER:PASSWORD@HOST:PORT/postgres")
    if params["host"] not in _LOCAL:
        params.setdefault("sslmode", "require")
    params.setdefault("connect_timeout", 10)
    params.setdefault("application_name", "calltrack")
    # No server-side prepared statements: the transaction pooler (port 6543) cannot keep them.
    return params | {"prepare_threshold": None}


# --------------------------------------------------------------------------- migrations
def migrate(url):
    """Apply migration files that have not run yet, all in one transaction. Returns their names."""
    try:
        conn = psycopg.connect(**connection_params(url))
    except psycopg.OperationalError as exc:       # libpq messages never contain the password
        raise ConfigError(f"Could not connect to PostgreSQL. Check DATABASE_URL. ({exc})") from None
    with conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATE_LOCK,))
        conn.execute("CREATE TABLE IF NOT EXISTS calltrack_migrations ("
                     "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("ALTER TABLE calltrack_migrations ENABLE ROW LEVEL SECURITY")   # no policy: closed
        done = {r[0] for r in conn.execute("SELECT name FROM calltrack_migrations")}
        new = [f for f in sorted(MIGRATIONS.glob("*.sql")) if f.stem not in done]
        for f in new:
            conn.execute(f.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO calltrack_migrations (name) VALUES (%s)", (f.stem,))
    return [f.stem for f in new]


def init_app(app):
    migrate(app.config["DATABASE_URL"])
    app.extensions["db_pool"] = ConnectionPool(
        kwargs=connection_params(app.config["DATABASE_URL"]) | {"autocommit": True, "row_factory": dict_row},
        min_size=1, max_size=app.config["DB_POOL_SIZE"], timeout=10, open=False, name="calltrack")
    app.teardown_appcontext(_release)


# --------------------------------------------------------------------------- request connection
def _begin(conn):
    """Open a transaction with the request's identity, in a single round trip."""
    if g.get("db_unrestricted"):
        conn.execute("BEGIN")
        return
    user = g.get("db_user")
    conn.execute(sql.SQL(
        "BEGIN; SELECT set_config('role', 'calltrack_app', true), set_config('app.user_id', {}, true)"
    ).format(sql.Literal("" if user is None else str(int(user)))))


def _checkout():
    pool = current_app.extensions["db_pool"]
    pool.open()                  # no-op once open; done here so each worker process opens its own
    for spare in range(pool.max_size, -1, -1):
        conn = pool.getconn()
        try:
            _begin(conn)
            return conn
        except BaseException as exc:
            pool.putconn(conn)   # the pool discards broken connections
            # The server may have closed a pooled connection while it was idle: try the next one.
            if not (spare and isinstance(exc, psycopg.OperationalError)):
                raise


def _connection():
    if "db" not in g:
        g.db = _checkout()
    elif g.db.info.transaction_status == TransactionStatus.IDLE:
        _begin(g.db)
    return g.db


def _end():
    if "db" in g and not g.db.closed:
        g.db.rollback()


def _release(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        try:
            if not conn.closed:
                conn.rollback()
        except psycopg.Error:
            pass
        finally:
            current_app.extensions["db_pool"].putconn(conn)


def set_user(user_id):
    """Restrict everything that follows to this user. Call only with the id from the session."""
    if g.get("db_user") != user_id:
        _end()
        g.db_user = user_id


@contextmanager
def transaction():
    conn = _connection()
    try:
        yield
        conn.commit()
    except BaseException:
        if not conn.closed:
            conn.rollback()
        raise


@contextmanager
def unrestricted():
    _end()
    g.db_unrestricted = True
    try:
        with transaction():
            yield
    finally:
        g.db_unrestricted = False


# --------------------------------------------------------------------------- statements
def query(statement, params=(), one=False):
    with _connection().cursor() as cur:
        cur.execute(statement, params)
        return cur.fetchone() if one else cur.fetchall()


def execute(statement, params=()):
    """Run a write and return the number of rows it changed. Use inside transaction()."""
    with _connection().cursor() as cur:
        cur.execute(statement, params)
        return cur.rowcount
