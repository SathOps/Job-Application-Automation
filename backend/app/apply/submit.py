"""Auto-submit (you turned it on 2026-11-28): the ONLY code in the app that presses a Submit button.

It submits only when ALL of these hold, otherwise the filled form stays open in Chrome for you:
- the site needs no account (Greenhouse, Ashby company career pages), so there's nothing to get banned;
- every answer came from your profile or your saved answers: nothing written or chosen by the AI;
- nothing required is missing and your resume is attached;
- no CAPTCHA is showing (they're never solved or worked around: you handle those).
After clicking it waits for the site's "application received" page; anything else (an error, a CAPTCHA that
appears after the click, no confirmation) leaves the tab open for you. Turn it off with
settings.submitting: never in data/profile.yaml.
"""

from __future__ import annotations

import re
import time

from app.apply import platforms

AUTO_SOURCES = ("greenhouse", "ashby")  # no login, no account: nothing that can be banned (Lever rejects automated
# browsers, so its jobs go through the extension in your own Chrome)
TRUSTED = {"profile", "answer_bank", "resume", "skipped"}  # where an answer may come from for auto-submit

# The form's own submit button, per site (the generic one last)
SUBMIT_BUTTONS = {
    "greenhouse": ["#submit_app", "button[type=submit]:has-text('Submit')", "input[type=submit]"],
    "lever": ["#btn-submit", "button[type=submit]:has-text('Submit')", "button:has-text('Submit application')"],
    "ashby": ["button:has-text('Submit Application')", "button[type=submit]:has-text('Submit')"],
}
CAPTCHA = ("iframe[src*='recaptcha/api2/anchor']", "iframe[src*='recaptcha/api2/bframe']", "iframe[src*='hcaptcha']",
           "iframe[src*='recaptcha/enterprise/bframe']", "iframe[src*='/bframe']", "iframe[title*='challenge' i]",
           "iframe[src*='challenges.cloudflare.com']", ".g-recaptcha", ".h-captcha", "#captcha")
CODE_STEP = re.compile(r"security code|verification code|code (was|has been) sent|enter the (\d+|eight)[- ]character code",
                       re.I)
ERRORS = re.compile(r"(this field is required|is required|please (fill|complete|enter|select)|invalid|"
                    r"there (was|were) (an )?(error|problem)s?|couldn'?t submit|something went wrong)", re.I)


def enabled(settings_submitting: str | None) -> bool:
    return (settings_submitting or "never").strip().lower() in ("safe", "auto", "auto_safe")


def why_not(source: str, rows: list[dict], resume: str | None) -> str | None:
    """Why this filled form must NOT be auto-submitted (None when it's safe to)."""
    if source not in AUTO_SOURCES:
        return f"{source.title()} is submitted by you in your own Chrome (it needs your account or refuses automated browsers)"
    if resume is None:
        return "Resume not attached"
    ai = [r["label"] for r in rows if r.get("source") == "ai"]
    if ai:
        return f"Has {len(ai)} AI-written answer{'s' if len(ai) > 1 else ''}: check {'them' if len(ai) > 1 else 'it'} and submit"
    if any(r.get("required") and not r.get("value") and r.get("source") != "skipped" for r in rows):
        return "A required question is unanswered"
    odd = [r["label"] for r in rows if r.get("value") and r.get("source") not in TRUSTED]
    if odd:
        return "Some answers didn't come from your profile: check them and submit"
    return None


def captcha_showing(page) -> bool:  # noqa: ANN001
    for sel in CAPTCHA:
        try:
            loc = page.locator(sel)
            if any(loc.nth(i).is_visible() for i in range(min(loc.count(), 5))):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _submit_button(page, source: str):  # noqa: ANN001
    for sel in SUBMIT_BUTTONS.get(source, []):
        loc = page.locator(sel)
        for i in range(min(loc.count(), 5)):
            b = loc.nth(i)
            if b.is_visible() and b.is_enabled():
                return b
    return None


def _page_state(page) -> tuple[str, str]:  # noqa: ANN001
    try:
        return page.url, page.inner_text("body", timeout=3000)[:20000]
    except Exception:  # noqa: BLE001  (navigating)
        return page.url, ""


def confirmed(page, source: str, before_url: str, success_before: bool) -> bool:  # noqa: ANN001
    """The site's own "application received" page, not text that was on the form already ("once your
    application has been received, we'll…" in a job description)."""
    url, body = _page_state(page)
    if url != before_url and ("confirmation" in url or url.rstrip("/").endswith(("/thanks", "/thank-you"))):
        return True
    if not platforms.SUCCESS.search(body):
        return False
    return not success_before or _submit_button(page, source) is None


def submit(page, source: str, *, wait_seconds: float = 25) -> tuple[bool, str]:  # noqa: ANN001
    """Press the form's Submit button and wait for the site to confirm. Returns (submitted, what happened)."""
    if source not in AUTO_SOURCES:
        return False, "Not a site the app submits on"
    if captcha_showing(page):
        return False, "A CAPTCHA is showing: solve it and submit"
    button = _submit_button(page, source)
    if button is None:
        return False, "Couldn't find the Submit button: submit it yourself"
    before_url, before_body = _page_state(page)
    code_before = bool(CODE_STEP.search(before_body))
    success_before = bool(platforms.SUCCESS.search(before_body))
    button.scroll_into_view_if_needed()
    page.wait_for_timeout(600)
    button.click()
    end = time.monotonic() + wait_seconds
    while time.monotonic() < end:
        page.wait_for_timeout(1000)
        if confirmed(page, source, before_url, success_before):
            return True, "Submitted automatically (the site confirmed it)"
        if captcha_showing(page):
            return False, "The site asked for a CAPTCHA after Submit: solve it and submit"
        if not code_before and CODE_STEP.search(_page_state(page)[1]):
            return False, ("The site emailed you a security code: copy it from the dashboard's Security codes box "
                           "into this tab and press Submit")
    try:
        body = page.inner_text("body", timeout=3000)[:20000]
    except Exception:  # noqa: BLE001
        body = ""
    if ERRORS.search(body):
        return False, "The site showed an error after Submit: check the tab"
    if form_gone(page, source):
        # Greenhouse's embedded form closes without a "thank you" text the app can read (Prodigal and Rubrik,
        # 2026-11-28: both sent their receipt email within a minute). The inbox check confirms it.
        return True, "Submitted automatically (the form closed after Submit; the receipt email will confirm it)"
    return False, "Pressed Submit but the site didn't confirm: check the tab"


def form_gone(page, source: str) -> bool:  # noqa: ANN001
    """After Submit: no submit button and no fillable fields left, and no CAPTCHA asking for you."""
    if captcha_showing(page) or _submit_button(page, source) is not None:
        return False
    try:
        inputs = page.locator("input:visible, textarea:visible, select:visible")
        return inputs.count() <= 1
    except Exception:  # noqa: BLE001
        return False
