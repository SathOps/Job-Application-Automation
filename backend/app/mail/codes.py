"""Security codes job sites email you to finish an application ("Security code for your application to Karya").

You asked for help with these on 2026-11-28. The app only SHOWS you the code: it never types it into a form
(that check is there to make sure a person is applying), and it never saves it: each request reads your inbox
read-only, and codes older than an hour are ignored.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from app.mail.imap import GmailReader, Mail

CODE_SUBJECT = re.compile(r"security code|verification code|one[- ]time (password|code|pin)|\botp\b|passcode", re.I)
# "Copy and paste this code into the security code field on your application: Yt5BGHqZ"
CODE_AFTER_COLON = re.compile(r"(?:code|otp|passcode|pin)\b[^:\n]{0,80}:\s*([A-Za-z0-9]{4,12})\b", re.I)
CODE_ON_ITS_OWN = re.compile(r"^\s*([A-Za-z0-9]{4,12})\s*$", re.M)
COMPANY = re.compile(r"(?:application|apply(?:ing)?)\s+(?:to|for|at)\s+(.+?)\s*$", re.I)


def extract_code(body: str) -> str | None:
    m = CODE_AFTER_COLON.search(body)
    if m and re.search(r"\d", m.group(1)) or (m and re.search(r"[a-z]", m.group(1)) and re.search(r"[A-Z]", m.group(1))):
        return m.group(1)
    for m in CODE_ON_ITS_OWN.finditer(body):
        tok = m.group(1)
        if re.search(r"\d", tok) and not tok.isdigit() or (tok.isdigit() and 4 <= len(tok) <= 8):
            return tok
    return None


def company_of(subject: str) -> str:
    m = COMPANY.search(subject)
    name = m.group(1) if m else subject
    return re.sub(r"\s+(careers|job board|jobs)$", "", name.strip(), flags=re.I)


def recent_codes(reader: GmailReader, *, minutes: int = 60, now: datetime | None = None) -> list[dict]:
    """The codes from the last `minutes`, newest first: [{company, code, received_at, subject}]."""
    now = now or datetime.now(UTC)
    mails: list[Mail] = reader.search('newer_than:1d subject:("security code" OR "verification code" OR otp OR passcode)',
                                      limit=30)
    out = []
    for m in mails:
        when = m.received_at if m.received_at.tzinfo else m.received_at.replace(tzinfo=UTC)
        if not CODE_SUBJECT.search(m.subject) or now - when > timedelta(minutes=minutes):
            continue
        code = extract_code(m.body)
        if code:
            out.append({"company": company_of(m.subject), "code": code, "received_at": when.isoformat(),
                        "subject": m.subject[:200]})
    return sorted(out, key=lambda c: c["received_at"], reverse=True)
