"""Lever postings API: https://github.com/lever/postings-api (public, no key)."""

from __future__ import annotations

import httpx

from app.sources import RawJob, get_json, html_to_text, parse_ts

API = "https://api.lever.co/v0/postings/{token}"


def _salary(sr: dict | None) -> str | None:
    if not sr or not sr.get("min"):
        return None
    cur = sr.get("currency", "")
    interval = (sr.get("interval") or "").replace("-", " ")
    return f"{cur} {sr['min']:,}–{sr.get('max', sr['min']):,} {interval}".strip()


class Lever:
    name = "lever"

    def list_jobs(self, company, client: httpx.Client) -> list[RawJob]:
        data = get_json(client, "GET", API.format(token=company.token), params={"mode": "json"})
        if not isinstance(data, list):
            return []
        jobs = []
        for j in data:
            cats = j.get("categories") or {}
            locs = cats.get("allLocations") or [cats.get("location") or ""]
            location = " | ".join(x for x in locs if x)
            parts = [j.get("descriptionPlain") or html_to_text(j.get("description"))]
            for lst in j.get("lists") or []:
                parts.append(f"{lst.get('text', '')}\n{html_to_text(lst.get('content'))}")
            parts.append(j.get("additionalPlain") or "")
            jobs.append(RawJob(
                source=self.name,
                external_id=f"{company.token}:{j['id']}",
                company=company.name,
                title=(j.get("text") or "").strip(),
                url=j.get("hostedUrl") or "",
                apply_url=j.get("applyUrl"),
                location=location,
                remote=(j.get("workplaceType") == "remote") or "remote" in location.lower(),
                description="\n\n".join(p for p in parts if p).strip(),
                posted_at=parse_ts(j.get("createdAt")),
                compensation=_salary(j.get("salaryRange")),
                employment_type=cats.get("commitment"),
            ))
        return jobs

    def fill_detail(self, job: RawJob, company, client) -> RawJob:  # noqa: ARG002
        return job
