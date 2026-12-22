import os
import secrets
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, request, send_from_directory, session

from . import db

ROOT = Path(__file__).resolve().parent.parent
ASSET_VERSION = "3.1.0"


def load_env():
    load_dotenv(ROOT / ".env")          # real environment variables win


def required_env(name):
    value = os.environ.get(name, "").strip()
    if not value or value.startswith("YOUR_") or "[YOUR-PASSWORD]" in value:
        raise db.ConfigError(f"{name} is not set. Add it to .env or to your host's environment "
                             "variables (see .env.example).")
    return value


def _time_zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise db.ConfigError(f"APP_TIMEZONE '{name}' is not a known time zone.") from None


def create_app(overrides=None):
    load_env()
    app = Flask(__name__, root_path=str(ROOT), static_folder="static", template_folder="templates")
    env = os.environ
    overrides = overrides or {}
    secure_default = "1" if env.get("FLASK_ENV") == "production" else "0"
    app.config.update(
        SECRET_KEY=overrides.get("SECRET_KEY") or required_env("SECRET_KEY"),
        DATABASE_URL=overrides.get("DATABASE_URL") or required_env("DATABASE_URL"),
        DB_POOL_SIZE=int(env.get("DB_POOL_SIZE", "5")),
        TIME_ZONE=_time_zone(env.get("APP_TIMEZONE", "Asia/Kolkata")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=env.get("SESSION_COOKIE_SECURE", secure_default) == "1",
        SESSION_COOKIE_NAME="calltrack_session",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SEND_FILE_MAX_AGE_DEFAULT=timedelta(days=30),
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
        ASSET_VERSION=ASSET_VERSION,
    )
    app.config.update(overrides)

    # Behind a hosting proxy (Railway, Nginx…): trust one hop for client IP and https.
    if env.get("TRUST_PROXY") == "1" or env.get("RAILWAY_ENVIRONMENT"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)

    @app.errorhandler(db.Unavailable)
    def _database_unavailable(exc):
        app.logger.error("Database unavailable: %s", type(exc).__name__)
        message = "The database is not reachable right now. Please try again in a moment."
        if request.path.startswith("/api/"):
            return jsonify(error=message), 503
        return message, 503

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
    def versioned(name):
        src = (Path(app.static_folder) / name).read_text(encoding="utf-8")
        return src.replace("__VERSION__", ASSET_VERSION)

    @app.get("/sw.js")
    def service_worker():
        resp = app.response_class(versioned("sw.js"), mimetype="application/javascript")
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

    @app.get("/health")
    def health():
        """The app is running. Doesn't touch the database, so it is cheap to call often."""
        return jsonify(status="ok")

    @app.get("/healthz")
    def healthz():
        db.query("SELECT 1 AS ok")
        return jsonify(ok=True)

    @app.get("/offline")
    def offline():
        return versioned("offline.html")

    from .auth import bp as auth_bp
    from .api import bp as api_bp
    from .pages import bp as pages_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(pages_bp)
    return app
