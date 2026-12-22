# CallTrack

Track every mobile number through message → 1st call → 2nd call → 3rd call → final done.
Flask + PostgreSQL (Supabase) + vanilla HTML/CSS/JS, installable as a PWA. No front-end libraries.

## Set up

### 1. Create the Supabase project

1. At [supabase.com](https://supabase.com) create a project. Pick the region closest to where the app will run (for India: Mumbai) and save the **database password**.
2. Press **Connect** at the top of the project and copy the **Session pooler** connection string. Replace `[YOUR-PASSWORD]` with the database password. If the password has special characters, URL-encode them (`@` → `%40`, `#` → `%23`, `/` → `%2F`).

You don't need the Supabase API keys (`anon`, `service_role`). The app never uses them.

| Connection | Port | Use it when |
| --- | --- | --- |
| **Session pooler** | 5432 | Default choice. Works on IPv4 networks, which most homes and hosts use. |
| Transaction pooler | 6543 | Many short-lived copies of the app (serverless). |
| Direct connection | 5432 | Your network supports IPv6, or you bought the IPv4 add-on. |

Any of the three works without code changes. SSL is always used for servers other than `localhost`. To also verify the server's identity, download the certificate from Supabase's database settings and add `?sslmode=verify-full&sslrootcert=/path/to/cert.crt`.

### 2. Configure

```bash
pip install -r requirements.txt
cp .env.example .env          # then edit .env
```

| Variable | |
| --- | --- |
| `DATABASE_URL` | Required. The connection string from step 1. |
| `SECRET_KEY` | Required. `python -c "import secrets; print(secrets.token_hex(32))"` |
| `FLASK_ENV` | `production` sends session cookies over HTTPS only. Use `development` on your own PC. `SESSION_COOKIE_SECURE=0/1` overrides it. |
| `APP_TIMEZONE` | Default `Asia/Kolkata`. Used for times set by the server, such as the date a contact was added. |
| `DB_POOL_SIZE` | Default 5 connections per process. Supabase's session pooler has a limit for the whole project (shown in its database settings). |

The app refuses to start, and names the variable, if a required one is missing.

### 3. Run

```bash
python migrate.py             # optional: creates the tables and proves the connection works
python app.py                 # http://127.0.0.1:5000
```

The tables are also created or upgraded automatically at start-up, from `calltrack/migrations/`. You can instead paste those files into the Supabase SQL editor, in order. Running them again is harmless.

### Moving existing data from MySQL

Older versions used MySQL. To bring that data over, keep the old `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD` and `DB_NAME` lines in `.env` next to `DATABASE_URL`. Stop the old app first so nothing changes meanwhile, and do this **before anyone registers** in the new one:

```bash
pip install mysql-connector-python
python tools/import_from_mysql.py            # trial run: copies, checks, undoes
python tools/import_from_mysql.py --save     # the real import
```

MySQL is only read, never changed. Usernames, passwords, CT IDs, reviews, dates and history are kept. Every copied row is compared with its source, and nothing is saved unless all of them match. Everyone has to sign in once more afterwards. When you are happy, remove the `DB_*` lines, `mysql-connector-python` and the script.

## Deploy

`railway.json` is ready for Railway: it runs `python serve.py` (Waitress) and checks `/healthz`.

- [ ] Push the code to GitHub. `.env` is git-ignored; check that it is not in the commit.
- [ ] In Railway create a service from the repository.
- [ ] Add the variables `DATABASE_URL`, `SECRET_KEY` and `FLASK_ENV=production`. Remove any old `MYSQL*` / `DB_*` variables.
- [ ] Generate a domain. HTTPS is automatic; installing the PWA needs it.
- [ ] Open `/healthz`: it should answer `{"ok":true}`, which also proves the database works. (`/health` only says the app is running, for uptime monitors.)
- [ ] Once your data is confirmed in Supabase, delete the old MySQL service if there was one.

On another Linux host you can use Gunicorn:

```bash
gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 8
```

Keep one worker, because the sign-in rate limit is counted per process. Behind your own HTTPS proxy also set `TRUST_PROXY=1`.

## Tests

The tests need a PostgreSQL 15+ server. They create a temporary database on it and drop it at the end. They never use `DATABASE_URL`.

```bash
# in .env or the environment
TEST_DATABASE_URL=postgresql://postgres:PASSWORD@localhost:5432/postgres
python -m unittest discover -s tests -v
```

## Database

| Table | |
| --- | --- |
| `users` | Accounts. `contact_seq` is the last CT number given out. |
| `contacts` | One row per number: CT ID, candidate name, message, resume, final and rejected status with their times. |
| `call_reviews` | The current first, second and third review of each contact. |
| `contact_activity` | Everything that ever happened to a contact, including earlier review texts. |
| `message_templates` | Each user's default WhatsApp messages. |
| `contact_overview` | View that joins a contact with its three reviews. |

**User isolation has two layers.** Every query in Flask filters on the signed-in user. Independently, PostgreSQL row-level security does the same:

- Each request runs in a transaction that switches to the limited role `calltrack_app` and sets `app.user_id` from the signed session cookie. Both end with the transaction, so a pooled connection never carries one user's identity to the next.
- The policies show that role only the rows of `app.user_id`. If it isn't set, they show nothing. The role cannot read password hashes or edit history.
- Supabase's public API roles (`anon`, `authenticated`) have no access to these tables.

**Limits of row-level security:** the login in `DATABASE_URL` (Supabase's `postgres`) bypasses it. Three things run with that login's full rights: migrations, looking up an account at sign-in, and creating one (`db.unrestricted()`, used only in `calltrack/auth.py`). Row-level security protects against a mistake in a query, not against someone who has the connection string.

## Features

- **Accounts:** usernames are unique (case-insensitive). Passwords are hashed with Werkzeug scrypt. Sessions are signed and HttpOnly. Every form and API write is CSRF-protected, and failed logins and mass registration are throttled. Every query is scoped to the signed-in user, and the database enforces it again (see Database).
- **Add numbers:** paste any amount, separated by new lines, commas, semicolons or spaces. `+91`/`0` prefixes and inner spaces are stripped, and only 10-digit numbers starting with 6–9 are accepted. A live preview shows new / already saved / repeated / invalid counts before anything is saved. Each new number gets a permanent short ID: CT001, CT002, … counted separately for each user. IDs never change and a deleted contact's ID is not given to anyone else. New numbers appear at the top.
- **Copy:** the copy button next to a number copies it and marks the message DONE with the current time. Click the DONE badge to revert. Toasts offer Undo.
- **WhatsApp:** opens the contact's chat through `wa.me` and marks the message DONE, like Copy. If you have default messages, the button first shows a short list of them. Picking one opens the chat with only that text filled in (`wa.me/91…?text=…`). You review it and press Send in WhatsApp yourself. CallTrack never sends anything and doesn't claim a message was delivered. The history records which message was opened.
- **Default messages:** user menu → Default messages. Add, edit, delete and switch messages on or off, with no limit on how many. Each user only ever sees their own.
- **Resume status:** every contact has a Resume Status column, PENDING by default. Click it when the resume arrives: it becomes DONE with the date and time. Click again (or Undo) to set it back to PENDING. Both changes stay in the history. On phones it is also in the row's action bar.
- **Call reviews:** 1st/2nd/3rd call notes with an editable date and time, plus quick-note chips. Older notes are never lost: they stay in the activity history (⟲ button).
- **Accept (Final Done):** toggle per row; it is reversible.
- **Action bar:** on phones and small tablets (up to 900px) each row has one button, frozen at the right edge, that opens all of that contact's actions underneath it. One bar is open at a time. Wider screens show the buttons in the Actions column.
- **Reject:** marks a contact REJECTED after a confirmation and highlights its row in light red. Nothing is deleted: **Restore** brings back the exact previous status, and **Accept** moves it straight to Final Done. The Final status filter can show only rejected contacts or exclude them. Rejected contacts don't count as Final Done or open follow-ups.
- **Candidate name:** optional, in its own column (and the action bar on phones). Click it to add, change or remove the name. Changes are kept in the history.
- **Search and filters:** search by number, ID or candidate name (any part of it, any letter case). Filter by message status, resume status, final status (including rejected / exclude rejected), stage (needs message, pending follow-ups, needs 1st/2nd/3rd call, awaiting final, call completed) and a date or date range (quick picks: today, yesterday, last 7/30 days). The date applies to any activity or to one specific event, including resume received. With a date set, a strip shows what happened that day, and matching cells are highlighted. Filters combine, and they live in the URL.
- **Stat cards:** these double as one-click filters. They include resumes received and resume pending.
- **Sorting:** custom order, newest/oldest added, resume date newest/oldest, resume pending first or done first.
- **Shuffle:** randomises the saved order of all contacts. IDs, statuses and reviews are untouched.
- **Pagination:** 25/50/100/200 rows per page. Indexed columns keep thousands of rows fast.
- **PWA:** manifest, service worker (offline page, cached static assets, live API) and a custom install card. iOS gets Add-to-Home-Screen instructions instead. There is a home-screen shortcut for "Add numbers".

## Layout

```
app.py                  entry point (serve.py: production server, migrate.py: tables only)
calltrack/              Flask app: __init__ (config, security headers, CSRF), auth, api, db, numbers
calltrack/migrations/   PostgreSQL tables, indexes and row-level security
templates/              base, auth (login/register), app (dashboard + modals), icon sprite
static/css/app.css      the whole flat, spreadsheet-style design (tokens → components → responsive)
static/js/core.js       toasts, dialogs, PWA install (every page)
static/js/app.js        dashboard
static/js/auth.js       login/register helpers
static/sw.js            service worker (version injected by the server)
tools/import_from_mysql.py  one-time import from the old MySQL version
tools/make_icons.py     regenerates icons from assets/logo-master.png
```

When you change CSS or JS, bump `ASSET_VERSION` in `calltrack/__init__.py` so
browsers and the service worker pick up the new files.
