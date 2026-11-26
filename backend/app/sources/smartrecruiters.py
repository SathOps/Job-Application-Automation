"""SmartRecruiters public postings API (no key). Listing is cheap; descriptions need one call per job."""

from __future__ import annotations

import httpx

from app.sources import RawJob, get_json, html_to_text, parse_ts

LIST = "https://api.smartrecruiters.com/v1/companies/{token}/postings"
DETAIL = "https://api.smartrecruiters.com/v1/companies/{token}/postings/{pid}"


class SmartRecruiters:
    name = "smartrecruiters"

    def list_jobs(self, company, client: httpx.Client) -> list[RawJob]:
        jobs: list[RawJob] = []
        offset = 0
        while offset < 1000:  # India-only listing; capped to stay polite
            data = get_json(client, "GET", LIST.format(token=company.token),
                            params={"country": "in", "limit": 100, "offset": offset})
            if not data:
                break
            for p in data.get("content", []):
                loc = p.get("location") or {}
                location = ", ".join(x for x in (loc.get("city"), loc.get("region"), "India") if x)
                jobs.append(RawJob(
                    source=self.name,
                    external_id=f"{company.token}:{p['id']}",
                    company=company.name,
                    title=(p.get("name") or "").strip(),
                    url=f"https://jobs.smartrecruiters.com/{company.token}/{p['id']}",
                    location=location,
                    remote=bool(loc.get("remote")),
                    posted_at=parse_ts(p.get("releasedDate")),
                    employment_type=(p.get("typeOfEmployment") or {}).get("label"),
                    extra={"pid": p["id"], "experience": (p.get("experienceLevel") or {}).get("label")},
                ))
            offset += 100
            if offset >= int(data.get("totalFound") or 0):
                break
        return jobs

    def fill_detail(self, job: RawJob, company, client: httpx.Client) -> RawJob:
        if job.description:
            return job
        d = get_json(client, "GET", DETAIL.format(token=company.token, pid=job.extra["pid"]), pause=0.3)
        if not d:
            return job
        sections = ((d.get("jobAd") or {}).get("sections")) or {}
        parts = [f"{s.get('title', '')}\n{html_to_text(s.get('text'))}" for s in sections.values() if isinstance(s, dict)]
        if job.extra.get("experience"):
            parts.insert(0, f"Experience level: {job.extra['experience']}")
        job.description = "\n\n".join(parts).strip()
        job.apply_url = d.get("applyUrl") or d.get("postingUrl") or job.url
        job.url = d.get("postingUrl") or job.url
        return job
