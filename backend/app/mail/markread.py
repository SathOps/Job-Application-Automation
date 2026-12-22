"""Marks "thanks for applying" receipts as read in Gmail (you asked for this on 2026-11-28).

This is the ONLY place the app changes anything in your mailbox, and the only change it can make is adding the
"read" flag to specific emails it classified as application receipts. It never deletes, moves, archives, labels or
marks anything unread; a test checks this file for any other kind of change. Reading stays in imap.py (read-only).
"""

from __future__ import annotations

import imaplib
import re

from app.mail.imap import GMAIL_IMAP, IMAP_TIMEOUT

MARK_READ_KINDS = ("received",)  # application receipts only; interviews, tests, offers and rejections stay unread
_SAFE_ID = re.compile(r"^<[^\s\"\\<>]+>$")


def mark_read(address: str, password: str, message_ids: list[str], *, imap_factory=None) -> int:  # noqa: ANN001
    """Add the read flag to these emails (found by their Message-ID). Returns how many it marked."""
    ids = [m for m in dict.fromkeys(message_ids) if _SAFE_ID.match(m or "")]
    if not ids:
        return 0
    conn = (imap_factory or (lambda: imaplib.IMAP4_SSL(GMAIL_IMAP, timeout=IMAP_TIMEOUT)))()
    marked = 0
    try:
        conn.login(address, password)
        typ, _ = conn.select("INBOX")
        if typ != "OK":
            raise RuntimeError("Couldn't open the inbox")
        for mid in ids:
            typ, data = conn.uid("SEARCH", "HEADER", "Message-ID", f'"{mid}"')
            if typ != "OK":
                continue
            for uid in (data[0] or b"").split():
                typ, _ = conn.uid("STORE", uid, "+FLAGS", r"(\Seen)")
                marked += typ == "OK"
        return marked
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
