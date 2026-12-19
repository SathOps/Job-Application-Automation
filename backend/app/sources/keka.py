"""Keka careers pages (<company>.keka.com/careers): used by many Indian companies. One public call returns every open
job with its description. No account is needed to apply, but every form ends with a picture CAPTCHA, so the app never
submits these: the extension fills them in your own Chrome, and you type the letters and press Apply."""

from __future__ import annotations

import re

import httpx

from app.sources import RawJob, get_json, html_to_text, parse_ts

LIST = "https://{token}.keka.com/careers/api/jobs/default/active"


def _location(j: dict) -> str:
    out = []
    for p in j.get("jobLocations") or []:
        city = (p.get("city") or p.get("name") or "").strip(" .,")
        parts = [x for x in (city, (p.get("state") or "").strip(" .,"), p.get("countryName") or "India") if x]
        out.append(", ".join(dict.fromkeys(parts)))
    return "; ".join(dict.fromkeys(out)) or "India"


def _experience(text: str | None) -> str:
    """Their "experience" box is free text ("0- 1 year", "3-6", "Freshers"): put it in words the filters read."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return ""
    m = re.match(r"(\d{1,2})\s*(?:\+|-|–|—|to)?\s*(\d{1,2})?", t)
    if not m or re.search(r"month", t, re.I):
        return f"Experience: {t}"
    low, high = int(m.group(1)), m.group(2)
    return f"Experience required: {low}-{int(high)} years" if high else f"Experience required: {low}+ years"


class Keka:
    name = "keka"

    def list_jobs(self, company, client: httpx.Client) -> list[RawJob]:
        data = get_json(client, "GET", LIST.format(token=company.token))
        jobs = []
        for j in data if isinstance(data, list) else []:
            location = _location(j)
            jobs.append(RawJob(
                source=self.name,
                external_id=f"{company.token}:{j['id']}",
                company=company.name,
                title=(j.get("title") or "").strip(),
                url=f"https://{company.token}.keka.com/careers/jobdetails/{j['id']}",
                apply_url=f"https://{company.token}.keka.com/careers/applyjob/{j['id']}",
                location=location,
                remote="remote" in location.lower(),
                description="\n\n".join(x for x in (_experience(j.get("experience")), html_to_text(j.get("description"))) if x),
                posted_at=parse_ts(j.get("publishedOn")),
            ))
        return jobs

    def fill_detail(self, job: RawJob, company, client) -> RawJob:  # noqa: ARG002
        return job
