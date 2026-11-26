"""Ashby public job board API: https://developers.ashbyhq.com/docs/public-job-posting-api (no key)."""

from __future__ import annotations

import httpx

from app.sources import RawJob, get_json, html_to_text, parse_ts

API = "https://api.ashbyhq.com/posting-api/job-board/{token}"


class Ashby:
    name = "ashby"

    def list_jobs(self, company, client: httpx.Client) -> list[RawJob]:
        data = get_json(client, "GET", API.format(token=company.token), params={"includeCompensation": "true"})
        if not data:
            return []
        jobs = []
        for j in data.get("jobs", []):
            if j.get("isListed") is False:
                continue
            locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
            address = ((j.get("address") or {}).get("postalAddress") or {})
            country = address.get("addressCountry")
            location = " | ".join(dict.fromkeys(x for x in locs if x))
            if country and country.lower() not in location.lower():
                location = f"{location} ({country})" if location else country
            comp = (j.get("compensation") or {}).get("compensationTierSummary")
            jobs.append(RawJob(
                source=self.name,
                external_id=f"{company.token}:{j['id']}",
                company=company.name,
                title=(j.get("title") or "").strip(),
                url=j.get("jobUrl") or "",
                apply_url=j.get("applyUrl"),
                location=location,
                remote=bool(j.get("isRemote")) or j.get("workplaceType") == "Remote",
                description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
                posted_at=parse_ts(j.get("publishedAt")),
                compensation=comp,
                employment_type=j.get("employmentType"),
            ))
        return jobs

    def fill_detail(self, job: RawJob, company, client) -> RawJob:  # noqa: ARG002
        return job
