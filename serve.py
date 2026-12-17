"""Production server: Waitress on 0.0.0.0:$PORT (used by Railway; works anywhere)."""
import os

from waitress import serve

from app import app

if __name__ == "__main__":
    serve(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")),
          threads=int(os.environ.get("WEB_THREADS", "8")))
