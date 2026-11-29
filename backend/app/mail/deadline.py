"""When an assessment is due, from the email that sent it ("complete within 48 hours", "by 30 Nov 2026, 11:59 PM IST").

Returns a naive UTC datetime (how the app stores times) or None when the email gives no deadline.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10, "fourteen": 14,
         "twenty-four": 24, "forty-eight": 48, "seventy-two": 72}
ZONES = {"ist": 5.5, "utc": 0, "gmt": 0, "pst": -8, "pdt": -7, "pt": -8, "est": -5, "edt": -4, "et": -5,
         "cst": -6, "cdt": -5, "bst": 1, "cet": 1, "sgt": 8}
KEYWORD = re.compile(r"deadline|due( date| by| on)?|last date|expires?( on| at| by)?|expiry|no later than|"
                     r"\bby\b|before|until|till|closes?( on)?|submit(ted)? by|complete(d)? by|valid (till|until|up ?to)",
                     re.I)
RELATIVE = re.compile(r"(within|in the next|valid for|expires? in|in)\s+(?:the\s+)?(\d{1,3}|"
                      + "|".join(WORDS) + r")\s*(hours?|hrs?|days?)\b", re.I)
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DATE_RES = [
    ("dmy_name", re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH},?\s*(\d{{4}})?", re.I)),
    ("mdy_name", re.compile(rf"\b{MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s*(\d{{4}})?", re.I)),
    ("iso", re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")),
    ("dmy_num", re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b")),
]
TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)|\b([01]?\d|2[0-3]):([0-5]\d)\b(?!\s*(?:am|pm))", re.I)
ZONE = re.compile(r"\b(" + "|".join(ZONES) + r")\b", re.I)


def _num(word: str) -> int:
    return int(word) if word.isdigit() else WORDS[word.lower()]


def _date(kind: str, m: re.Match, received: datetime) -> tuple[int, int, int] | None:
    try:
        if kind == "dmy_name":
            d, mon, y = int(m.group(1)), MONTHS[m.group(2).lower()[:3]], m.group(3)
        elif kind == "mdy_name":
            mon, d, y = MONTHS[m.group(1).lower()[:3]], int(m.group(2)), m.group(3)
        elif kind == "iso":
            y, mon, d = m.group(1), int(m.group(2)), int(m.group(3))
        else:
            d, mon, y = int(m.group(1)), int(m.group(2)), m.group(3)  # India: day first
            y = ("20" + y) if y and len(y) == 2 else y
        year = int(y) if y else received.year
        datetime(year, mon, d)
        if not y and datetime(year, mon, d) < received - timedelta(days=1):
            year += 1  # "by 5 Jan" in a December email
        return year, mon, d
    except (ValueError, KeyError):
        return None


def find_deadline(text: str, received: datetime | None) -> datetime | None:
    """The earliest deadline the email states (after it was received), as naive UTC."""
    if not text:
        return None
    received = received or datetime.utcnow()  # noqa: DTZ003
    found: list[datetime] = []
    for m in RELATIVE.finditer(text):
        n, unit = _num(m.group(2)), m.group(3).lower()
        found.append(received + (timedelta(hours=n) if unit.startswith(("h", "hr")) else timedelta(days=n)))
    for k in KEYWORD.finditer(text):
        window = text[k.end():k.end() + 90]
        for kind, rx in DATE_RES:
            dm = rx.search(window)
            if not dm or dm.start() > 40:
                continue
            ymd = _date(kind, dm, received)
            if not ymd:
                continue
            near = text[k.end() + dm.start() - 25:k.end() + dm.end() + 40]
            hh, mm = 23, 59
            tm = TIME.search(text[k.end() + dm.end():k.end() + dm.end() + 40]) or TIME.search(near)
            if tm:
                if tm.group(3):
                    hh, mm = int(tm.group(1)) % 12, int(tm.group(2) or 0)
                    hh += 12 if tm.group(3).lower().startswith("p") else 0
                else:
                    hh, mm = int(tm.group(4)), int(tm.group(5))
            zm = ZONE.search(near)
            offset = ZONES[zm.group(1).lower()] if zm else 5.5  # your emails are mostly Indian companies: IST
            local = datetime(*ymd, hh, mm, tzinfo=timezone(timedelta(hours=offset)))
            found.append(local.astimezone(timezone.utc).replace(tzinfo=None))
            break
    later = [d for d in found if d > received - timedelta(hours=1)]
    return min(later) if later else None
