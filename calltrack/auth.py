import re
import time
from collections import defaultdict, deque
from functools import wraps

from flask import (Blueprint, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import db
from .util import clean_text, now_str

bp = Blueprint("auth", __name__)

USERNAME_RE = re.compile(r"[a-z0-9_.]{3,32}")
_DUMMY_HASH = generate_password_hash("calltrack-timing-guard")

# Simple in-process login throttle: 8 failures per username+IP per 10 minutes.
_FAILS = defaultdict(deque)
_WINDOW, _LIMIT = 600, 8
REGISTER_LIMIT = 20             # new accounts per IP in the same window


def _throttled(key, limit=_LIMIT):
    q = _FAILS[key]
    cutoff = time.time() - _WINDOW
    while q and q[0] < cutoff:
        q.popleft()
    return len(q) >= limit


def current_user():
    if "user" not in g:
        # The key is "user_id", not the "uid" older versions used: a cookie from before the move to
        # PostgreSQL must not sign anyone in as whoever has that number in the new database.
        uid = session.get("user_id")
        db.set_user(uid)                # row-level security: this request sees only this user's rows
        g.user = db.query("SELECT id, username FROM users WHERE id = %s AND is_active",
                          (uid,), one=True) if uid else None
    return g.user


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if current_user() is None:
            if request.path.startswith("/api/"):
                return jsonify(error="Please sign in again."), 401
            return redirect(url_for("auth.login", next=request.path))
        return view(*a, **kw)
    return wrapped


def _start_session(user_id):
    session.clear()                 # prevents session fixation
    session.permanent = True
    session["user_id"] = user_id


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("pages.home"))
    username = ""
    if request.method == "POST":
        username = clean_text(request.form.get("username") or "").lower()
        password = request.form.get("password") or ""
        key = f"{username}|{request.remote_addr}"
        if _throttled(key):
            flash("Too many attempts. Please wait a few minutes and try again.", "error")
        else:
            with db.unrestricted():
                user = db.query("SELECT id, password_hash, is_active FROM users WHERE username = %s",
                                (username,), one=True)
            ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
            if user and ok and not user["is_active"]:
                flash("This account has been disabled.", "error")
                return render_template("auth.html", mode="login", username=username)
            if user and ok:
                _FAILS.pop(key, None)
                _start_session(user["id"])
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("pages.home"))
            _FAILS[key].append(time.time())
            flash("Incorrect username or password.", "error")
    return render_template("auth.html", mode="login", username=username)


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("pages.home"))
    username = ""
    if request.method == "POST":
        username = clean_text(request.form.get("username") or "").lower()
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm") or ""
        error = None
        if not USERNAME_RE.fullmatch(username):
            error = "Username must be 3–32 characters: letters, numbers, dot or underscore."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        elif len(password) > 128:
            error = "Password must be at most 128 characters."
        elif password != confirm:
            error = "Passwords do not match."
        elif _throttled(f"register|{request.remote_addr}", REGISTER_LIMIT):
            error = "Too many new accounts from here. Please wait a few minutes and try again."
        if error:
            flash(error, "error")
        else:
            now = now_str()
            try:
                with db.unrestricted():
                    uid = db.query("INSERT INTO users (username, password_hash, created_at, updated_at) "
                                   "VALUES (%s, %s, %s, %s) RETURNING id",
                                   (username, generate_password_hash(password), now, now), one=True)["id"]
            except db.UniqueViolation:
                flash("That username is already taken.", "error")
            else:
                _FAILS[f"register|{request.remote_addr}"].append(time.time())
                _start_session(uid)
                flash("Welcome to CallTrack! Paste your first numbers to get started.", "success")
                return redirect(url_for("pages.home"))
    return render_template("auth.html", mode="register", username=username)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
