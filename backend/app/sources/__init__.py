"""Job sources: public job-board APIs that company career sites run on.

Each source lists a company's open jobs cheaply (title + location), and fills in the full
description only for jobs that survive the first filters, to keep requests low.
"""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Protocol

import httpx

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) personal-job-search/0.1"


@dataclass
class RawJob:
    source: str
    external_id: str
    company: str
    title: str
    url: str
    location: str = ""
    remote: bool = False
    description: str | None = None
    apply_url: str | None = None
    posted_at: datetime | None = None
    compensation: str | None = None
    employment_type: str | None = None  # as the board states it (Intern, FullTime, ...)
    extra: dict = field(default_factory=dict)  # source-specific bits needed to fetch details


class Company(Protocol):
    name: str
    ats: str
    token: str


class Source(Protocol):
    name: str

    def list_jobs(self, company: Company, client: httpx.Client) -> list[RawJob]: ...

    def fill_detail(self, job: RawJob, company: Company, client: httpx.Client) -> RawJob: ...


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}
    HIDDEN = {"style", "script", "head", "title"}  # their text is code / metadata, not something to read

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):  # noqa: ANN001, ARG002
        if tag in self.HIDDEN:
            self.hidden += 1
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("• ")

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):  # noqa: ANN001
        if not self.hidden:
            self.parts.append(data)


def html_to_text(raw: str | None) -> str:
    """Strip HTML (handles entity-escaped HTML too) into readable plain text."""
    if not raw:
        return ""
    if "&lt;" in raw and "<" not in raw:
        raw = html.unescape(raw)
    parser = _TextExtractor()
    parser.feed(raw)
    text = html.unescape("".join(parser.parts)).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


_CSS_BLOCK = re.compile(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}|[^{}\n]{0,300}?\{[^{}]*(?:\}|$)")


def strip_css(text: str | None) -> str:
    """Remove stylesheet code that leaked into an email's text (older emails were saved before <style> was skipped)."""
    if not text or text.count("{") < 2 or not re.search(r"\{[^{}]*:[^{}]*;", text):
        return text or ""
    out = _CSS_BLOCK.sub(" ", text)
    out = re.sub(r"@import\s+[^;\s]*;?|@font-face|<!--|-->|@[\w-]*$", " ", out)
    return re.sub(r"[ \t]*\n[ \t\n]*", "\n", re.sub(r"[ \t]+", " ", out)).strip()


def parse_ts(value) -> datetime | None:  # noqa: ANN001
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            ts = value / 1000 if value > 1e11 else value
            return datetime.fromtimestamp(ts, UTC).replace(tzinfo=None)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except (ValueError, OSError):
        return None


class RateLimited(Exception):
    pass


def get_json(client: httpx.Client, method: str, url: str, *, pause: float = 0.0, retries: int = 3, **kw):
    """HTTP request with polite pacing and backoff on 429/5xx. Raises RateLimited if it never succeeds."""
    delay = 4.0
    for attempt in range(retries):
        if pause:
            time.sleep(pause)
        resp = client.request(method, url, **kw)
        if resp.status_code == 404:
            return None
        if resp.status_code in (429, 502, 503, 504):
            if attempt == retries - 1:
                raise RateLimited(f"{resp.status_code} from {httpx.URL(url).host}")
            time.sleep(delay)
            delay *= 2
            continue
        resp.raise_for_status()
        return resp.json()
    return None


def get_source(ats: str) -> Source:
    from app.sources import ashby, greenhouse, keka, lever, smartrecruiters, workday

    registry = {
        "greenhouse": greenhouse.Greenhouse(),
        "lever": lever.Lever(),
        "ashby": ashby.Ashby(),
        "smartrecruiters": smartrecruiters.SmartRecruiters(),
        "workday": workday.Workday(),
        "keka": keka.Keka(),
    }
    try:
        return registry[ats]
    except KeyError as exc:
        raise ValueError(f"Unknown job board type '{ats}'") from exc


def make_client() -> httpx.Client:
    return httpx.Client(timeout=30, follow_redirects=True,
                        headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
