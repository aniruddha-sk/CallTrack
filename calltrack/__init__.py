import os
import re
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory, session

from . import db

ROOT = Path(__file__).resolve().parent.parent
ASSET_VERSION = "1.0.0"


def _load_dotenv(path):
    """Minimal .env reader (KEY=VALUE lines); real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip()
        if val[:1] in ('"', "'") and val[1:].find(val[0]) >= 0:   # quoted: keep everything inside
            val = val[1:1 + val[1:].find(val[0])]
        else:                                                    # unquoted: drop " # comment"
            val = re.split(r"\s+#", val, maxsplit=1)[0].strip()
        os.environ.setdefault(key.strip(), val)


def _secret_key(instance):
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    instance.mkdir(parents=True, exist_ok=True)
    f = instance / "secret_key"
    if not f.exists():
        f.write_text(secrets.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


def create_app(overrides=None):
    _load_dotenv(ROOT / ".env")
    app = Flask(__name__, root_path=str(ROOT), static_folder="static",
                template_folder="templates", instance_path=str(ROOT / "instance"))
    env = os.environ
    # DB_* wins; otherwise fall back to the MYSQL* variables Railway's MySQL service provides.
    def db_env(name, railway, default):
        return env.get(name) or env.get(railway) or default
    app.config.update(
        SECRET_KEY=_secret_key(Path(app.instance_path)),
        DB_ENGINE=env.get("DB_ENGINE", "mysql").lower(),
        DB_HOST=db_env("DB_HOST", "MYSQLHOST", "127.0.0.1"),
        DB_PORT=int(db_env("DB_PORT", "MYSQLPORT", "3306")),
        DB_USER=db_env("DB_USER", "MYSQLUSER", "root"),
        DB_PASSWORD=db_env("DB_PASSWORD", "MYSQLPASSWORD", ""),
        DB_NAME=db_env("DB_NAME", "MYSQLDATABASE", "calltrack"),
        DB_POOL_SIZE=int(env.get("DB_POOL_SIZE", "8")),
        SQLITE_PATH=env.get("SQLITE_PATH", str(Path(app.instance_path) / "calltrack-dev.sqlite3")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=env.get("SESSION_COOKIE_SECURE", "0") == "1",
        SESSION_COOKIE_NAME="calltrack_session",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SEND_FILE_MAX_AGE_DEFAULT=timedelta(days=30),
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
        ASSET_VERSION=ASSET_VERSION,
    )
    if overrides:
        app.config.update(overrides)
    if app.config["DB_ENGINE"] not in ("mysql", "sqlite"):
        raise ValueError("DB_ENGINE must be 'mysql' or 'sqlite'")

    # Behind a hosting proxy (Railway, Nginx…): trust one hop for client IP and https.
    if env.get("TRUST_PROXY") == "1" or env.get("RAILWAY_ENVIRONMENT"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    db.init_db(app)
    app.teardown_appcontext(db.close_conn)

    # ------------------------------------------------------------------ CSRF
    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["asset_v"] = ASSET_VERSION

    @app.before_request
    def _csrf_protect():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
            if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
                if request.path.startswith("/api/"):
                    return jsonify(error="Your session expired. Reload the page."), 400
                abort(400, "Invalid form token. Go back and reload the page.")

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; manifest-src 'self'; "
            "worker-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        if request.path.startswith("/api/") or resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # ------------------------------------------------------------------ PWA files at root scope
    @app.get("/sw.js")
    def service_worker():
        src = (Path(app.static_folder) / "sw.js").read_text(encoding="utf-8")
        resp = app.response_class(src.replace("__VERSION__", ASSET_VERSION),
                                  mimetype="application/javascript")
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/manifest.webmanifest")
    def manifest():
        resp = send_from_directory(app.static_folder, "manifest.webmanifest", max_age=3600)
        resp.mimetype = "application/manifest+json"
        return resp

    @app.get("/favicon.ico")
    def favicon():
        return send_from_directory(Path(app.static_folder) / "icons", "favicon.ico")

    @app.get("/healthz")
    def healthz():
        db.query("SELECT 1 AS ok")
        return jsonify(ok=True)

    @app.get("/offline")
    def offline():
        return send_from_directory(app.static_folder, "offline.html", max_age=0)

    from .auth import bp as auth_bp
    from .api import bp as api_bp
    from .pages import bp as pages_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(pages_bp)
    return app
