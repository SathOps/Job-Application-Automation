"""Reads job-related emails from Gmail over IMAP, strictly read-only.

- The inbox is opened with EXAMINE (read-only), and messages are fetched with BODY.PEEK, so nothing is marked as
  read, moved, labelled or deleted.
- Gmail's own search narrows it to likely job emails from the last N days.
- Only messages not seen before are downloaded in full.
"""

from __future__ import annotations

import email
import imaplib
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from app.sources import html_to_text

GMAIL_IMAP = "imap.gmail.com"
SEARCH = ('newer_than:{days}d -in:sent -in:chats (application OR applying OR applied OR interview OR candidate OR '
          'candidacy OR offer OR assessment OR shortlisted OR "next steps" OR unfortunately OR recruiting OR '
          'recruitment OR internship OR "thank you for your interest")')


@dataclass
class Mail:
    message_id: str
    received_at: datetime | None
    sender: str            # "Name <addr@domain>"
    sender_domain: str
    subject: str
    body: str              # plain text, trimmed


def gmail_settings() -> dict:
    return {
        "address": os.environ.get("GMAIL_ADDRESS", "").strip(),
        "password": os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip(),
        "notify_to": os.environ.get("NOTIFY_EMAIL_TO", "").strip(),
    }


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value))).strip()
    except Exception:  # noqa: BLE001
        return value.strip()


def _body(msg: email.message.Message) -> str:
    plain, html = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() == "multipart" or part.get_filename():
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        (plain if ctype == "text/plain" else html).append(text)
    text = "\n".join(plain) if plain else html_to_text("\n".join(html))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:20000]


def parse_message(raw: bytes) -> Mail:
    msg = email.message_from_bytes(raw)
    sender = _decode(msg.get("From"))
    addr = parseaddr(sender)[1].lower()
    try:
        when = parsedate_to_datetime(msg.get("Date"))
        when = when.astimezone(UTC).replace(tzinfo=None) if when.tzinfo else when  # stored as naive UTC
    except Exception:  # noqa: BLE001
        when = None
    return Mail(
        message_id=(msg.get("Message-ID") or "").strip() or f"<no-id:{hash(raw)}>",
        received_at=when, sender=sender, sender_domain=addr.split("@")[-1] if "@" in addr else "",
        subject=_decode(msg.get("Subject")), body=_body(msg),
    )

# Without a limit, a check that was running when the Mac went to sleep waits for ever and no later check starts
IMAP_TIMEOUT = 60


class GmailReader:
    def __init__(self, address: str, app_password: str, *, imap_factory=None):  # noqa: ANN001
        self.address, self.password = address, app_password
        self.imap_factory = imap_factory or (lambda: imaplib.IMAP4_SSL(GMAIL_IMAP, timeout=IMAP_TIMEOUT))

    def raw_by_message_id(self, message_id: str) -> bytes | None:
        """One email's raw bytes, found by its Message-ID (read-only, never marked read)."""
        if not re.fullmatch(r"<[^\s\"\\<>]+>", message_id or ""):
            return None
        conn = self.imap_factory()
        try:
            conn.login(self.address, self.password)
            typ, _ = conn.select("INBOX", readonly=True)  # EXAMINE: read-only
            if typ != "OK":
                raise RuntimeError("Couldn't open the inbox")
            typ, data = conn.uid("SEARCH", "HEADER", "Message-ID", f'"{message_id}"')
            uids = (data[0] or b"").split() if typ == "OK" else []
            if not uids:
                return None
            typ, full = conn.uid("FETCH", uids[-1], "(BODY.PEEK[])")  # PEEK: never marks it as read
            return full[0][1] if typ == "OK" and full and isinstance(full[0], tuple) else None
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass

    def search(self, gmail_query: str, limit: int = 30) -> list[Mail]:
        """Emails matching a Gmail search (read-only, never marked read), oldest first."""
        conn = self.imap_factory()
        try:
            conn.login(self.address, self.password)
            typ, _ = conn.select("INBOX", readonly=True)  # EXAMINE: read-only
            if typ != "OK":
                raise RuntimeError("Couldn't open the inbox")
            conn.literal = gmail_query.encode()
            typ, data = conn.uid("SEARCH", "X-GM-RAW")
            if typ != "OK":
                raise RuntimeError("Gmail search failed")
            mails: list[Mail] = []
            for uid in (data[0] or b"").split()[-limit:]:
                typ, full = conn.uid("FETCH", uid, "(BODY.PEEK[])")  # PEEK: never marks it as read
                if typ == "OK" and full and isinstance(full[0], tuple):
                    mails.append(parse_message(full[0][1]))
            return mails
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass

    def fetch(self, days: int, known_ids: set[str], limit: int = 300) -> list[Mail]:
        """Job-related emails from the last `days` days that aren't in `known_ids`, oldest first."""
        conn = self.imap_factory()
        try:
            conn.login(self.address, self.password)
            typ, _ = conn.select("INBOX", readonly=True)  # EXAMINE: read-only
            if typ != "OK":
                raise RuntimeError("Couldn't open the inbox")
            # The search has quoted phrases in it, so it's sent as an IMAP literal rather than a quoted string.
            conn.literal = SEARCH.format(days=days).encode()
            typ, data = conn.uid("SEARCH", "X-GM-RAW")
            if typ != "OK":
                raise RuntimeError("Gmail search failed")
            uids = (data[0] or b"").split()[-limit:]
            mails: list[Mail] = []
            for uid in uids:
                typ, hdr = conn.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                mid = ""
                if typ == "OK" and hdr and isinstance(hdr[0], tuple):
                    m = re.search(rb"Message-ID:\s*(<[^>]+>)", hdr[0][1], re.I)
                    mid = m.group(1).decode(errors="replace") if m else ""
                if mid and mid in known_ids:
                    continue
                typ, full = conn.uid("FETCH", uid, "(BODY.PEEK[])")  # PEEK: never marks it as read
                if typ == "OK" and full and isinstance(full[0], tuple):
                    mails.append(parse_message(full[0][1]))
            return mails
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass
