"""Tests against a real PostgreSQL server.

    TEST_DATABASE_URL=postgresql://postgres:PASSWORD@localhost:5432/postgres
    python -m unittest discover -s tests -v

The login needs CREATEDB and CREATEROLE. The tests create their own temporary database on that server
and drop it at the end; DATABASE_URL and existing databases are never touched.
"""
import os
import re
import secrets
import sys
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import psycopg
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import calltrack                                                     # noqa: E402
from calltrack import auth, create_app, db                           # noqa: E402
from calltrack.numbers import parse_numbers                          # noqa: E402

calltrack.load_env()
SERVER = os.environ.get("TEST_DATABASE_URL")
TEST_DB = "calltrack_test_" + secrets.token_hex(4)


def setUpModule():
    if SERVER:
        with psycopg.connect(SERVER, autocommit=True) as conn:
            conn.execute(f"CREATE DATABASE {TEST_DB}")


def tearDownModule():
    if SERVER:
        with psycopg.connect(SERVER, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE {TEST_DB} WITH (FORCE)")


class NumberParsingTest(unittest.TestCase):
    def test_mixed_separators_prefixes_and_spaces(self):
        text = "7058542189\n7058543502, 7058630944; +91 72047 46347\n091-98765-43210\n917058542189"
        valid, invalid, dup = parse_numbers(text)
        self.assertEqual(valid, ["7058542189", "7058543502", "7058630944", "7204746347"])
        self.assertEqual(invalid, ["091-98765-43210"])   # 0 + 91 + 10 digits is ambiguous → rejected
        self.assertEqual(dup, 1)

    def test_space_separated_on_one_line(self):
        valid, invalid, _ = parse_numbers("7058542189 7058543502   12345")
        self.assertEqual(valid, ["7058542189", "7058543502"])
        self.assertEqual(invalid, ["12345"])

    def test_rejects_bad_numbers(self):
        valid, invalid, _ = parse_numbers("5058542189\n70585421\nabcdefghij\n70585421899")
        self.assertEqual(valid, [])
        self.assertEqual(len(invalid), 4)


class ConfigTest(unittest.TestCase):
    def test_missing_or_placeholder_settings_are_named(self):
        for name in ("DATABASE_URL", "SECRET_KEY"):
            for value in ("", "YOUR_VALUE"):
                env = {"DATABASE_URL": "postgresql://u:p@localhost/db", "SECRET_KEY": "x", name: value}
                with mock.patch.dict(os.environ, env), self.assertRaisesRegex(db.ConfigError, name):
                    create_app()

    def test_errors_never_contain_the_password(self):
        for url in ("postgresql://u:s3cret@host:bad/db", "postgresql://u:s3cret#x@host/db", "s3cret",
                    "postgresql://u:s3cret@127.0.0.1:1/db"):
            with self.assertRaises(db.ConfigError) as caught:
                db.migrate(url)
            self.assertNotIn("s3cret", str(caught.exception))

    def test_remote_connections_use_ssl(self):
        remote = "postgresql://postgres.ref:p%40ss@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
        params = db.connection_params(remote)
        self.assertEqual((params["sslmode"], params["password"], params["port"]), ("require", "p@ss", "6543"))
        self.assertIsNone(params["prepare_threshold"])
        self.assertEqual(db.connection_params(remote + "?sslmode=verify-full")["sslmode"], "verify-full")
        self.assertNotIn("sslmode", db.connection_params("postgresql://u:p@localhost/db"))


@unittest.skipUnless(SERVER, "set TEST_DATABASE_URL to run the database tests")
class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = make_conninfo(SERVER, dbname=TEST_DB)
        cls.app = create_app({"DATABASE_URL": cls.url, "SECRET_KEY": "test", "SESSION_COOKIE_SECURE": False})
        cls.admin = psycopg.connect(cls.url, autocommit=True)         # sees everything, like the owner

    @classmethod
    def tearDownClass(cls):
        cls.admin.close()
        cls.app.extensions["db_pool"].close()

    def setUp(self):
        self.admin.execute("TRUNCATE users RESTART IDENTITY CASCADE")
        auth._FAILS.clear()
        self.c = self.app.test_client()

    # helpers ---------------------------------------------------------------
    def csrf(self, client=None):
        client = client or self.c
        html = client.get("/login").get_data(as_text=True)
        m = re.search(r'name="csrf-token" content="([^"]+)"', html)
        if m:
            return m.group(1)
        html = client.get("/").get_data(as_text=True)
        return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)

    def register(self, username="alice", password="password123", client=None):
        client = client or self.c
        tok = self.csrf(client)
        return client.post("/register", data={"username": username, "password": password,
                                              "confirm": password, "csrf_token": tok})

    def api(self, method, path, json=None, client=None):
        client = client or self.c
        html = client.get("/").get_data(as_text=True)
        tok = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
        return client.open(path, method=method, json=json, headers={"X-CSRF-Token": tok})

    # auth ------------------------------------------------------------------
    def test_requires_login(self):
        self.assertEqual(self.c.get("/").status_code, 302)
        self.assertEqual(self.c.get("/api/contacts").status_code, 401)

    def test_register_login_logout_and_unique_username(self):
        self.assertEqual(self.register().status_code, 302)
        self.assertEqual(self.c.get("/").status_code, 200)
        tok = self.csrf()
        self.c.post("/logout", data={"csrf_token": tok})
        self.assertEqual(self.c.get("/").status_code, 302)
        r = self.register("ALICE")             # usernames are case-insensitive
        self.assertIn("already taken", r.get_data(as_text=True))
        tok = self.csrf()
        bad = self.c.post("/login", data={"username": "alice", "password": "nope", "csrf_token": tok})
        self.assertIn("Incorrect username or password", bad.get_data(as_text=True))
        ok = self.c.post("/login", data={"username": "alice", "password": "password123", "csrf_token": tok})
        self.assertEqual(ok.status_code, 302)

    def test_register_validation(self):
        tok = self.csrf()
        r = self.c.post("/register", data={"username": "bo", "password": "password123",
                                           "confirm": "password123", "csrf_token": tok})
        self.assertIn("Username must be", r.get_data(as_text=True))
        r = self.c.post("/register", data={"username": "bob", "password": "password123",
                                           "confirm": "password124", "csrf_token": tok})
        self.assertIn("do not match", r.get_data(as_text=True))

    def test_csrf_required(self):
        self.register()
        r = self.c.post("/api/contacts/bulk", json={"text": "7058542189"})
        self.assertEqual(r.status_code, 400)

    def test_password_is_hashed(self):
        self.register()
        stored = self.admin.execute("SELECT password_hash FROM users WHERE username = 'alice'").fetchone()[0]
        self.assertNotIn("password123", stored)
        self.assertTrue(stored.startswith(("scrypt:", "pbkdf2:")))

    # contacts ----------------------------------------------------------------
    def test_bulk_add_dry_run_duplicates_and_uids(self):
        self.register()
        r = self.api("POST", "/api/contacts/bulk", {"text": "7058542189\n7058543502\nbad\n7058542189", "dry_run": True}).get_json()
        self.assertEqual((r["new"], r["invalid"], r["duplicates_in_paste"]), (2, 1, 1))
        r = self.api("POST", "/api/contacts/bulk", {"text": "7058542189\n7058543502"}).get_json()
        self.assertEqual(r["added"], 2)
        r = self.api("POST", "/api/contacts/bulk", {"text": "7058542189, 7058630944"}).get_json()
        self.assertEqual((r["added"], r["already_saved"]), (1, 1))
        rows = self.api("GET", "/api/contacts").get_json()["rows"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["mobile"], "7058630944")      # newest paste on top
        uids = {x["uid"] for x in rows}
        self.assertEqual(len(uids), 3)
        self.assertTrue(all(re.fullmatch(r"CT-[0-9A-Z]{8}", u) for u in uids))

    def test_message_review_final_and_history(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189"})
        c = self.api("GET", "/api/contacts").get_json()["rows"][0]
        r = self.api("POST", f"/api/contacts/{c['id']}/message", {"done": True, "at": "2026-12-15T10:30:00"}).get_json()
        self.assertTrue(r["contact"]["message_done"])
        self.assertEqual(r["contact"]["message_at"], "2026-12-15 10:30:00")
        self.assertEqual(r["stats"]["messaged"], 1)
        r = self.api("POST", f"/api/contacts/{c['id']}/message", {"done": False}).get_json()
        self.assertFalse(r["contact"]["message_done"])
        self.assertIsNone(r["contact"]["message_at"])

        r = self.api("POST", f"/api/contacts/{c['id']}/review", {"call": 1, "text": "Will contact later.", "at": "2026-12-15T11:00"}).get_json()
        self.assertEqual(r["contact"]["call1_review"], "Will contact later.")
        self.assertEqual(r["contact"]["call1_at"], "2026-12-15 11:00:00")
        r = self.api("POST", f"/api/contacts/{c['id']}/review", {"call": 1, "text": "Interested. Will confirm.", "at": "2026-12-16T09:15"}).get_json()
        self.assertEqual(r["stats"]["call1"], 1)
        bad = self.api("POST", f"/api/contacts/{c['id']}/review", {"call": 4, "text": "x", "at": "2026-12-16T09:15"})
        self.assertEqual(bad.status_code, 400)

        r = self.api("POST", f"/api/contacts/{c['id']}/final", {"done": True, "at": "2026-12-17T12:00"}).get_json()
        self.assertTrue(r["contact"]["final_done"])
        hist = self.api("GET", f"/api/contacts/{c['id']}/history").get_json()["items"]
        actions = [h["action"] for h in hist]
        self.assertEqual(actions, ["final_done", "call1", "call1", "message_undone", "message_done"])
        self.assertEqual(hist[2]["detail"], "Will contact later.")   # earlier review preserved

    def test_filters_and_date_activity(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189\n7058543502\n7058630944"})
        rows = self.api("GET", "/api/contacts").get_json()["rows"]
        a, b, _c = rows
        self.api("POST", f"/api/contacts/{a['id']}/message", {"done": True, "at": "2026-12-15T10:00"})
        self.api("POST", f"/api/contacts/{b['id']}/review", {"call": 2, "text": "ok", "at": "2026-12-15T18:00"})
        self.api("POST", f"/api/contacts/{b['id']}/final", {"done": True, "at": "2026-12-16T09:00"})

        g = lambda qs: self.api("GET", "/api/contacts?" + qs).get_json()
        self.assertEqual(g("msg=done")["total"], 1)
        self.assertEqual(g("msg=undone")["total"], 2)
        self.assertEqual(g("final=done")["total"], 1)
        d = g("from=2026-12-15")
        self.assertEqual(d["total"], 2)
        self.assertEqual(d["summary"]["message"], 1)
        self.assertEqual(d["summary"]["call2"], 1)
        self.assertEqual(g("from=2026-12-15&field=call2")["total"], 1)
        self.assertEqual(g("from=2026-12-15&to=2026-12-16&field=final")["total"], 1)
        self.assertEqual(g("from=2026-12-15&msg=done")["total"], 1)      # filters combine
        self.assertEqual(g("q=8543")["total"], 1)
        self.assertEqual(g("q=" + a["code"].lower())["total"], 1)
        self.assertEqual(g("q=" + a["uid"].lower())["total"], 1)         # older long ID still works
        self.assertEqual(g("stage=message")["total"], 2)
        self.assertEqual(g("stage=done2")["total"], 1)

    def test_searching_a_unique_id_finds_only_that_contact(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189\n7058543502"})
        self.admin.execute("UPDATE contacts SET uid = 'CT-7A0B5C8D' WHERE mobile_number = '7058543502'")
        rows = self.api("GET", "/api/contacts?q=ct-7a0b5c8d").get_json()["rows"]
        self.assertEqual([r["mobile"] for r in rows], ["7058543502"])
        self.assertEqual(self.api("GET", "/api/contacts?q=70585").get_json()["total"], 2)

    def test_reject_and_restore(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189\n7058543502\n7058630944"})
        a, b, _c = self.api("GET", "/api/contacts").get_json()["rows"]
        url = f"/api/contacts/{a['id']}"
        self.api("POST", url + "/message", {"done": True, "at": "2026-12-14T10:00"})
        self.api("POST", url + "/review", {"call": 1, "text": "Not sure", "at": "2026-12-14T11:00"})
        self.api("POST", url + "/final", {"done": True, "at": "2026-12-14T12:00"})
        before = self.api("GET", "/api/contacts?q=" + a["mobile"]).get_json()["rows"][0]

        r = self.api("POST", url + "/reject", {"rejected": True, "at": "2026-12-15T09:00"}).get_json()
        self.assertEqual(r["contact"], before | {"rejected": True, "rejected_at": "2026-12-15 09:00:00"})
        self.assertEqual((r["stats"]["total"], r["stats"]["rejected"], r["stats"]["final"]), (3, 1, 0))

        ids = lambda qs: {x["id"] for x in self.api("GET", "/api/contacts?" + qs).get_json()["rows"]}
        self.assertEqual(ids("final=rejected"), {a["id"]})
        self.assertNotIn(a["id"], ids("final=active"))
        self.assertEqual(len(ids("final=active")), 2)
        self.assertEqual(len(ids("")), 3)
        self.assertEqual(ids("final=done"), set())
        self.assertNotIn(a["id"], ids("stage=followup"))
        self.assertEqual(ids("final=rejected&q=" + a["mobile"][:6]), {a["id"]})
        self.assertEqual(ids("final=rejected&q=" + a["code"].lower()), {a["id"]})
        self.assertEqual(ids("final=rejected&q=" + b["code"]), set())
        self.assertEqual(ids("from=2026-12-15&field=rejected"), {a["id"]})

        r = self.api("POST", url + "/reject", {"rejected": False}).get_json()
        self.assertEqual(r["contact"], before)                     # previous status restored
        actions = [h["action"] for h in self.api("GET", url + "/history").get_json()["items"]]
        self.assertEqual(actions, ["unrejected", "rejected", "final_done", "call1", "message_done"])

    def test_final_done_replaces_rejection(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189"})
        cid = self.api("GET", "/api/contacts").get_json()["rows"][0]["id"]
        self.api("POST", f"/api/contacts/{cid}/reject", {"rejected": True})
        c = self.api("POST", f"/api/contacts/{cid}/final", {"done": True}).get_json()["contact"]
        self.assertTrue(c["final_done"])
        self.assertFalse(c["rejected"])
        self.assertIsNone(c["rejected_at"])
        self.assertEqual(self.api("POST", f"/api/contacts/{cid}/reject", {}).status_code, 400)

    def test_contact_ids_are_short_permanent_and_never_reused(self):
        self.register()
        add = lambda text, **k: self.api("POST", "/api/contacts/bulk", {"text": text}, **k)
        codes = lambda **k: {r["mobile"]: r["code"] for r in self.api("GET", "/api/contacts?per_page=200", **k).get_json()["rows"]}
        add("7058542189\n7058543502\n7058630944")
        self.assertEqual(codes(), {"7058542189": "CT001", "7058543502": "CT002", "7058630944": "CT003"})
        last = self.api("GET", "/api/contacts?q=CT003").get_json()["rows"][0]
        self.assertEqual(last["mobile"], "7058630944")
        self.api("DELETE", f"/api/contacts/{last['id']}")
        add("9000000001\n7058542189")                                       # one new, one duplicate
        self.assertEqual(codes(), {"7058542189": "CT001", "7058543502": "CT002", "9000000001": "CT004"})
        self.assertEqual(self.api("GET", "/api/contacts?q=ct2").get_json()["rows"][0]["code"], "CT002")
        self.assertEqual(self.api("GET", "/api/contacts?q=ct").get_json()["total"], 3)
        self.assertEqual(self.api("GET", "/api/contacts?q=CT003").get_json()["total"], 0)
        add("\n".join(str(8000000000 + i) for i in range(1100)))
        self.assertEqual(self.api("GET", "/api/contacts?q=8000001099").get_json()["rows"][0]["code"], "CT1104")
        other = self.app.test_client()
        self.register("bob", client=other)
        add("7058542189", client=other)
        self.assertEqual(codes(client=other), {"7058542189": "CT001"})      # each user starts at CT001

    def test_shuffle_preserves_records(self):
        self.register()
        nums = "\n".join(str(7000000000 + i) for i in range(60))
        self.api("POST", "/api/contacts/bulk", {"text": nums})
        rows = self.api("GET", "/api/contacts?per_page=200").get_json()["rows"]
        self.api("POST", f"/api/contacts/{rows[5]['id']}/review", {"call": 1, "text": "keep me", "at": "2026-12-15T10:00"})
        before = {r["id"]: (r["code"], r["uid"], r["mobile"]) for r in rows}
        self.assertEqual(self.api("POST", "/api/contacts/shuffle", {}).status_code, 200)
        after_rows = self.api("GET", "/api/contacts?per_page=200").get_json()["rows"]
        after = {r["id"]: (r["code"], r["uid"], r["mobile"]) for r in after_rows}
        self.assertEqual(before, after)
        self.assertNotEqual([r["id"] for r in rows], [r["id"] for r in after_rows])
        kept = next(r for r in after_rows if r["id"] == rows[5]["id"])
        self.assertEqual(kept["call1_review"], "keep me")

    def test_pagination(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "\n".join(str(9000000000 + i) for i in range(75))})
        p = self.api("GET", "/api/contacts?per_page=25&page=3").get_json()
        self.assertEqual((p["total"], p["pages"], p["page"], len(p["rows"])), (75, 3, 3, 25))
        p = self.api("GET", "/api/contacts?per_page=25&page=99").get_json()
        self.assertEqual(p["page"], 3)

    def test_user_isolation(self):
        self.register("alice")
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189"})
        alice_id = self.api("GET", "/api/contacts").get_json()["rows"][0]["id"]
        other = self.app.test_client()
        self.register("bob", client=other)
        self.assertEqual(self.api("GET", "/api/contacts", client=other).get_json()["total"], 0)
        self.assertEqual(self.api("POST", f"/api/contacts/{alice_id}/message", {"done": True}, client=other).status_code, 404)
        self.assertEqual(self.api("GET", f"/api/contacts/{alice_id}/history", client=other).status_code, 404)
        self.assertEqual(self.api("POST", f"/api/contacts/{alice_id}/review", {"call": 1, "text": "x", "at": "2026-12-15T10:00"},
                                  client=other).status_code, 404)
        self.assertEqual(self.api("POST", f"/api/contacts/{alice_id}/final", {"done": True}, client=other).status_code, 404)
        self.assertEqual(self.api("POST", f"/api/contacts/{alice_id}/reject", {"rejected": True}, client=other).status_code, 404)
        self.assertFalse(self.api("GET", "/api/contacts").get_json()["rows"][0]["rejected"])
        self.assertEqual(self.api("DELETE", f"/api/contacts/{alice_id}", client=other).status_code, 404)
        # Bob can add the same number independently.
        self.assertEqual(self.api("POST", "/api/contacts/bulk", {"text": "7058542189"}, client=other).get_json()["added"], 1)
        self.assertEqual(self.api("GET", "/api/stats").get_json()["total"], 1)

    def test_delete(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189"})
        cid = self.api("GET", "/api/contacts").get_json()["rows"][0]["id"]
        self.api("POST", f"/api/contacts/{cid}/message", {"done": True})
        r = self.api("DELETE", f"/api/contacts/{cid}").get_json()
        self.assertEqual(r["stats"]["total"], 0)

    # accounts ----------------------------------------------------------------
    def test_session_expires(self):
        with mock.patch.dict(self.app.config, PERMANENT_SESSION_LIFETIME=timedelta(seconds=1)):
            self.register()
            self.assertEqual(self.c.get("/api/stats").status_code, 200)
            time.sleep(2.1)
            self.assertEqual(self.c.get("/api/stats").status_code, 401)

    def test_cookie_from_the_mysql_version_is_not_accepted(self):
        self.register()
        old = self.app.test_client()
        with old.session_transaction() as session:
            session["uid"] = 1
        self.assertEqual(old.get("/api/stats").status_code, 401)

    def test_disabled_account(self):
        self.register()
        self.admin.execute("UPDATE users SET is_active = false")
        self.assertEqual(self.c.get("/api/stats").status_code, 401)
        r = self.c.post("/login", data={"username": "alice", "password": "password123", "csrf_token": self.csrf()})
        self.assertIn("has been disabled", r.get_data(as_text=True))

    def test_login_and_registration_are_rate_limited(self):
        self.register()
        c = self.app.test_client()
        tok = self.csrf(c)
        for _ in range(9):
            r = c.post("/login", data={"username": "alice", "password": "nope", "csrf_token": tok})
        self.assertIn("Too many attempts", r.get_data(as_text=True))
        with mock.patch.object(auth, "REGISTER_LIMIT", 1):
            self.assertIn("Too many new accounts", self.register("bob", client=c).get_data(as_text=True))

    # more contact behaviour ----------------------------------------------------
    def add_one(self, **k):
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189"}, **k)
        return self.api("GET", "/api/contacts", **k).get_json()["rows"][0]

    def test_repeated_actions_are_logged_once_with_how_it_was_done(self):
        self.register()
        url = f"/api/contacts/{self.add_one()['id']}"
        for _ in range(2):
            self.api("POST", url + "/message", {"done": True, "via": "whatsapp", "at": "2026-12-15T10:00"})
            self.api("POST", url + "/final", {"done": True})
            self.api("POST", url + "/reject", {"rejected": True})
        items = self.api("GET", url + "/history").get_json()["items"]
        # The second "final" replaced the rejection, so rejecting again is a new event.
        self.assertEqual([i["action"] for i in items], ["rejected", "unrejected", "rejected", "final_done", "message_done"])
        self.assertEqual(items[-1]["detail"], "WhatsApp opened")

    def test_clearing_a_review_keeps_its_history(self):
        self.register()
        url = f"/api/contacts/{self.add_one()['id']}"
        self.api("POST", url + "/review", {"call": 3, "text": "Busy \u0000now", "at": "2026-12-15T10:00"})
        c = self.api("POST", url + "/review", {"call": 3, "text": ""}).get_json()
        self.assertEqual((c["contact"]["call3_review"], c["contact"]["call3_at"], c["stats"]["call3"]), (None, None, 0))
        self.assertEqual([(i["action"], i["detail"]) for i in self.api("GET", url + "/history").get_json()["items"]],
                         [("call3_cleared", "Busy now"), ("call3", "Busy now")])

    def test_every_stage_filter(self):
        self.register()
        nums = [str(7000000000 + i) for i in range(6)]
        self.api("POST", "/api/contacts/bulk", {"text": "\n".join(nums)})
        rows = self.api("GET", "/api/contacts").get_json()["rows"]
        for i, c in enumerate(rows):                # contact i has gone through i steps
            steps = [("message", {"done": True})] + [("review", {"call": n, "text": "ok", "at": "2026-12-15T10:00"}) for n in (1, 2, 3)]
            steps.append(("final", {"done": True}))
            for action, body in steps[:i]:
                self.api("POST", f"/api/contacts/{c['id']}/{action}", body)
        found = {st: [r["mobile"][-1] for r in self.api("GET", "/api/contacts?stage=" + st).get_json()["rows"]]
                 for st in ("message", "followup", "call1", "call2", "call3", "final", "done1", "done2", "done3")}
        self.assertEqual(found, {"message": ["0"], "followup": list("1234"), "call1": ["1"], "call2": ["2"], "call3": ["3"],
                                 "final": ["4"], "done1": list("2345"), "done2": list("345"), "done3": list("45")})
        self.assertEqual([r["mobile"] for r in self.api("GET", "/api/contacts?sort=newest").get_json()["rows"]], nums[::-1])

    def test_simultaneous_adds_never_share_an_id(self):
        self.register()
        html = self.c.get("/").get_data(as_text=True)
        headers = {"X-CSRF-Token": re.search(r'name="csrf-token" content="([^"]+)"', html).group(1),
                   "Cookie": "calltrack_session=" + self.c.get_cookie("calltrack_session").value}
        codes = []

        def add(i):       # every thread adds 20 numbers of its own and the same 5 shared ones
            text = "\n".join(str(8000000000 + i * 100 + n) for n in range(20)) + "\n" + "\n".join(str(9000000000 + n) for n in range(5))
            codes.append(self.app.test_client(use_cookies=False).post("/api/contacts/bulk", json={"text": text}, headers=headers).status_code)
        threads = [threading.Thread(target=add, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(codes, [200] * 8)
        rows = self.api("GET", "/api/contacts?per_page=200").get_json()["rows"]
        self.assertEqual(sorted(r["code"] for r in rows), ["CT%03d" % i for i in range(1, 166)])

    # database ------------------------------------------------------------------
    def test_migrating_again_changes_nothing(self):
        self.register()
        self.add_one()
        self.assertEqual(db.migrate(self.url), [])
        for f in sorted(db.MIGRATIONS.glob("*.sql")):          # also safe when pasted in by hand
            self.admin.execute(f.read_text(encoding="utf-8"))
        self.assertEqual(self.api("GET", "/api/stats").get_json()["total"], 1)

    def test_failed_transaction_saves_nothing(self):
        self.register()
        c = self.add_one()
        with mock.patch("calltrack.api._log", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError), \
                mock.patch.dict(self.app.config, PROPAGATE_EXCEPTIONS=True):
            self.api("POST", f"/api/contacts/{c['id']}/message", {"done": True})
        self.assertEqual(self.api("GET", "/api/contacts").get_json()["rows"], [c])

    def test_constraints(self):
        self.register("alice")
        self.register("bob", client=self.app.test_client())
        self.add_one()
        review = ("INSERT INTO call_reviews (contact_id, user_id, review_type, review_text, reviewed_at, created_at, updated_at) "
                  "VALUES (%s, %s, %s, 'x', now(), now(), now())")
        errors = psycopg.errors
        for error, statement, params in [
            (errors.ForeignKeyViolation, review, (999, 1, "FIRST")),
            (errors.ForeignKeyViolation, review, (1, 2, "FIRST")),                  # Bob's review on Alice's contact
            (errors.CheckViolation, review, (1, 1, "FOURTH")),
            (errors.CheckViolation, "UPDATE contacts SET message_status = 'DONE'", ()),   # DONE needs its time
            (errors.CheckViolation, "UPDATE contacts SET mobile_number = '123'", ()),
            (errors.UniqueViolation, "INSERT INTO contacts (user_id, contact_code, uid, mobile_number, created_at, updated_at) "
                                     "VALUES (1, 'CT001', 'x', '9999999999', now(), now())", ()),
        ]:
            with self.assertRaises(error):
                self.admin.execute(statement, params)

    def test_row_level_security_without_the_flask_checks(self):
        """Even a query that forgets its user_id condition reaches only the signed-in user's rows."""
        self.register("alice")
        c = self.add_one()
        self.api("POST", f"/api/contacts/{c['id']}/review", {"call": 1, "text": "private", "at": "2026-12-15T10:00"})
        self.register("bob", client=self.app.test_client())
        self.api("POST", "/api/templates", {"title": "Hi", "content": "Hii"})
        tables = ("users", "contacts", "call_reviews", "contact_activity", "contact_overview", "message_templates")
        with self.app.app_context():
            count = lambda: [db.query(f"SELECT COUNT(*) AS n FROM {t}", one=True)["n"] for t in tables]
            self.assertEqual(count(), [0, 0, 0, 0, 0, 0])        # nobody signed in
            db.set_user(1)
            self.assertEqual(count(), [1, 1, 1, 1, 1, 1])
            db.set_user(2)
            self.assertEqual(count(), [1, 0, 0, 0, 0, 0])        # Bob sees his own account, nothing of Alice's
            with db.transaction():
                for statement in ("UPDATE contacts SET mobile_number = '9999999999'", "DELETE FROM contacts",
                                  "UPDATE call_reviews SET review_text = 'changed'", "DELETE FROM call_reviews",
                                  "UPDATE message_templates SET title = 'x'", "DELETE FROM message_templates"):
                    self.assertEqual(db.execute(statement), 0)
            for statement in ("INSERT INTO contact_activity (contact_id, user_id, action_type, occurred_at, created_at) "
                              "VALUES (1, 1, 'x', now(), now())",
                              "SELECT password_hash FROM users", "DELETE FROM contact_activity",
                              "SELECT * FROM calltrack_migrations"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege), db.transaction():
                    db.execute(statement)
        self.assertEqual(self.api("GET", "/api/contacts").get_json()["rows"][0]["call1_review"], "private")

    def test_identity_does_not_stay_on_the_connection(self):
        self.register()
        self.add_one()
        pool = self.app.extensions["db_pool"]
        with self.app.app_context():
            db.set_user(1)
            db.query("SELECT 1")
            conn = db._connection()
        self.assertEqual(conn.info.transaction_status, psycopg.pq.TransactionStatus.IDLE)
        row = conn.execute("SELECT current_user = session_user AS plain, current_setting('app.user_id', true) AS u").fetchone()
        self.assertTrue(row["plain"])
        self.assertIn(row["u"], (None, ""))
        self.assertEqual(pool.get_stats()["pool_available"], pool.get_stats()["pool_size"])      # all returned

    def test_supabase_public_api_roles_have_no_access(self):
        for role in ("anon", "authenticated"):
            if not self.admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                self.skipTest("this server has no Supabase roles")
            for table in ("users", "contacts", "call_reviews", "contact_activity", "contact_overview", "calltrack_migrations",
                          "message_templates"):
                self.assertFalse(self.admin.execute("SELECT has_table_privilege(%s, %s, 'SELECT')", (role, table)).fetchone()[0], table)

    def test_recovers_from_dropped_connections(self):
        self.register()
        self.admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() "
                           "AND application_name = 'calltrack'")
        self.assertEqual(self.c.get("/api/stats").status_code, 200)

    def test_unreachable_database_gives_a_plain_error(self):
        self.register()
        with mock.patch.object(self.app.extensions["db_pool"], "getconn", side_effect=psycopg.OperationalError("host=secret")):
            r = self.c.get("/api/stats")
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("secret", r.get_data(as_text=True))

    def test_health_needs_no_login_or_database(self):
        with mock.patch.object(self.app.extensions["db_pool"], "getconn", side_effect=psycopg.OperationalError("down")):
            r = self.c.get("/health")
            self.assertEqual((r.status_code, r.get_json()), (200, {"status": "ok"}))
            self.assertEqual(self.c.get("/healthz").status_code, 503)
        self.assertEqual(self.c.get("/healthz").status_code, 200)

    # default WhatsApp messages -------------------------------------------------
    def test_default_messages_add_edit_toggle_delete(self):
        self.register()
        add = lambda body: self.api("POST", "/api/templates", body)
        self.assertEqual(add({"title": "Initial greeting", "content": "Hii"}).status_code, 201)
        items = add({"title": "Resume request", "content": "  Please share your updated resume.\nThanks  "}).get_json()["items"]
        self.assertEqual([(t["title"], t["content"], t["active"]) for t in items],
                         [("Initial greeting", "Hii", True), ("Resume request", "Please share your updated resume.\nThanks", True)])
        first, second = (t["id"] for t in items)
        items = self.api("PUT", f"/api/templates/{second}", {"title": "Resume", "content": "Send your CV"}).get_json()["items"]
        self.assertEqual((items[1]["title"], items[1]["content"]), ("Resume", "Send your CV"))
        self.assertEqual(self.api("PUT", f"/api/templates/{first}", {"active": False}).get_json()["items"][0]["active"], False)
        self.assertEqual(self.api("PUT", f"/api/templates/{first}", {"active": True}).get_json()["items"][0]["active"], True)
        self.assertEqual([t["id"] for t in self.api("DELETE", f"/api/templates/{first}").get_json()["items"]], [second])
        self.assertEqual(self.api("DELETE", f"/api/templates/{first}").status_code, 404)
        self.assertEqual(self.api("GET", "/api/templates").get_json()["items"][0]["title"], "Resume")

    def test_default_message_validation(self):
        self.register()
        add = lambda body: self.api("POST", "/api/templates", body)
        for body, error in [({"title": " ", "content": "x"}, "title"), ({"title": "x", "content": ""}, "message"),
                            ({"title": "x"}, "message"), ({"title": "x" * 81, "content": "x"}, "80"),
                            ({"title": "x", "content": "x" * 2001}, "2,000"), ({"title": 5, "content": "x"}, "title"),
                            ({"title": "x", "content": "y", "active": "yes"}, "Invalid")]:
            r = add(body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(error, r.get_json()["error"])
        add({"title": "Greeting", "content": "Hii"})
        self.assertIn("already have", add({"title": "greeting", "content": "Hello"}).get_json()["error"])
        tid = add({"title": "Other", "content": "x"}).get_json()["items"][1]["id"]
        self.assertIn("already have", self.api("PUT", f"/api/templates/{tid}", {"title": "GREETING"}).get_json()["error"])
        self.assertEqual(self.api("PUT", f"/api/templates/{tid}", {}).status_code, 400)

    def test_default_messages_belong_to_their_user(self):
        self.register("alice")
        tid = self.api("POST", "/api/templates", {"title": "Mine", "content": "Hii"}).get_json()["items"][0]["id"]
        bob = self.app.test_client()
        self.register("bob", client=bob)
        self.assertEqual(self.api("GET", "/api/templates", client=bob).get_json()["items"], [])
        self.assertEqual(self.api("PUT", f"/api/templates/{tid}", {"title": "Taken"}, client=bob).status_code, 404)
        self.assertEqual(self.api("DELETE", f"/api/templates/{tid}", client=bob).status_code, 404)
        self.assertEqual(self.api("POST", "/api/templates", {"title": "Mine", "content": "x"}, client=bob).status_code, 201)
        self.assertEqual(self.api("GET", "/api/templates").get_json()["items"][0]["title"], "Mine")
        self.assertEqual(self.c.get("/api/templates").status_code, 200)
        self.assertEqual(self.app.test_client().get("/api/templates").status_code, 401)

    def test_whatsapp_with_a_default_message_is_logged_but_not_called_sent(self):
        self.register()
        url = f"/api/contacts/{self.add_one()['id']}"
        self.api("POST", url + "/message", {"done": True, "via": "whatsapp", "template": "Resume request"})
        detail = self.api("GET", url + "/history").get_json()["items"][0]["detail"]
        self.assertEqual(detail, "WhatsApp opened: Resume request")
        self.assertNotIn("sent", detail.lower())

    # resume status --------------------------------------------------------------
    def test_resume_done_and_back_to_pending(self):
        self.register()
        c = self.add_one()
        self.assertEqual((c["resume_done"], c["resume_at"]), (False, None))
        url = f"/api/contacts/{c['id']}/resume"
        r = self.api("POST", url, {"done": True, "at": "2026-12-22T11:30:00"}).get_json()
        self.assertEqual((r["contact"]["resume_done"], r["contact"]["resume_at"]), (True, "2026-12-22 11:30:00"))
        self.assertEqual((r["stats"]["resume_done"], r["stats"]["resume_pending"]), (1, 0))
        again = self.api("POST", url, {"done": True, "at": "2026-12-23T09:00:00"}).get_json()["contact"]
        self.assertEqual(again["resume_at"], "2026-12-22 11:30:00")            # no change, first time kept
        r = self.api("POST", url, {"done": False}).get_json()
        self.assertEqual((r["contact"]["resume_done"], r["contact"]["resume_at"], r["stats"]["resume_pending"]), (False, None, 1))
        actions = [h["action"] for h in self.api("GET", f"/api/contacts/{c['id']}/history").get_json()["items"]]
        self.assertEqual(actions, ["resume_pending", "resume_done"])            # history keeps both
        for bad in ({}, {"done": "DONE"}, {"done": 1}):
            self.assertEqual(self.api("POST", url, bad).status_code, 400)
        self.assertEqual(self.api("POST", url, {"done": True}, client=self.other_user()).status_code, 404)

    def other_user(self):
        bob = self.app.test_client()
        self.register("bob", client=bob)
        return bob

    def test_resume_time_defaults_to_now_in_app_time_zone(self):
        self.register()
        c = self.add_one()
        from datetime import datetime
        before = datetime.now(self.app.config["TIME_ZONE"]).replace(tzinfo=None, microsecond=0)
        at = self.api("POST", f"/api/contacts/{c['id']}/resume", {"done": True}).get_json()["contact"]["resume_at"]
        self.assertLessEqual(abs((datetime.fromisoformat(at) - before).total_seconds()), 5)

    def test_resume_filters_sorting_and_stats(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "\n".join(str(7000000000 + i) for i in range(5))})
        rows = {r["mobile"][-1]: r for r in self.api("GET", "/api/contacts").get_json()["rows"]}
        from datetime import datetime, timedelta
        now = datetime.now(self.app.config["TIME_ZONE"]).replace(tzinfo=None, microsecond=0)
        when = {"0": now, "1": now - timedelta(days=1), "2": datetime(2026, 1, 15, 10, 0)}
        for last, at in when.items():
            self.api("POST", f"/api/contacts/{rows[last]['id']}/resume", {"done": True, "at": at.isoformat()})
        self.api("POST", f"/api/contacts/{rows['1']['id']}/final", {"done": True})
        self.api("POST", f"/api/contacts/{rows['2']['id']}/reject", {"rejected": True})
        ends = lambda qs: sorted(r["mobile"][-1] for r in self.api("GET", "/api/contacts?" + qs).get_json()["rows"])
        today, yesterday = now.date().isoformat(), when["1"].date().isoformat()
        self.assertEqual(ends("resume=done"), ["0", "1", "2"])
        self.assertEqual(ends("resume=pending"), ["3", "4"])
        self.assertEqual(ends(f"field=resume&from={today}"), ["0"])
        self.assertEqual(ends(f"field=resume&from={yesterday}"), ["1"])
        self.assertEqual(ends(f"field=resume&from={yesterday}&to={today}"), ["0", "1"])
        self.assertEqual(ends("field=resume&from=2026-01-01&to=2026-01-31"), ["2"])
        self.assertEqual(ends("resume=done&final=pending"), ["0"])                 # filters combine
        self.assertEqual(ends("resume=done&final=rejected"), ["2"])
        self.assertEqual(ends("resume=done&q=7000000001"), ["1"])
        self.assertEqual(ends(f"resume=pending&field=created&from={today}"), ["3", "4"])
        self.assertEqual(self.api("GET", f"/api/contacts?from={today}&to={yesterday}").status_code, 400)
        if yesterday != today:
            self.assertEqual(self.api("GET", f"/api/contacts?from={today}").get_json()["summary"]["resume"], 1)
        order = lambda sort: [r["mobile"][-1] for r in self.api("GET", "/api/contacts?sort=" + sort).get_json()["rows"]]
        self.assertEqual(order("resume_newest")[:3], ["0", "1", "2"])
        self.assertEqual(order("resume_oldest")[:3], ["2", "1", "0"])
        self.assertEqual(sorted(order("resume_pending")[:2]), ["3", "4"])
        self.assertEqual(sorted(order("resume_done")[:3]), ["0", "1", "2"])
        stats = self.api("GET", "/api/stats").get_json()
        self.assertEqual((stats["resume_done"], stats["resume_pending"]), (3, 2))
        codes = {r["mobile"]: r["code"] for r in self.api("GET", "/api/contacts?sort=resume_done").get_json()["rows"]}
        self.api("POST", "/api/contacts/shuffle", {})
        after = {r["mobile"]: (r["code"], r["resume_at"]) for r in self.api("GET", "/api/contacts").get_json()["rows"]}
        self.assertEqual({m: v[0] for m, v in after.items()}, codes)                # IDs and dates survive shuffle
        self.assertEqual(after["7000000002"][1], "2026-01-15 10:00:00")

    # candidate name ---------------------------------------------------------------
    def test_candidate_name_add_edit_clear(self):
        self.register()
        c = self.add_one()
        self.assertIsNone(c["name"])
        url = f"/api/contacts/{c['id']}/name"
        self.assertEqual(self.api("POST", url, {"name": "  rahul   Patil "}).get_json()["contact"]["name"], "rahul Patil")
        r = self.api("POST", url, {"name": "Rahul Patil"}).get_json()
        self.assertEqual(r["contact"]["name"], "Rahul Patil")
        self.assertEqual((r["contact"]["message_done"], r["contact"]["final_done"]), (False, False))   # nothing else changes
        self.api("POST", url, {"name": "Rahul Patil"})                                                # same name: not logged again
        self.assertIsNone(self.api("POST", url, {"name": "  "}).get_json()["contact"]["name"])
        hist = [(h["action"], h["detail"]) for h in self.api("GET", f"/api/contacts/{c['id']}/history").get_json()["items"]]
        self.assertEqual(hist, [("name_cleared", "Rahul Patil"), ("name_set", "Rahul Patil"), ("name_set", "rahul Patil")])
        for bad in ({"name": "x" * 101}, {"name": 5}, {"name": ["a"]}):
            self.assertEqual(self.api("POST", url, bad).status_code, 400)
        self.assertEqual(self.api("POST", url, {"name": "Bob's"}, client=self.other_user()).status_code, 404)

    def test_search_by_name_with_other_filters(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "9876543210\n9876543211\n9876543212\n9876543213"})
        rows = {r["mobile"]: r for r in self.api("GET", "/api/contacts").get_json()["rows"]}
        for mobile, name in (("9876543210", "Rahul Patil"), ("9876543211", "Priya Shah"), ("9876543213", "Rahul_100% Ok")):
            self.api("POST", f"/api/contacts/{rows[mobile]['id']}/name", {"name": name})
        self.api("POST", f"/api/contacts/{rows['9876543210']['id']}/resume", {"done": True})
        found = lambda qs: sorted(r["name"] or "" for r in self.api("GET", "/api/contacts?" + qs).get_json()["rows"])
        for q in ("Rahul%20Patil", "rahul", "PATIL", "atil", "rahul%20%20patil"):
            self.assertEqual(found("q=" + q)[:1], ["Rahul Patil"], q)
        self.assertEqual(found("q=Rahul"), ["Rahul Patil", "Rahul_100% Ok"])
        self.assertEqual(found("q=Priya"), ["Priya Shah"])
        self.assertEqual(found("q=shah%20priya"), [])
        self.assertEqual(found("q=_"), [])                                  # wildcards are literal text
        self.assertEqual(found("q=100%25"), [])                             # mixed letters and digits: no match
        self.assertEqual(found("q=Rahul&resume=done"), ["Rahul Patil"])
        self.assertEqual(found("q=Rahul&resume=pending"), ["Rahul_100% Ok"])
        self.assertEqual(found("q=Rahul&final=rejected"), [])
        self.assertEqual(found("q=9876543211"), ["Priya Shah"])              # numbers and IDs still work
        self.assertEqual(found("q=" + rows["9876543211"]["code"]), ["Priya Shah"])
        bob = self.other_user()
        self.assertEqual(self.api("GET", "/api/contacts?q=Rahul", client=bob).get_json()["total"], 0)

    def test_name_survives_sorting_and_shuffle(self):
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "\n".join(str(7000000000 + i) for i in range(30))})
        rows = self.api("GET", "/api/contacts").get_json()["rows"]
        for i, c in enumerate(rows[:10]):
            self.api("POST", f"/api/contacts/{c['id']}/name", {"name": f"Person {chr(65 + i)}"})
        before = {c["id"]: (c["code"], c["mobile"]) for c in rows}
        names = {c["id"]: f"Person {chr(65 + i)}" for i, c in enumerate(rows[:10])}
        self.api("POST", "/api/contacts/shuffle", {})
        for sort in ("custom", "newest", "oldest", "resume_done"):
            after = self.api("GET", "/api/contacts?per_page=50&sort=" + sort).get_json()["rows"]
            self.assertEqual({c["id"]: (c["code"], c["mobile"]) for c in after}, before)
            self.assertEqual({c["id"]: c["name"] for c in after if c["name"]}, names)

    def test_upgrade_gives_existing_contacts_pending_resume(self):
        name = "calltrack_upgrade_" + secrets.token_hex(3)
        self.admin.execute(f"CREATE DATABASE {name}")
        try:
            with psycopg.connect(make_conninfo(SERVER, dbname=name), autocommit=True) as conn:
                files = sorted(db.MIGRATIONS.glob("*.sql"))
                for f in files[:3]:                                # the database as it was before resumes
                    conn.execute(f.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO users (username, password_hash, created_at, updated_at) VALUES ('old', 'x', now(), now())")
                conn.execute("INSERT INTO contacts (user_id, contact_code, uid, mobile_number, created_at, updated_at) "
                             "VALUES (1, 'CT001', 'CT-OLD', '7058542189', now(), now())")
                for _ in range(2):                                 # every newer file, twice
                    for f in files[3:]:
                        conn.execute(f.read_text(encoding="utf-8"))
                self.assertEqual(conn.execute("SELECT contact_code, resume_status, resume_received_at, candidate_name "
                                              "FROM contact_overview").fetchall(), [("CT001", "PENDING", None, None)])
        finally:
            self.admin.execute(f"DROP DATABASE {name} WITH (FORCE)")

    # PWA -------------------------------------------------------------------------
    def test_pwa_endpoints(self):
        sw = self.c.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertNotIn("__VERSION__", sw.get_data(as_text=True))
        self.assertEqual(self.c.get("/manifest.webmanifest").status_code, 200)
        self.assertEqual(self.c.get("/offline").status_code, 200)
        self.assertEqual(self.c.get("/favicon.ico").status_code, 200)


if __name__ == "__main__":
    unittest.main()
