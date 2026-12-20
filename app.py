"""CallTrack entry point.

    python app.py            # development server on http://127.0.0.1:5000
    python serve.py          # production server (Waitress)
    gunicorn app:app         # production on Linux, if you prefer Gunicorn (see README)
"""
import os
import sys

from calltrack import create_app
from calltrack.db import ConfigError

try:
    app = create_app()
except ConfigError as exc:
    sys.exit(f"CallTrack cannot start: {exc}")

if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")),
            debug=os.environ.get("FLASK_DEBUG") == "1")
