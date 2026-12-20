import re
import secrets

from flask import Blueprint, jsonify, request

from . import db
from .auth import current_user, login_required
from .numbers import MAX_ENTRIES, VALID_RE, parse_numbers
from .util import day_range, dt_out, now_str, parse_client_dt, parse_day

bp = Blueprint("api", __name__, url_prefix="/api")

COLUMNS = ("id, uid, contact_no, mobile, message_done, message_at, call1_review, call1_at, "
           "call2_review, call2_at, call3_review, call3_at, final_done, final_at, "
           "rejected, rejected_at, created_at")
DATE_FIELDS = {
    "created": "created_at", "message": "message_at", "call1": "call1_at",
    "call2": "call2_at", "call3": "call3_at", "final": "final_at",
    "rejected": "rejected_at",
}
# `rejected` overrides the final status while it is set; the fields underneath are kept,
# so undoing a rejection restores exactly what was there before.
FINAL_FILTERS = {
    "done":     "final_done = 1 AND rejected = 0",
    "pending":  "final_done = 0 AND rejected = 0",
    "rejected": "rejected = 1",
    "active":   "rejected = 0",
}
# "Needs ..." stages are open work, so rejected contacts are left out of them.
STAGES = {
    "message":  "message_done = 0 AND rejected = 0",
    "followup": "message_done = 1 AND final_done = 0 AND rejected = 0",
    "call1":    "message_done = 1 AND call1_at IS NULL AND final_done = 0 AND rejected = 0",
    "call2":    "call1_at IS NOT NULL AND call2_at IS NULL AND final_done = 0 AND rejected = 0",
    "call3":    "call2_at IS NOT NULL AND call3_at IS NULL AND final_done = 0 AND rejected = 0",
    "final":    "call3_at IS NOT NULL AND final_done = 0 AND rejected = 0",
    "done1":    "call1_at IS NOT NULL",
    "done2":    "call2_at IS NOT NULL",
    "done3":    "call3_at IS NOT NULL",
}
UID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford base32 (no I, L, O, U)
MAX_REVIEW = 1000


def _uid():
    return "CT-" + "".join(secrets.choice(UID_ALPHABET) for _ in range(8))


def _err(msg, code=400):
    return jsonify(error=msg), code


def _body():
    return request.get_json(silent=True) or {}


def _serialize(r):
    out = {k: r[k] for k in ("id", "uid", "mobile")}
    # The short public ID. `uid` is the older internal key and stays as it was.
    out["code"] = "CT%03d" % r["contact_no"] if r["contact_no"] else r["uid"]
    out["message_done"] = bool(r["message_done"])
    out["final_done"] = bool(r["final_done"])
    out["rejected"] = bool(r["rejected"])
    for k in ("message_at", "call1_at", "call2_at", "call3_at", "final_at", "rejected_at", "created_at"):
        out[k] = dt_out(r[k])
    for k in ("call1_review", "call2_review", "call3_review"):
        out[k] = r[k]
    return out


def _stats(user_id):
    s = db.query(
        f"""SELECT COUNT(*) AS total,
                  COALESCE(SUM(message_done), 0) AS messaged,
                  COALESCE(SUM(CASE WHEN call1_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS call1,
                  COALESCE(SUM(CASE WHEN call2_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS call2,
                  COALESCE(SUM(CASE WHEN call3_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS call3,
                  COALESCE(SUM(CASE WHEN {FINAL_FILTERS["done"]} THEN 1 ELSE 0 END), 0) AS final,
                  COALESCE(SUM(rejected), 0) AS rejected,
                  COALESCE(SUM(CASE WHEN {STAGES["message"]} THEN 1 ELSE 0 END), 0) AS to_message,
                  COALESCE(SUM(CASE WHEN {STAGES["followup"]} THEN 1 ELSE 0 END), 0) AS followups
           FROM contacts WHERE user_id = %s""", (user_id,), one=True)
    s = {k: int(v or 0) for k, v in s.items()}
    s["pending"] = s["total"] - s["messaged"]
    return s


def _get_contact(user_id, cid):
    return db.query(f"SELECT {COLUMNS} FROM contacts WHERE id = %s AND user_id = %s",
                    (cid, user_id), one=True)


def _log(user_id, contact_id, action, detail, at):
    db.execute("INSERT INTO activity (user_id, contact_id, action, detail, occurred_at, created_at) "
               "VALUES (%s, %s, %s, %s, %s, %s)", (user_id, contact_id, action, detail, at, now_str()))


def _mutation_response(uid, cid):
    return jsonify(contact=_serialize(_get_contact(uid, cid)), stats=_stats(uid))


# --------------------------------------------------------------------------- read
@bp.get("/stats")
@login_required
def stats():
    return jsonify(_stats(current_user()["id"]))


@bp.get("/contacts")
@login_required
def list_contacts():
    uid = current_user()["id"]
    a = request.args
    where, params = ["user_id = %s"], [uid]

    q = (a.get("q") or "").strip()[:40]
    if q:
        code = re.fullmatch(r"CT\s*(\d*)", q.upper())
        digits = re.sub(r"\D", "", q)
        if code:                                        # "CT012" or "ct12": the contact ID
            if code[1].strip("0"):                      # (just "CT" or "CT0" is still being typed)
                where.append("contact_no = %s")
                params.append(int(code[1][-9:]))
        elif q.upper().startswith("CT-"):               # the long IDs used before CT001
            where.append("uid LIKE %s")
            params.append(q.upper().replace("%", "").replace("_", "") + "%")
        elif digits and not re.search(r"[A-Za-z]", q):  # part of a mobile number, or an ID number
            where.append("(mobile LIKE %s OR contact_no = %s)")
            params += ["%" + digits + "%", int(digits[-9:]) if len(digits) < 10 else 0]
        else:
            where.append("1 = 0")

    if a.get("msg") in ("done", "undone"):
        where.append("message_done = %s")
        params.append(1 if a["msg"] == "done" else 0)
    if a.get("final") in FINAL_FILTERS:
        where.append(FINAL_FILTERS[a["final"]])
    if a.get("stage") in STAGES:
        where.append(STAGES[a["stage"]])

    summary = None
    start = parse_day(a.get("from"))
    if start:
        lo, hi = day_range(start, parse_day(a.get("to")))
        field = a.get("field", "any")
        if field in DATE_FIELDS:
            where.append(f"({DATE_FIELDS[field]} >= %s AND {DATE_FIELDS[field]} < %s)")
            params += [lo, hi]
        else:
            where.append("(" + " OR ".join(f"({c} >= %s AND {c} < %s)" for c in DATE_FIELDS.values()) + ")")
            params += [lo, hi] * len(DATE_FIELDS)
        # How much activity happened in that window (across all of the user's contacts).
        row = db.query(
            "SELECT " + ", ".join(
                f"COALESCE(SUM(CASE WHEN {c} >= %s AND {c} < %s THEN 1 ELSE 0 END), 0) AS {k}"
                for k, c in DATE_FIELDS.items()) + " FROM contacts WHERE user_id = %s",
            [lo, hi] * len(DATE_FIELDS) + [uid], one=True)
        summary = {k: int(v or 0) for k, v in row.items()}

    order = {
        "newest": "created_at DESC, id DESC",
        "oldest": "created_at ASC, id ASC",
    }.get(a.get("sort"), "sort_order ASC, id ASC")

    per_page = min(max(a.get("per_page", 50, type=int), 10), 200)
    page = max(a.get("page", 1, type=int), 1)
    clause = " AND ".join(where)
    total = db.query(f"SELECT COUNT(*) AS n FROM contacts WHERE {clause}", params, one=True)["n"]
    pages = max((total + per_page - 1) // per_page, 1)
    page = min(page, pages)
    rows = db.query(f"SELECT {COLUMNS} FROM contacts WHERE {clause} ORDER BY {order} LIMIT %s OFFSET %s",
                    params + [per_page, (page - 1) * per_page])
    return jsonify(rows=[_serialize(r) for r in rows], total=int(total), page=page,
                   pages=pages, per_page=per_page, summary=summary)


@bp.get("/contacts/<int:cid>/history")
@login_required
def history(cid):
    uid = current_user()["id"]
    if not _get_contact(uid, cid):
        return _err("Contact not found.", 404)
    rows = db.query("SELECT action, detail, occurred_at, created_at FROM activity "
                    "WHERE contact_id = %s AND user_id = %s ORDER BY id DESC LIMIT 200", (cid, uid))
    return jsonify(items=[{"action": r["action"], "detail": r["detail"],
                           "at": dt_out(r["occurred_at"]), "logged": dt_out(r["created_at"])} for r in rows])


# --------------------------------------------------------------------------- write
@bp.post("/contacts/bulk")
@login_required
def bulk_add():
    uid = current_user()["id"]
    body = _body()
    text = body.get("text") or ""
    if not isinstance(text, str):
        return _err("Invalid input.")
    valid, invalid, dup_paste = parse_numbers(text)
    if len(valid) + len(invalid) > MAX_ENTRIES:
        return _err(f"Please paste at most {MAX_ENTRIES:,} numbers at a time.")

    existing = set()
    for i in range(0, len(valid), 500):
        chunk = valid[i:i + 500]
        marks = ",".join(["%s"] * len(chunk))
        existing.update(r["mobile"] for r in db.query(
            f"SELECT mobile FROM contacts WHERE user_id = %s AND mobile IN ({marks})", [uid] + chunk))
    fresh = [n for n in valid if n not in existing]
    result = dict(valid=len(valid), new=len(fresh), invalid=len(invalid), invalid_samples=invalid[:12],
                  duplicates_in_paste=dup_paste, already_saved=len(existing))
    if body.get("dry_run"):
        return jsonify(result)
    if not fresh:
        return jsonify(result | {"added": 0, "stats": _stats(uid)})

    now = now_str()
    sql = ("INSERT INTO contacts (user_id, uid, contact_no, mobile, sort_order, created_at, updated_at) "
           "VALUES (%s, %s, %s, %s, %s, %s, %s)")
    lock = " FOR UPDATE" if db.engine() == "mysql" else ""

    def reserve():
        """Lock the user's ID counter. Returns (last number used, first sort position)."""
        last = db.query("SELECT contact_seq AS n FROM users WHERE id = %s" + lock, (uid,), one=True)["n"]
        # New numbers go to the top of the custom order, keeping their pasted order.
        top = db.query("SELECT COALESCE(MIN(sort_order), 1) AS m FROM contacts WHERE user_id = %s",
                       (uid,), one=True)["m"]
        return int(last), int(top) - len(fresh)

    with db.transaction():
        last, base = reserve()
        try:
            db.executemany(sql, [(uid, _uid(), last + i + 1, n, base + i, now, now) for i, n in enumerate(fresh)])
            added = len(fresh)
        except Exception as exc:          # same number added in another tab, or a (very rare) uid clash
            if not db.is_integrity_error(exc):
                raise
            db.get_conn().rollback()
            last, base = reserve()
            added = 0
            for i, n in enumerate(fresh):
                for _attempt in range(3):
                    try:
                        db.execute(sql, (uid, _uid(), last + added + 1, n, base + i, now, now))
                        added += 1
                        break
                    except Exception as e2:
                        if not db.is_integrity_error(e2):
                            raise
                        if db.query("SELECT 1 AS x FROM contacts WHERE user_id = %s AND mobile = %s",
                                    (uid, n), one=True):
                            break
        db.execute("UPDATE users SET contact_seq = %s WHERE id = %s", (last + added, uid))
    return jsonify(result | {"added": added, "stats": _stats(uid)})


@bp.post("/contacts/<int:cid>/message")
@login_required
def set_message(cid):
    uid = current_user()["id"]
    c = _get_contact(uid, cid)
    if not c:
        return _err("Contact not found.", 404)
    body = _body()
    done = bool(body.get("done"))
    if done and not VALID_RE.fullmatch(c["mobile"]):
        return _err("This is not a valid mobile number, so it was not marked done.")
    at = parse_client_dt(body.get("at")) or now_str()
    if bool(c["message_done"]) != done:
        with db.transaction():
            db.execute("UPDATE contacts SET message_done = %s, message_at = %s, updated_at = %s "
                       "WHERE id = %s AND user_id = %s",
                       (1 if done else 0, at if done else None, now_str(), cid, uid))
            _log(uid, cid, "message_done" if done else "message_undone",
                 None if done else f"was done {dt_out(c['message_at']) or ''}".strip(), at)
    return _mutation_response(uid, cid)


@bp.post("/contacts/<int:cid>/review")
@login_required
def set_review(cid):
    uid = current_user()["id"]
    c = _get_contact(uid, cid)
    if not c:
        return _err("Contact not found.", 404)
    body = _body()
    n = body.get("call")
    if n not in (1, 2, 3):
        return _err("Choose the 1st, 2nd or 3rd call.")
    text = body.get("text")
    text = text.strip() if isinstance(text, str) else ""
    if len(text) > MAX_REVIEW:
        return _err(f"Reviews can be at most {MAX_REVIEW} characters.")
    at = parse_client_dt(body.get("at"))
    if text and not at:
        return _err("Enter a valid date and time for this call.")
    col, at_col = f"call{n}_review", f"call{n}_at"
    if text == (c[col] or "") and (dt_out(c[at_col]) == at or not text):
        return _mutation_response(uid, cid)
    with db.transaction():
        db.execute(f"UPDATE contacts SET {col} = %s, {at_col} = %s, updated_at = %s "
                   "WHERE id = %s AND user_id = %s",
                   (text or None, at if text else None, now_str(), cid, uid))
        if text:
            _log(uid, cid, f"call{n}", text, at)
        else:
            _log(uid, cid, f"call{n}_cleared", c[col], now_str())
    return _mutation_response(uid, cid)


@bp.post("/contacts/<int:cid>/final")
@login_required
def set_final(cid):
    uid = current_user()["id"]
    c = _get_contact(uid, cid)
    if not c:
        return _err("Contact not found.", 404)
    body = _body()
    done = bool(body.get("done"))
    at = parse_client_dt(body.get("at")) or now_str()
    if bool(c["final_done"]) != done:
        with db.transaction():
            db.execute("UPDATE contacts SET final_done = %s, final_at = %s, updated_at = %s "
                       "WHERE id = %s AND user_id = %s",
                       (1 if done else 0, at if done else None, now_str(), cid, uid))
            _log(uid, cid, "final_done" if done else "final_reopened", None, at)
            if done and c["rejected"]:       # choosing Final Done replaces a rejection
                _set_rejected(uid, cid, False, at)
    elif done and c["rejected"]:
        with db.transaction():
            _set_rejected(uid, cid, False, at)
    return _mutation_response(uid, cid)


def _set_rejected(uid, cid, rejected, at):
    db.execute("UPDATE contacts SET rejected = %s, rejected_at = %s, updated_at = %s "
               "WHERE id = %s AND user_id = %s",
               (1 if rejected else 0, at if rejected else None, now_str(), cid, uid))
    _log(uid, cid, "rejected" if rejected else "unrejected", None, at)


@bp.post("/contacts/<int:cid>/reject")
@login_required
def set_reject(cid):
    uid = current_user()["id"]
    c = _get_contact(uid, cid)
    if not c:
        return _err("Contact not found.", 404)
    body = _body()
    rejected = body.get("rejected")
    if not isinstance(rejected, bool):
        return _err("Invalid input.")
    if bool(c["rejected"]) != rejected:
        with db.transaction():
            _set_rejected(uid, cid, rejected, parse_client_dt(body.get("at")) or now_str())
    return _mutation_response(uid, cid)


@bp.delete("/contacts/<int:cid>")
@login_required
def delete_contact(cid):
    uid = current_user()["id"]
    with db.transaction():
        _, count = db.execute("DELETE FROM contacts WHERE id = %s AND user_id = %s", (cid, uid))
    if not count:
        return _err("Contact not found.", 404)
    return jsonify(ok=True, stats=_stats(uid))


@bp.post("/contacts/shuffle")
@login_required
def shuffle():
    """Give every contact a new random position. IDs, statuses and reviews are untouched."""
    uid = current_user()["id"]
    with db.transaction():
        if db.engine() == "mysql":
            try:
                db.execute(
                    "UPDATE /*+ NO_MERGE(t) */ contacts c JOIN ("
                    "  SELECT id, ROW_NUMBER() OVER (ORDER BY RAND()) AS rn FROM contacts WHERE user_id = %s"
                    ") t ON c.id = t.id SET c.sort_order = t.rn WHERE c.user_id = %s", (uid, uid))
            except Exception:
                _shuffle_python(uid)
        else:
            db.execute(
                "UPDATE contacts SET sort_order = t.rn FROM ("
                "  SELECT id, ROW_NUMBER() OVER (ORDER BY random()) AS rn FROM contacts WHERE user_id = %s"
                ") AS t WHERE contacts.id = t.id AND contacts.user_id = %s", (uid, uid))
    return jsonify(ok=True)


def _shuffle_python(uid):
    ids = [r["id"] for r in db.query("SELECT id FROM contacts WHERE user_id = %s", (uid,))]
    order = list(range(1, len(ids) + 1))
    secrets.SystemRandom().shuffle(order)
    db.executemany("UPDATE contacts SET sort_order = %s WHERE id = %s AND user_id = %s",
                   [(o, i, uid) for o, i in zip(order, ids)])
