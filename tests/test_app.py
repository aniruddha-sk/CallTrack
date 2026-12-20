"""Backend tests (run against a throw-away SQLite database).

    python -m unittest discover -s tests -v
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DB_ENGINE"] = "sqlite"

from calltrack import create_app            # noqa: E402
from calltrack.numbers import parse_numbers  # noqa: E402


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


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({"SQLITE_PATH": os.path.join(self.tmp.name, "t.sqlite3"), "DB_ENGINE": "sqlite"})
        # create_app already ran init_db with the env path; run again for the override path
        from calltrack import db
        db.init_db(self.app)
        self.c = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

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
        with self.app.app_context():
            from calltrack import db
            row = db.query("SELECT password_hash FROM users WHERE username = 'alice'", one=True)
        self.assertNotIn("password123", row["password_hash"])
        self.assertTrue(row["password_hash"].startswith(("scrypt:", "pbkdf2:")))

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
        from calltrack import db
        with self.app.app_context(), db.transaction():
            db.execute("UPDATE contacts SET uid = 'CT-7A0B5C8D' WHERE mobile = '7058543502'")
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

    def test_upgrade_keeps_existing_rows(self):
        """A database from before the reject feature gains the columns and keeps its data."""
        import sqlite3
        from calltrack import db
        self.register()
        self.api("POST", "/api/contacts/bulk", {"text": "7058542189\n7058543502"})
        before = self.api("GET", "/api/contacts").get_json()["rows"]
        conn = sqlite3.connect(self.app.config["SQLITE_PATH"])
        conn.execute("DROP INDEX ix_contacts_rejected_at")
        conn.execute("DROP INDEX uq_contacts_user_no")
        conn.execute("ALTER TABLE contacts DROP COLUMN contact_no")
        conn.execute("ALTER TABLE users DROP COLUMN contact_seq")
        conn.execute("ALTER TABLE contacts DROP COLUMN rejected_at")
        conn.execute("ALTER TABLE contacts DROP COLUMN rejected")
        conn.commit()
        conn.close()
        db.init_db(self.app)
        db.init_db(self.app)      # running it again is harmless
        self.assertEqual(self.api("GET", "/api/contacts").get_json()["rows"], before)
        self.assertEqual([r["code"] for r in before], ["CT001", "CT002"])
        self.api("POST", "/api/contacts/bulk", {"text": "7058630944"})      # numbering carries on
        self.assertEqual(self.api("GET", "/api/contacts").get_json()["rows"][0]["code"], "CT003")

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

    def test_pwa_endpoints(self):
        sw = self.c.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertNotIn("__VERSION__", sw.get_data(as_text=True))
        self.assertEqual(self.c.get("/manifest.webmanifest").status_code, 200)
        self.assertEqual(self.c.get("/offline").status_code, 200)
        self.assertEqual(self.c.get("/favicon.ico").status_code, 200)


if __name__ == "__main__":
    unittest.main()
