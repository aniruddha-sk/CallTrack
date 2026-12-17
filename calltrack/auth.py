import re
import time
from collections import defaultdict, deque
from functools import wraps

from flask import (Blueprint, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import db
from .util import now_str

bp = Blueprint("auth", __name__)

USERNAME_RE = re.compile(r"[a-z0-9_.]{3,32}")
_DUMMY_HASH = generate_password_hash("calltrack-timing-guard")

# Simple in-process login throttle: 8 failures per username+IP per 10 minutes.
_FAILS = defaultdict(deque)
_WINDOW, _LIMIT = 600, 8


def _throttled(key):
    q = _FAILS[key]
    cutoff = time.time() - _WINDOW
    while q and q[0] < cutoff:
        q.popleft()
    return len(q) >= _LIMIT


def current_user():
    if "user" not in g:
        uid = session.get("uid")
        g.user = db.query("SELECT id, username FROM users WHERE id = %s", (uid,), one=True) if uid else None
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
    session["uid"] = user_id


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("pages.home"))
    username = ""
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        key = f"{username}|{request.remote_addr}"
        if _throttled(key):
            flash("Too many attempts. Please wait a few minutes and try again.", "error")
        else:
            user = db.query("SELECT id, password_hash FROM users WHERE username = %s",
                            (username,), one=True)
            ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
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
        username = (request.form.get("username") or "").strip().lower()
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
        elif db.query("SELECT id FROM users WHERE username = %s", (username,), one=True):
            error = "That username is already taken."
        if error:
            flash(error, "error")
        else:
            try:
                with db.transaction():
                    uid, _ = db.execute(
                        "INSERT INTO users (username, password_hash, created_at) VALUES (%s, %s, %s)",
                        (username, generate_password_hash(password), now_str()),
                    )
            except Exception as exc:
                if not db.is_integrity_error(exc):
                    raise
                flash("That username is already taken.", "error")
            else:
                _start_session(uid)
                flash("Welcome to CallTrack! Paste your first numbers to get started.", "success")
                return redirect(url_for("pages.home"))
    return render_template("auth.html", mode="register", username=username)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
