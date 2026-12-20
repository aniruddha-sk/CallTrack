import re
from datetime import date, datetime, timedelta

from flask import current_app

FMT = "%Y-%m-%d %H:%M:%S"


def now_str():
    """Current wall-clock time in the app's time zone, whatever zone the server runs in."""
    return datetime.now(current_app.config["TIME_ZONE"]).strftime(FMT)


def clean_text(value):
    """Drop what PostgreSQL text cannot hold (NUL characters, broken emoji halves)."""
    return value.encode("utf-8", "ignore").decode("utf-8").replace("\x00", "").strip()


def parse_client_dt(value):
    """Accept 'YYYY-MM-DDTHH:MM[:SS]' (datetime-local / client clock). None if invalid."""
    if not value or not isinstance(value, str):
        return None
    v = value.strip().replace("T", " ")[:19]
    for fmt in (FMT, "%Y-%m-%d %H:%M"):
        try:
            d = datetime.strptime(v, fmt)
        except ValueError:
            continue
        if 2000 <= d.year <= 2100:
            return d.strftime(FMT)
    return None


def parse_day(value):
    if value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def day_range(start, end):
    """Inclusive day range -> half-open datetime string bounds."""
    if end is None or end < start:
        end = start
    return start.strftime("%Y-%m-%d 00:00:00"), (end + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")


def dt_out(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime(FMT)
    return str(v)[:19]
