import re
import secrets

from flask import Blueprint, jsonify, request

from . import db
from .auth import current_user, login_required
from .numbers import MAX_ENTRIES, VALID_RE, parse_numbers
from .util import clean_text, day_range, dt_out, now_str, parse_client_dt, parse_day

bp = Blueprint("api", __name__, url_prefix="/api")

COLUMNS = ("id, uid, contact_code, mobile_number, message_status, message_completed_at, "
           "call1_review, call1_at, call2_review, call2_at, call3_review, call3_at, "
           "final_status, final_completed_at, is_rejected, rejected_at, created_at, resume_status, resume_received_at, candidate_name")
DATE_FIELDS = {
    "created": "created_at", "message": "message_completed_at", "call1": "call1_at",
    "call2": "call2_at", "call3": "call3_at", "final": "final_completed_at",
    "rejected": "rejected_at", "resume": "resume_received_at",
}
REVIEW_TYPES = {1: "FIRST", 2: "SECOND", 3: "THIRD"}
# `is_rejected` overrides the final status while it is set; the fields underneath are kept,
# so undoing a rejection restores exactly what was there before.
FINAL_FILTERS = {
    "done":     "final_status = 'DONE' AND NOT is_rejected",
    "pending":  "final_status = 'PENDING' AND NOT is_rejected",
    "rejected": "is_rejected",
    "active":   "NOT is_rejected",
}
# "Needs ..." stages are open work, so rejected contacts are left out of them.
STAGES = {
    "message":  "message_status = 'UNDONE' AND NOT is_rejected",
    "followup": "message_status = 'DONE' AND final_status = 'PENDING' AND NOT is_rejected",
    "call1":    "message_status = 'DONE' AND call1_at IS NULL AND final_status = 'PENDING' AND NOT is_rejected",
    "call2":    "call1_at IS NOT NULL AND call2_at IS NULL AND final_status = 'PENDING' AND NOT is_rejected",
    "call3":    "call2_at IS NOT NULL AND call3_at IS NULL AND final_status = 'PENDING' AND NOT is_rejected",
    "final":    "call3_at IS NOT NULL AND final_status = 'PENDING' AND NOT is_rejected",
    "done1":    "call1_at IS NOT NULL",
    "done2":    "call2_at IS NOT NULL",
    "done3":    "call3_at IS NOT NULL",
}
RESUME_FILTERS = {"pending": "resume_status = 'PENDING'", "done": "resume_status = 'DONE'"}
SORTS = {
    "newest": "created_at DESC, id DESC",
    "oldest": "created_at ASC, id ASC",
    "resume_newest": "resume_received_at DESC NULLS LAST, sort_order ASC, id ASC",
    "resume_oldest": "resume_received_at ASC NULLS LAST, sort_order ASC, id ASC",
    "resume_pending": "resume_status DESC, sort_order ASC, id ASC",      # 'PENDING' sorts after 'DONE'
    "resume_done": "resume_status ASC, sort_order ASC, id ASC",
}
MAX_TITLE, MAX_TEMPLATE, MAX_NAME = 80, 2000, 100
MESSAGE_VIA = {"copy": "Number copied", "whatsapp": "WhatsApp opened"}      # shown in the history
UID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford base32 (no I, L, O, U)
MAX_REVIEW = 1000


def _uid():
    return "CT-" + "".join(secrets.choice(UID_ALPHABET) for _ in range(8))


def _err(msg, code=400):
    return jsonify(error=msg), code


def _body():
    return request.get_json(silent=True) or {}


def _code(number):
    return "CT%03d" % number


def _serialize(r):
    """A contact_overview row as the browser expects it."""
    return {
        "id": r["id"], "uid": r["uid"], "code": r["contact_code"], "mobile": r["mobile_number"],
        "message_done": r["message_status"] == "DONE", "message_at": dt_out(r["message_completed_at"]),
        "call1_review": r["call1_review"], "call1_at": dt_out(r["call1_at"]),
        "call2_review": r["call2_review"], "call2_at": dt_out(r["call2_at"]),
        "call3_review": r["call3_review"], "call3_at": dt_out(r["call3_at"]),
        "final_done": r["final_status"] == "DONE", "final_at": dt_out(r["final_completed_at"]),
        "rejected": r["is_rejected"], "rejected_at": dt_out(r["rejected_at"]),
        "created_at": dt_out(r["created_at"]),
        "resume_done": r["resume_status"] == "DONE", "resume_at": dt_out(r["resume_received_at"]),
        "name": r["candidate_name"],
    }


def _stats(user_id):
    return db.query(
        f"""SELECT * FROM
              (SELECT COUNT(*) AS total,
                      COUNT(*) FILTER (WHERE message_status = 'DONE') AS messaged,
                      COUNT(*) FILTER (WHERE message_status = 'UNDONE') AS pending,
                      COUNT(*) FILTER (WHERE {FINAL_FILTERS["done"]}) AS final,
                      COUNT(*) FILTER (WHERE is_rejected) AS rejected,
                      COUNT(*) FILTER (WHERE {STAGES["message"]}) AS to_message,
                      COUNT(*) FILTER (WHERE {STAGES["followup"]}) AS followups,
                      COUNT(*) FILTER (WHERE resume_status = 'DONE') AS resume_done,
                      COUNT(*) FILTER (WHERE resume_status = 'PENDING') AS resume_pending
               FROM contacts WHERE user_id = %s) c,
              (SELECT COUNT(*) FILTER (WHERE review_type = 'FIRST') AS call1,
                      COUNT(*) FILTER (WHERE review_type = 'SECOND') AS call2,
                      COUNT(*) FILTER (WHERE review_type = 'THIRD') AS call3
               FROM call_reviews WHERE user_id = %s) r""",
        (user_id, user_id), one=True)


def _get_contact(user_id, cid):
    return db.query(f"SELECT {COLUMNS} FROM contact_overview WHERE id = %s AND user_id = %s",
                    (cid, user_id), one=True)


def _log(user_id, contact_id, action, detail, at):
    db.execute("INSERT INTO contact_activity (user_id, contact_id, action_type, detail, occurred_at, created_at) "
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

    q = clean_text(a.get("q") or "")[:40]
    if q:
        code = re.fullmatch(r"CT\s*(\d*)", q.upper())
        digits = re.sub(r"\D", "", q)
        if code:                                        # "CT012" or "ct12": the contact ID
            if code[1].strip("0"):                      # (just "CT" or "CT0" is still being typed)
                where.append("contact_code = %s")
                params.append(_code(int(code[1][-9:])))
        elif q.upper().startswith("CT-"):               # the long IDs used before CT001
            where.append("uid LIKE %s")
            params.append(q.upper().replace("%", "").replace("_", "") + "%")
        elif digits and not re.search(r"[A-Za-z]", q):  # part of a mobile number, or an ID number
            where.append("(mobile_number LIKE %s OR contact_code = %s)")
            params += ["%" + digits + "%", _code(int(digits)) if len(digits) < 10 else ""]
        elif re.search(r"[^\W\d_]", q) and not digits:   # letters: part of the candidate's name
            where.append("candidate_name ILIKE %s")
            words = " ".join(q.split())
            params.append("%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        else:
            where.append("false")

    if a.get("msg") in ("done", "undone"):
        where.append("message_status = %s")
        params.append(a["msg"].upper())
    if a.get("resume") in RESUME_FILTERS:
        where.append(RESUME_FILTERS[a["resume"]])
    if a.get("final") in FINAL_FILTERS:
        where.append(FINAL_FILTERS[a["final"]])
    if a.get("stage") in STAGES:
        where.append(STAGES[a["stage"]])

    summary = None
    start = parse_day(a.get("from"))
    if start:
        end = parse_day(a.get("to"))
        if end and end < start:
            return _err("The end date is before the start date.")
        lo, hi = day_range(start, end)
        field = a.get("field", "any")
        if field in DATE_FIELDS:
            where.append(f"({DATE_FIELDS[field]} >= %s AND {DATE_FIELDS[field]} < %s)")
            params += [lo, hi]
        else:
            where.append("(" + " OR ".join(f"({c} >= %s AND {c} < %s)" for c in DATE_FIELDS.values()) + ")")
            params += [lo, hi] * len(DATE_FIELDS)
        # How much activity happened in that window (across all of the user's contacts).
        summary = db.query(
            "SELECT " + ", ".join(
                f"COUNT(*) FILTER (WHERE {c} >= %s AND {c} < %s) AS {k}"
                for k, c in DATE_FIELDS.items()) + " FROM contact_overview WHERE user_id = %s",
            [lo, hi] * len(DATE_FIELDS) + [uid], one=True)

    order = SORTS.get(a.get("sort"), "sort_order ASC, id ASC")

    per_page = min(max(a.get("per_page", 50, type=int), 10), 200)
    page = max(a.get("page", 1, type=int), 1)
    clause = " AND ".join(where)
    total = db.query(f"SELECT COUNT(*) AS n FROM contact_overview WHERE {clause}", params, one=True)["n"]
    pages = max((total + per_page - 1) // per_page, 1)
    page = min(page, pages)
    rows = db.query(f"SELECT {COLUMNS} FROM contact_overview WHERE {clause} ORDER BY {order} LIMIT %s OFFSET %s",
                    params + [per_page, (page - 1) * per_page])
    return jsonify(rows=[_serialize(r) for r in rows], total=total, page=page,
                   pages=pages, per_page=per_page, summary=summary)


@bp.get("/contacts/<int:cid>/history")
@login_required
def history(cid):
    uid = current_user()["id"]
    if not _get_contact(uid, cid):
        return _err("Contact not found.", 404)
    rows = db.query("SELECT action_type, detail, occurred_at, created_at FROM contact_activity "
                    "WHERE contact_id = %s AND user_id = %s ORDER BY id DESC LIMIT 200", (cid, uid))
    return jsonify(items=[{"action": r["action_type"], "detail": r["detail"],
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

    def unsaved():
        have = {r["mobile_number"] for r in db.query(
            "SELECT mobile_number FROM contacts WHERE user_id = %s AND mobile_number = ANY(%s)", (uid, valid))}
        return [n for n in valid if n not in have]

    fresh = unsaved()
    result = dict(valid=len(valid), new=len(fresh), invalid=len(invalid), invalid_samples=invalid[:12],
                  duplicates_in_paste=dup_paste, already_saved=len(valid) - len(fresh))
    if body.get("dry_run"):
        return jsonify(result)
    if not fresh:
        return jsonify(result | {"added": 0, "stats": _stats(uid)})

    for attempt in range(3):
        try:
            with db.transaction():
                added = _insert_contacts(uid, unsaved)
            break
        except db.UniqueViolation:          # two random long IDs were equal (about one in a trillion)
            if attempt == 2:
                raise
    return jsonify(result | {"added": added, "stats": _stats(uid)})


def _insert_contacts(uid, unsaved):
    # Locking the user's row makes simultaneous adds wait their turn, so CT numbers cannot clash.
    last = db.query("SELECT contact_seq FROM users WHERE id = %s FOR UPDATE", (uid,), one=True)["contact_seq"]
    fresh = unsaved()                       # again under the lock: another tab may just have saved some
    if not fresh:
        return 0
    # New numbers go to the top of the custom order, keeping their pasted order.
    top = db.query("SELECT COALESCE(MIN(sort_order), 1) AS m FROM contacts WHERE user_id = %s",
                   (uid,), one=True)["m"]
    now = now_str()
    db.execute("INSERT INTO contacts (user_id, uid, contact_code, mobile_number, sort_order, created_at, updated_at) "
               "SELECT %s, t.uid, t.code, t.mobile, %s + t.n, %s::timestamp, %s::timestamp "
               "FROM unnest(%s::text[], %s::text[], %s::text[]) WITH ORDINALITY AS t (uid, code, mobile, n) "
               "ORDER BY t.n",
               (uid, top - len(fresh) - 1, now, now, [_uid() for _ in fresh],
                [_code(last + i) for i in range(1, len(fresh) + 1)], fresh))
    db.execute("UPDATE users SET contact_seq = %s WHERE id = %s", (last + len(fresh), uid))
    return len(fresh)


@bp.post("/contacts/<int:cid>/message")
@login_required
def set_message(cid):
    uid = current_user()["id"]
    c = _get_contact(uid, cid)
    if not c:
        return _err("Contact not found.", 404)
    body = _body()
    done = bool(body.get("done"))
    if done and not VALID_RE.fullmatch(c["mobile_number"]):
        return _err("This is not a valid mobile number, so it was not marked done.")
    at = parse_client_dt(body.get("at")) or now_str()
    status = "DONE" if done else "UNDONE"
    with db.transaction():
        # Changes the row only if the status really differs, so a double click logs one entry.
        if db.execute("UPDATE contacts SET message_status = %s, message_completed_at = %s, updated_at = %s "
                      "WHERE id = %s AND user_id = %s AND message_status <> %s",
                      (status, at if done else None, now_str(), cid, uid, status)):
            _log(uid, cid, "message_done" if done else "message_undone",
                 _via(body) if done
                 else f"was done {dt_out(c['message_completed_at']) or ''}".strip(), at)
    return _mutation_response(uid, cid)


def _via(body):
    """History detail for a message marked done: how it was done, and with which saved message."""
    via = MESSAGE_VIA.get(str(body.get("via")))
    title = body.get("template")
    if via and isinstance(title, str) and clean_text(title):
        via += f": {clean_text(title)[:MAX_TITLE]}"
    return via


@bp.post("/contacts/<int:cid>/resume")
@login_required
def set_resume(cid):
    uid = current_user()["id"]
    if not _get_contact(uid, cid):
        return _err("Contact not found.", 404)
    body = _body()
    done = body.get("done")
    if not isinstance(done, bool):
        return _err("Invalid resume status.")
    at = parse_client_dt(body.get("at")) or now_str()
    status = "DONE" if done else "PENDING"
    with db.transaction():
        # Only a real change is saved and logged, so a repeated click keeps the first time.
        if db.execute("UPDATE contacts SET resume_status = %s, resume_received_at = %s, updated_at = %s "
                      "WHERE id = %s AND user_id = %s AND resume_status <> %s",
                      (status, at if done else None, now_str(), cid, uid, status)):
            _log(uid, cid, "resume_done" if done else "resume_pending", None, at)
    return _mutation_response(uid, cid)


@bp.post("/contacts/<int:cid>/name")
@login_required
def set_name(cid):
    uid = current_user()["id"]
    c = _get_contact(uid, cid)
    if not c:
        return _err("Contact not found.", 404)
    name = _body().get("name")
    if name is not None and not isinstance(name, str):
        return _err("Invalid name.")
    name = " ".join(clean_text(name or "").split()) or None
    if name and len(name) > MAX_NAME:
        return _err(f"The name can be at most {MAX_NAME} characters.")
    now = now_str()
    with db.transaction():
        if db.execute("UPDATE contacts SET candidate_name = %s, updated_at = %s "
                      "WHERE id = %s AND user_id = %s AND candidate_name IS DISTINCT FROM %s",
                      (name, now, cid, uid, name)):
            _log(uid, cid, "name_set" if name else "name_cleared", name or c["candidate_name"], now)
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
    if not isinstance(n, int) or n not in REVIEW_TYPES:
        return _err("Choose the 1st, 2nd or 3rd call.")
    text = body.get("text")
    text = clean_text(text) if isinstance(text, str) else ""
    if len(text) > MAX_REVIEW:
        return _err(f"Reviews can be at most {MAX_REVIEW} characters.")
    at = parse_client_dt(body.get("at"))
    if text and not at:
        return _err("Enter a valid date and time for this call.")
    col, at_col = f"call{n}_review", f"call{n}_at"
    if text == (c[col] or "") and (dt_out(c[at_col]) == at or not text):
        return _mutation_response(uid, cid)
    now = now_str()
    with db.transaction():
        if text:
            db.execute("INSERT INTO call_reviews "
                       "(contact_id, user_id, review_type, review_text, reviewed_at, created_at, updated_at) "
                       "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (contact_id, review_type) DO UPDATE "
                       "SET review_text = EXCLUDED.review_text, reviewed_at = EXCLUDED.reviewed_at, "
                       "updated_at = EXCLUDED.updated_at",
                       (cid, uid, REVIEW_TYPES[n], text, at, now, now))
            _log(uid, cid, f"call{n}", text, at)
        else:
            db.execute("DELETE FROM call_reviews WHERE contact_id = %s AND user_id = %s AND review_type = %s",
                       (cid, uid, REVIEW_TYPES[n]))
            _log(uid, cid, f"call{n}_cleared", c[col], now)
        db.execute("UPDATE contacts SET updated_at = %s WHERE id = %s AND user_id = %s", (now, cid, uid))
    return _mutation_response(uid, cid)


@bp.post("/contacts/<int:cid>/final")
@login_required
def set_final(cid):
    uid = current_user()["id"]
    if not _get_contact(uid, cid):
        return _err("Contact not found.", 404)
    body = _body()
    done = bool(body.get("done"))
    at = parse_client_dt(body.get("at")) or now_str()
    status = "DONE" if done else "PENDING"
    with db.transaction():
        if db.execute("UPDATE contacts SET final_status = %s, final_completed_at = %s, updated_at = %s "
                      "WHERE id = %s AND user_id = %s AND final_status <> %s",
                      (status, at if done else None, now_str(), cid, uid, status)):
            _log(uid, cid, "final_done" if done else "final_reopened", None, at)
        if done:                             # choosing Final Done replaces a rejection
            _set_rejected(uid, cid, False, at)
    return _mutation_response(uid, cid)


def _set_rejected(uid, cid, rejected, at):
    if db.execute("UPDATE contacts SET is_rejected = %s, rejected_at = %s, updated_at = %s "
                  "WHERE id = %s AND user_id = %s AND is_rejected <> %s",
                  (rejected, at if rejected else None, now_str(), cid, uid, rejected)):
        _log(uid, cid, "rejected" if rejected else "unrejected", None, at)


@bp.post("/contacts/<int:cid>/reject")
@login_required
def set_reject(cid):
    uid = current_user()["id"]
    if not _get_contact(uid, cid):
        return _err("Contact not found.", 404)
    body = _body()
    rejected = body.get("rejected")
    if not isinstance(rejected, bool):
        return _err("Invalid input.")
    with db.transaction():
        _set_rejected(uid, cid, rejected, parse_client_dt(body.get("at")) or now_str())
    return _mutation_response(uid, cid)


@bp.delete("/contacts/<int:cid>")
@login_required
def delete_contact(cid):
    uid = current_user()["id"]
    with db.transaction():
        count = db.execute("DELETE FROM contacts WHERE id = %s AND user_id = %s", (cid, uid))
    if not count:
        return _err("Contact not found.", 404)
    return jsonify(ok=True, stats=_stats(uid))


@bp.post("/contacts/shuffle")
@login_required
def shuffle():
    """Give every contact a new random position. IDs, statuses and reviews are untouched."""
    uid = current_user()["id"]
    with db.transaction():
        db.execute(
            "UPDATE contacts SET sort_order = t.rn FROM ("
            "  SELECT id, ROW_NUMBER() OVER (ORDER BY random()) AS rn FROM contacts WHERE user_id = %s"
            ") AS t WHERE contacts.id = t.id AND contacts.user_id = %s", (uid, uid))
    return jsonify(ok=True)


# --------------------------------------------------------------------------- default WhatsApp messages
TEMPLATE_COLUMNS = "id, title, message_content, is_active, created_at, updated_at"


def _template_out(r):
    return {"id": r["id"], "title": r["title"], "content": r["message_content"], "active": r["is_active"],
            "created_at": dt_out(r["created_at"]), "updated_at": dt_out(r["updated_at"])}


def _templates(uid):
    rows = db.query(f"SELECT {TEMPLATE_COLUMNS} FROM message_templates WHERE user_id = %s "
                    "ORDER BY created_at, id", (uid,))
    return [_template_out(r) for r in rows]


def _template_fields(body, partial=False):
    """Validated column values from the request, or an error message."""
    out = {}
    for key, column, limit, name in (("title", "title", MAX_TITLE, "title"),
                                     ("content", "message_content", MAX_TEMPLATE, "message")):
        if key not in body and partial:
            continue
        value = body.get(key)
        value = clean_text(value) if isinstance(value, str) else ""
        if not value:
            return None, f"Enter a {name}."
        if len(value) > limit:
            return None, f"The {name} can be at most {limit:,} characters."
        out[column] = value
    if "active" in body:
        if not isinstance(body["active"], bool):
            return None, "Invalid input."
        out["is_active"] = body["active"]
    if not out:
        return None, "Nothing to change."
    return out, None


@bp.get("/templates")
@login_required
def list_templates():
    return jsonify(items=_templates(current_user()["id"]))


@bp.post("/templates")
@login_required
def create_template():
    uid = current_user()["id"]
    fields, error = _template_fields(_body())
    if error:
        return _err(error)
    now = now_str()
    try:
        with db.transaction():
            db.execute("INSERT INTO message_templates (user_id, title, message_content, is_active, created_at, updated_at) "
                       "VALUES (%s, %s, %s, %s, %s, %s)",
                       (uid, fields["title"], fields["message_content"], fields.get("is_active", True), now, now))
    except db.UniqueViolation:
        return _err("You already have a message with this title.")
    return jsonify(items=_templates(uid)), 201


@bp.put("/templates/<int:tid>")
@login_required
def update_template(tid):
    uid = current_user()["id"]
    fields, error = _template_fields(_body(), partial=True)
    if error:
        return _err(error)
    sets = ", ".join(f"{column} = %s" for column in fields)     # column names come from the code above
    try:
        with db.transaction():
            changed = db.execute(f"UPDATE message_templates SET {sets}, updated_at = %s WHERE id = %s AND user_id = %s",
                                 [*fields.values(), now_str(), tid, uid])
    except db.UniqueViolation:
        return _err("You already have a message with this title.")
    if not changed:
        return _err("Message not found.", 404)
    return jsonify(items=_templates(uid))


@bp.delete("/templates/<int:tid>")
@login_required
def delete_template(tid):
    uid = current_user()["id"]
    with db.transaction():
        changed = db.execute("DELETE FROM message_templates WHERE id = %s AND user_id = %s", (tid, uid))
    if not changed:
        return _err("Message not found.", 404)
    return jsonify(items=_templates(uid))
