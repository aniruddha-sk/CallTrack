"""Parsing of pasted Indian mobile numbers.

Rules (mirrored in static/js/app.js for the live preview):
  * entries are separated by newlines, commas, semicolons, tabs or pipes;
  * inside an entry spaces, dashes, dots and brackets are ignored, so
    "70585 42189" and "+91-70585-42189" are both one number;
  * an optional +91 / 91 / 0 prefix is removed;
  * a valid number has exactly 10 digits and starts with 6, 7, 8 or 9;
  * if an entry is not a valid number but contains whitespace, each
    whitespace-separated part is tried on its own ("7058542189 7058543502").
"""
import re

SPLIT_RE = re.compile(r"[\n\r,;|\t]+")
STRIP_RE = re.compile(r"[\s\-().]+")
VALID_RE = re.compile(r"[6-9]\d{9}")
MAX_ENTRIES = 5000


def normalise(token):
    t = STRIP_RE.sub("", token)
    if t.startswith("+91"):
        t = t[3:]
    elif len(t) == 12 and t.startswith("91"):
        t = t[2:]
    elif len(t) == 11 and t.startswith("0"):
        t = t[1:]
    return t if VALID_RE.fullmatch(t) else None


def parse_numbers(text):
    """Return (valid_unique_numbers, invalid_entries, duplicate_in_paste_count)."""
    valid, invalid, seen, dup = [], [], set(), 0
    for chunk in SPLIT_RE.split(text or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        n = normalise(chunk)
        parts = [chunk] if n or not re.search(r"\s", chunk) else chunk.split()
        for part in parts:
            n = normalise(part)
            if n is None:
                invalid.append(part[:40])
            elif n in seen:
                dup += 1
            else:
                seen.add(n)
                valid.append(n)
    return valid, invalid, dup
