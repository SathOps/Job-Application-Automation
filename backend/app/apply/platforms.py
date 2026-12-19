"""Where each supported job site's application form lives, and how to tell that YOU submitted it.

The app only fills forms; it has no knowledge of submit buttons on purpose.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import Job

SUCCESS = re.compile(
    r"thank you for (applying|your application|your interest)|application (has been |was )?(successfully )?"
    r"(submitted|received|sent)|we('ve| have) received your application|thanks for applying", re.I)


@dataclass(frozen=True)
class Platform:
    name: str
    ready: str             # selector that exists once the form has loaded


PLATFORMS = {
    "greenhouse": Platform("greenhouse", "#first_name, input[name='job_application[first_name]']"),
    # Lever is NOT here: it rejects forms sent from an automated browser ("There was an error verifying your
    # application"), even after you solve its CAPTCHA. Lever jobs open in your own Chrome via the extension.
    # Ashby is NOT here either (2026-11-29): its spam filter flagged a form sent from the app's automated Chrome
    # ("Your application submission was flagged as possible spam") and showed picture CAPTCHAs. Ashby jobs open in
    # your own Chrome via the extension, like Lever.
    # Checked 2026-12-19 and NOT here, because each shows a CAPTCHA or a bot check that only you may answer: Keka (a
    # picture of letters on every form), Zoho Recruit, Freshteam, Recruitee (hCaptcha), Workable and Rippling (Turnstile).
}


def apply_url(job: Job) -> str | None:
    """The page with the application form, or None if this site isn't supported yet."""
    token, _, jid = (job.external_id or "").partition(":")
    if not jid:
        return None
    if job.source == "greenhouse":
        # The embedded form works even for companies whose job pages redirect to their own careers site.
        return f"https://job-boards.greenhouse.io/embed/job_app?for={token}&token={jid}"
    if job.source == "lever":
        return f"https://jobs.lever.co/{token}/{jid}/apply"
    if job.source == "ashby":
        return f"https://jobs.ashbyhq.com/{token}/{jid}/application"
    if job.source == "keka":
        return f"https://{token}.keka.com/careers/applyjob/{jid}"
    return None


# Forms with no account and no login that the extension can open and fill one after another in your own Chrome
# ("Fill the next 5"). You check each one, solve any CAPTCHA and press Submit. Never sites you're logged in to.
TAB_SOURCES = ("lever", "ashby", "keka")


def platform_for(job: Job) -> Platform | None:
    return PLATFORMS.get(job.source)


def fill_method(job: Job) -> str:
    """'app': the app fills it in its own Chrome window (company career sites, no account involved).
    'extension': you open it in your own Chrome and click the extension's Fill button (sites where you're logged
    in, or that need an account: LinkedIn, Internshala, Unstop, Wellfound, Naukri, Workday, SmartRecruiters…)."""
    return "app" if apply_url(job) and platform_for(job) else "extension"


APP_SOURCES = tuple(PLATFORMS)
