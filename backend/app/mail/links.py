"""The links in one email (the test, the interview booking, the meeting), for the Inbox page's "Find links".

Read on demand from your inbox, read-only (never marked read), and not saved: the email may hold personal test links.
"""

from __future__ import annotations

import email
import re
from html.parser import HTMLParser
from urllib.parse import unquote

ACTION = re.compile(
    r"hackerrank|hackerearth|codility|codesignal|coderbyte|mettl|mercer|testgorilla|imocha|karat|interviewing\.io|"
    r"hirevue|harver|pymetrics|talview|unstop\.com/(o|test|assessment|quiz)|internshala\.com/.*(assessment|interview)|"
    r"assessment|assignment|challenge|\btest\b|quiz|calendly|goodtime|ashbyhq\.com/.*(schedul|interview)|"
    r"greenhouse\.io/.*(schedul|interview)|schedul|book|availability|interview|zoom\.us|meet\.google|teams\.microsoft|"
    r"webex|whereby|lever\.co/.*interview", re.I)
JUNK = re.compile(r"unsubscribe|opt-?out|preferences|privacy|terms|cookie|policy|facebook\.com|twitter\.com|x\.com/|"
                  r"instagram\.com|youtube\.com|linkedin\.com/(company|school|in/)|glassdoor|apps\.apple|play\.google|"
                  r"\.(png|jpe?g|gif|svg|ico)(\?|$)|/open\?|/o\.gif|pixel|beacon|support\.google|help\.", re.I)
URL = re.compile(r"https?://[^\s<>\"')\]]+", re.I)


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):  # noqa: ANN001
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag == "a" and self._href:
            self.links.append((self._href.strip(), re.sub(r"\s+", " ", "".join(self._text)).strip()))
            self._href = None


def extract_links(raw: bytes, limit: int = 8) -> list[dict]:
    """[{url, text, action}] — the links that matter first (tests, scheduling, meetings), junk dropped."""
    msg = email.message_from_bytes(raw)
    found: list[tuple[str, str]] = []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html") or part.get_filename():
            continue
        try:
            text = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if ctype == "text/html":
            p = _Anchors()
            try:
                p.feed(text)
            except Exception:  # noqa: BLE001
                pass
            found += p.links
        else:
            found += [(u, "") for u in URL.findall(text)]
    out, seen = [], set()
    for url, label in found:
        url = url.replace("&amp;", "&").rstrip(".,;")
        plain = unquote(unquote(url))  # tracking redirects wrap the real address: "…/CL0/https:%2F%2Fwww.linkedin.com…"
        if not url.lower().startswith(("http://", "https://")) or url in seen or JUNK.search(plain) or \
                (label and JUNK.search(label)):
            continue
        seen.add(url)
        out.append({"url": url, "text": label[:80], "action": bool(ACTION.search(plain) or ACTION.search(label))})
    out.sort(key=lambda link: not link["action"])  # stable: the email's own order within each group
    return out[:limit]
