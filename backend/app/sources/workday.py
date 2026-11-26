"""Workday career sites (NVIDIA, Salesforce, HPE, …) via the JSON endpoint the career pages themselves use.

Workday throttles bursts, so every request is paced and backs off on 429. Jobs are filtered to India
with the site's own country facet when it has one; otherwise by searching "India".
"""

from __future__ import annotations

import httpx

from app.sources import RawJob, get_json, html_to_text, parse_ts

PAUSE = 1.5      # seconds between requests to one Workday site
MAX_PAGES = 15   # 20 jobs per page -> at most 300 India jobs per company per run


def _base(company) -> tuple[str, str]:
    host = company.host  # e.g. nvidia.wd5.myworkdayjobs.com
    tenant = host.split(".")[0]
    return f"https://{host}/wday/cxs/{tenant}/{company.site}", f"https://{host}/en-US/{company.site}"


def _india_facet(facets: list[dict]) -> tuple[str, str] | None:
    """Find the facet value meaning 'India' (country facets are named differently per site)."""
    for facet in facets or []:
        param = facet.get("facetParameter", "")
        stack = list(facet.get("values") or [])
        while stack:
            v = stack.pop()
            if "values" in v:  # nested groups (e.g. Locations > Country)
                param = v.get("facetParameter", param)
                stack.extend(v["values"])
                continue
            if (v.get("descriptor") or "").strip().lower() == "india" and "country" in param.lower():
                return param, v["id"]
    return None


class Workday:
    name = "workday"

    def list_jobs(self, company, client: httpx.Client) -> list[RawJob]:
        api, public = _base(company)
        body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
        first = get_json(client, "POST", f"{api}/jobs", json=body, pause=PAUSE)
        if not first:
            return []
        facet = _india_facet(first.get("facets", []))
        if facet:
            body["appliedFacets"] = {facet[0]: [facet[1]]}
        else:
            body["searchText"] = "India"
        jobs: list[RawJob] = []
        for page in range(MAX_PAGES):
            body["offset"] = page * 20
            data = get_json(client, "POST", f"{api}/jobs", json=body, pause=PAUSE)
            postings = (data or {}).get("jobPostings") or []
            for p in postings:
                path = p.get("externalPath") or ""
                if not path:
                    continue
                jobs.append(RawJob(
                    source=self.name,
                    external_id=f"{company.host.split('.')[0]}:{path.rsplit('_', 1)[-1]}",
                    company=company.name,
                    title=(p.get("title") or "").strip(),
                    url=f"{public}{path}",
                    location=p.get("locationsText") or "",
                    remote="remote" in (p.get("locationsText") or "").lower(),
                    extra={"path": path, "india_filtered": bool(facet)},
                ))
            if len(postings) < 20 or body["offset"] + 20 >= int((data or {}).get("total") or 0):
                break
        return jobs

    def fill_detail(self, job: RawJob, company, client: httpx.Client) -> RawJob:
        if job.description:
            return job
        api, _ = _base(company)
        d = get_json(client, "GET", f"{api}{job.extra['path']}", pause=PAUSE)
        info = (d or {}).get("jobPostingInfo") or {}
        if not info:
            return job
        locs = [info.get("location") or ""] + list(info.get("additionalLocations") or [])
        country = (info.get("country") or {}).get("descriptor")
        job.location = " | ".join(x for x in locs if x) + (f" ({country})" if country else "")
        job.description = html_to_text(info.get("jobDescription"))
        job.employment_type = info.get("timeType")
        job.posted_at = parse_ts(info.get("startDate"))
        job.apply_url = info.get("externalUrl") or job.url
        job.url = info.get("externalUrl") or job.url
        return job
