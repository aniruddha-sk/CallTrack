# CallTrack

Track every mobile number through message → 1st call → 2nd call → 3rd call → final done.
Flask + MySQL + vanilla HTML/CSS/JS, installable as a PWA. No front-end libraries.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env          # set DB_USER / DB_PASSWORD / DB_NAME for MySQL
python app.py                 # http://127.0.0.1:5000
```

On start-up the app creates the MySQL database and tables if they are missing
(the same schema is in `schema/mysql.sql`). The MySQL user needs `CREATE` rights
the first time, or create the database yourself from that file.

Production: `waitress-serve --port=8000 app:app` behind HTTPS, with
`SESSION_COOKIE_SECURE=1` and a fixed `SECRET_KEY`. The service worker and
the install prompt only work on HTTPS (or `localhost`).

`DB_ENGINE=sqlite` exists only for local development and the tests. Use MySQL for real data.

## Tests

```bash
python -m unittest discover -s tests -v
```

## Features

- **Accounts:** usernames are unique (case-insensitive). Passwords are hashed with Werkzeug scrypt. Sessions are signed and HttpOnly. Every form and API write is CSRF-protected, and failed logins are throttled. Every query is scoped to the signed-in user.
- **Add numbers:** paste any amount, separated by new lines, commas, semicolons or spaces. `+91`/`0` prefixes and inner spaces are stripped, and only 10-digit numbers starting with 6–9 are accepted. A live preview shows new / already saved / repeated / invalid counts before anything is saved. Each new number gets a permanent ID like `CT-7K3M9QX2`. New numbers appear at the top.
- **Copy:** the copy button next to a number copies it and marks the message DONE with the current time. Click the DONE badge to revert. Toasts offer Undo.
- **Call reviews:** 1st/2nd/3rd call notes with an editable date and time, plus quick-note chips. Older notes are never lost: they stay in the activity history (⟲ button).
- **Final done:** toggle per row; it is reversible.
- **Search and filters:** search by number or ID. Filter by message status, final status, stage (needs message, pending follow-ups, needs 1st/2nd/3rd call, awaiting final, call completed) and a date or date range. The date applies to any activity or to one specific event. With a date set, a strip shows what happened that day, and matching cells are highlighted. Filters combine, and they live in the URL.
- **Stat cards:** these double as one-click filters.
- **Shuffle:** randomises the saved order of all contacts. IDs, statuses and reviews are untouched.
- **Pagination:** 25/50/100/200 rows per page. Indexed columns keep thousands of rows fast.
- **PWA:** manifest, service worker (offline page, cached static assets, live API) and a custom install card. iOS gets Add-to-Home-Screen instructions instead. There is a home-screen shortcut for "Add numbers".

## Layout

```
app.py                  entry point
calltrack/              Flask app: __init__ (config, security headers, CSRF), auth, api, db, numbers
templates/              base, auth (login/register), app (dashboard + modals), icon sprite
static/css/app.css      the whole design system (tokens → components → responsive → lite mode)
static/js/core.js       toasts, dialogs, PWA install, low-power detection (every page)
static/js/app.js        dashboard
static/js/auth.js       login/register helpers
static/sw.js            service worker (version injected by the server)
tools/make_icons.py     regenerates icons from assets/logo-master.png
```

When you change CSS or JS, bump `ASSET_VERSION` in `calltrack/__init__.py` so
browsers and the service worker pick up the new files.
