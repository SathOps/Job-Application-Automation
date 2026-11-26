"""Greenhouse job boards: https://developers.greenhouse.io/job-board.html (public, no key)."""

from __future__ import annotations

import httpx

from app.sources import RawJob, get_json, html_to_text, parse_ts

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


class Greenhouse:
    name = "greenhouse"

    def list_jobs(self, company, client: httpx.Client) -> list[RawJob]:
        # content=true returns descriptions in the same call, so no per-job detail requests are needed.
        data = get_json(client, "GET", API.format(token=company.token), params={"content": "true"})
        if not data:
            return []
        jobs = []
        for j in data.get("jobs", []):
            location = (j.get("location") or {}).get("name") or ""
            offices = ", ".join(o.get("name", "") for o in j.get("offices") or [] if o.get("name"))
            if offices and offices.lower() not in location.lower():
                location = f"{location} | {offices}" if location else offices
            jobs.append(RawJob(
                source=self.name,
                external_id=f"{company.token}:{j['id']}",
                company=company.name,
                title=j.get("title", "").strip(),
                url=j.get("absolute_url") or "",
                apply_url=j.get("absolute_url"),
                location=location,
                remote="remote" in location.lower(),
                description=html_to_text(j.get("content")),
                posted_at=parse_ts(j.get("first_published") or j.get("updated_at")),
            ))
        return jobs

    def fill_detail(self, job: RawJob, company, client) -> RawJob:  # noqa: ARG002
        return job
