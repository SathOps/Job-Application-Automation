"""Job-board search: LinkedIn, Internshala, Unstop and Wellfound, read from their PUBLIC pages only.

Nothing here logs in or touches your accounts. Requests are few and paced (each board gets a small request
budget per search), and a board that starts refusing (HTTP 429/403) is simply skipped until the next search.
You apply to these jobs yourself, in your own Chrome, with the extension's Fill button.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import quote_plus

import httpx

from app.sources import RawJob, html_to_text, parse_ts

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9",
}


class BoardBlocked(Exception):
    """The site refused (rate limit / bot check): stop using it for this search."""


@dataclass
class SearchPlan:
    keywords: dict[str, list[str]]                 # role family -> search terms
    internshala_categories: dict[str, list[str]]
    families: list[str]                            # ranked
    max_requests: int = 30
    budgets: dict[str, int] = field(default_factory=dict)    # per-board request budget
    pauses: dict[str, float] = field(default_factory=dict)   # per-board seconds between requests
    focus_families: list[str] = field(default_factory=list)  # searched first, with all their keywords
    focus_locations: list[str] = field(default_factory=list)  # e.g. Hyderabad: searched on its own first

    def ordered_families(self) -> list[str]:
        return [f for f in self.families if f in self.focus_families] + \
               [f for f in self.families if f not in self.focus_families]

    def terms(self, per_family: int = 1, focus_per_family: int = 3) -> list[str]:
        """Search terms, best first: every keyword of your focus families, then the top one(s) of the rest.
        Budgets run out from the end, so the least important searches are the ones dropped."""
        out: list[str] = []
        for fam in self.ordered_families():
            n = focus_per_family if fam in self.focus_families else per_family
            for t in (self.keywords.get(fam) or [])[:n]:
                if t not in out:
                    out.append(t)
        return out

    def focus_terms(self) -> list[str]:
        """The top keyword of each focus family (for the city-specific searches)."""
        out: list[str] = []
        for fam in self.ordered_families():
            if fam in self.focus_families and self.keywords.get(fam):
                t = self.keywords[fam][0]
                if t not in out:
                    out.append(t)
        return out

    def categories(self) -> tuple[list[str], list[str]]:
        """Internshala categories: (focus families', everyone else's)."""
        focus: list[str] = []
        rest: list[str] = []
        for fam in self.ordered_families():
            for c in self.internshala_categories.get(fam) or []:
                target = focus if fam in self.focus_families else rest
                if c not in focus and c not in rest:
                    target.append(c)
        return focus, rest


@dataclass
class Budget:
    left: int
    pause: float = 2.5
    used: int = 0
    _last: float = field(default=0.0)

    def take(self) -> None:
        if self.left <= 0:
            raise BoardBlocked("request budget used up")
        wait = self.pause - (time.monotonic() - self._last)
        if wait > 0 and self._last:
            time.sleep(wait)
        self._last = time.monotonic()
        self.left -= 1
        self.used += 1


def _get(client: httpx.Client, budget: Budget, url: str, **kw) -> httpx.Response:
    budget.take()
    r = client.get(url, headers=BROWSER_HEADERS, **kw)
    if r.status_code in (403, 429, 999):
        raise BoardBlocked(f"{r.status_code} from {httpx.URL(url).host}")
    return r


def _text(fragment: str | None) -> str:
    if not fragment:
        return ""
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


# ----------------------------------------------------------------------------- LinkedIn (guest job search)

class LinkedIn:
    name = "linkedin"
    SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    DETAIL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{id}"

    def search(self, plan: SearchPlan, client: httpx.Client, budget: Budget) -> list[RawJob]:
        jobs: dict[str, RawJob] = {}
        # Your focus city first (AI roles in Hyderabad), then all of India.
        searches = [(t, f"{city}, India") for city in plan.focus_locations for t in plan.focus_terms()]
        searches += [(t, "India") for t in plan.terms(per_family=1, focus_per_family=1)]
        for term, where in searches[:max(1, budget.left // 2)]:  # keep half the budget for job details
            # f_E=1,2: internship + entry level · f_TPR=r604800: posted in the last week
            r = _get(client, budget, self.SEARCH, params={"keywords": term, "location": where, "f_E": "1,2",
                                                          "f_TPR": "r604800", "start": 0})
            for job in self.parse_cards(r.text):
                jobs.setdefault(job.external_id, job)
        return list(jobs.values())

    @staticmethod
    def parse_cards(html: str) -> list[RawJob]:
        out = []
        for card in re.findall(r"<li>(.*?)</li>", html, re.S):
            jid = re.search(r"urn:li:jobPosting:(\d+)", card)
            if not jid:
                continue
            link = re.search(r'class="base-card__full-link[^"]*"[^>]*href="([^"?]+)', card)
            title = re.search(r'class="base-search-card__title"[^>]*>(.*?)</h3>', card, re.S)
            company = re.search(r'class="base-search-card__subtitle"[^>]*>(.*?)</h4>', card, re.S)
            loc = re.search(r'class="job-search-card__location"[^>]*>(.*?)</span>', card, re.S)
            when = re.search(r'<time[^>]*datetime="([^"]+)"', card)
            out.append(RawJob(
                source="linkedin", external_id=jid.group(1), company=_text(company.group(1)) if company else "?",
                title=_text(title.group(1)) if title else "?",
                url=unescape(link.group(1)) if link else f"https://www.linkedin.com/jobs/view/{jid.group(1)}",
                location=_text(loc.group(1)) if loc else "", posted_at=parse_ts(when.group(1)) if when else None,
            ))
        return out

    def fill_detail(self, job: RawJob, client: httpx.Client, budget: Budget) -> RawJob:
        r = _get(client, budget, self.DETAIL.format(id=job.external_id))
        html = r.text
        desc = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', html, re.S)
        crit_names = [_text(x) for x in re.findall(r'description__job-criteria-subheader[^>]*>(.*?)</h3>', html, re.S)]
        crit_vals = [_text(x) for x in re.findall(r'description__job-criteria-text[^>]*>(.*?)</span>', html, re.S)]
        criteria = dict(zip(crit_names, crit_vals, strict=False))
        seniority = criteria.get("Seniority level", "")
        emp = criteria.get("Employment type", "")
        header = "; ".join(f"{k}: {v}" for k, v in criteria.items() if v)
        job.description = (header + "\n\n" if header else "") + html_to_text(desc.group(1) if desc else "")
        job.employment_type = "Intern" if emp.lower() == "internship" or seniority.lower() == "internship" else emp
        job.extra["seniority"] = seniority
        job.extra["apply"] = "company site" if "offsite-apply" in html else "easy apply"
        return job


# ----------------------------------------------------------------------------- Internshala

class Internshala:
    name = "internshala"
    BASE = "https://internshala.com"

    def search(self, plan: SearchPlan, client: httpx.Client, budget: Budget) -> list[RawJob]:
        jobs: dict[str, RawJob] = {}
        focus, rest = plan.categories()
        cities = [re.sub(r"[^a-z]+", "-", c.lower()).strip("-") for c in plan.focus_locations]
        pages: list[tuple[str, str]] = []
        for cat in focus:  # e.g. AI internships in Hyderabad first
            for city in cities:
                pages += [("internship", f"/internships/{cat}-internship-in-{city}/"),
                          ("job", f"/fresher-jobs/{cat}-jobs-in-{city}/")]
        for cat in focus + rest:
            pages += [("internship", f"/internships/{cat}-internship/"), ("job", f"/fresher-jobs/{cat}-jobs/")]
        for kind, path in pages[:max(1, budget.left // 2)]:  # keep half the budget for job details
            r = _get(client, budget, self.BASE + path)
            if r.status_code == 404:
                continue
            for job in self.parse_cards(r.text, kind):
                jobs.setdefault(job.external_id, job)
        return list(jobs.values())

    @classmethod
    def parse_cards(cls, html: str, kind: str = "internship") -> list[RawJob]:
        out = []
        for m in re.finditer(r'<div[^>]*id="individual_internship_(\d+)"(.*?)(?=<div[^>]*id="individual_internship_\d+"|$)',
                             html, re.S):
            jid, blk = m.group(1), m.group(2)
            href = re.search(r"""data-href=['"]([^'"]+)['"]""", blk) or re.search(r'class="job-title-href"[^>]*href="([^"]+)"', blk)
            title = re.search(r'class="job-title-href"[^>]*>(.*?)</a>', blk, re.S)
            company = re.search(r'class="company-name"[^>]*>(.*?)</p>', blk, re.S)
            loc = re.search(r'class="row-1-item locations"[^>]*>(.*?)</div>', blk, re.S)
            money = re.search(r'ic-16-money.*?<span[^>]*>(.*?)</span>', blk, re.S)
            ppo = re.search(r'Job offer upto\s*(?:<[^>]+>\s*)*([^<]+)', blk)
            is_intern = kind == "internship"
            title_txt = _text(title.group(1)) if title else "?"
            if is_intern and "intern" not in title_txt.lower():
                title_txt = f"{title_txt} Intern"
            comp = _text(money.group(1)) if money else None
            if ppo:
                comp = f"{comp or ''} (job offer up to {_text(ppo.group(1))} after)".strip()
            out.append(RawJob(
                source="internshala", external_id=jid, company=_text(company.group(1)) if company else "?",
                title=title_txt, url=cls.BASE + href.group(1) if href else f"{cls.BASE}/internship/details/{jid}",
                location=_text(loc.group(1)) if loc else "", remote="work from home" in (_text(loc.group(1)) if loc else "").lower(),
                compensation=comp, employment_type="Intern" if is_intern else "Full-time",
            ))
        return out

    def fill_detail(self, job: RawJob, client: httpx.Client, budget: Budget) -> RawJob:
        r = _get(client, budget, job.url)
        m = re.search(r'class="internship_details"[^>]*>(.*?)<div class="(?:activity_section|apply_now_button|button_container)',
                      r.text, re.S)
        job.description = html_to_text(m.group(1)) if m else ""
        return job


# ----------------------------------------------------------------------------- Unstop

class Unstop:
    name = "unstop"
    API = "https://unstop.com/api/public/opportunity/search-result"

    def search(self, plan: SearchPlan, client: httpx.Client, budget: Budget) -> list[RawJob]:
        jobs: dict[str, RawJob] = {}
        for term in plan.terms(per_family=1):
            for opp in ("internships", "jobs"):
                r = _get(client, budget, self.API, params={"opportunity": opp, "page": 1, "per_page": 20,
                                                            "searchTerm": term, "oppstatus": "open"})
                try:
                    items = ((r.json().get("data") or {}).get("data")) or []
                except json.JSONDecodeError:
                    continue
                for it in items:
                    job = self.parse_item(it)
                    if job:
                        jobs.setdefault(job.external_id, job)
        return list(jobs.values())

    @staticmethod
    def parse_item(it: dict) -> RawJob | None:
        if not it.get("id") or not it.get("title"):
            return None
        locs = [loc.get("city") or loc.get("state") or "" for loc in it.get("locations") or [] if isinstance(loc, dict)]
        region = (it.get("region") or "").lower()
        jd = it.get("jobDetail") or {}
        pay = None
        if isinstance(jd, dict) and (jd.get("min_salary") or jd.get("max_salary")):
            unit = "per month" if it.get("subtype") == "internships" else "per annum"
            pay = f"INR {jd.get('min_salary') or ''}–{jd.get('max_salary') or ''} {unit}"
        return RawJob(
            source="unstop", external_id=str(it["id"]), title=it["title"].strip(),
            company=((it.get("organisation") or {}).get("name") or "?").strip(),
            url=it.get("seo_url") or f"https://unstop.com/{it.get('public_url', '')}",
            location=", ".join(x for x in locs if x) or ("Remote" if region == "online" else ""),
            remote=region == "online", compensation=pay,
            employment_type="Intern" if it.get("subtype") == "internships" else "Full-time",
            posted_at=parse_ts(it.get("approved_date") or it.get("updated_at")),
            description=html_to_text(it.get("details") or ""),
        )

    def fill_detail(self, job: RawJob, client: httpx.Client, budget: Budget) -> RawJob:  # noqa: ARG002
        return job  # the search result already carries the description


# ----------------------------------------------------------------------------- Wellfound

class Wellfound:
    name = "wellfound"
    ROLE_PAGE = "https://wellfound.com/role/l/{role}/{where}"

    def search(self, plan: SearchPlan, client: httpx.Client, budget: Budget) -> list[RawJob]:
        jobs: dict[str, RawJob] = {}
        cities = [re.sub(r"[^a-z]+", "-", c.lower()).strip("-") for c in plan.focus_locations]
        pages = [(t, city) for city in cities for t in plan.focus_terms()] + [(t, "india") for t in plan.terms(per_family=1)]
        for term, where in pages:
            role = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")
            r = _get(client, budget, self.ROLE_PAGE.format(role=quote_plus(role), where=where))
            if r.status_code == 404:
                continue
            for job in self.parse_page(r.text):
                jobs.setdefault(job.external_id, job)
        return list(jobs.values())

    @staticmethod
    def parse_page(html: str) -> list[RawJob]:
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return []
        try:
            state = json.loads(m.group(1))["props"]["pageProps"]["apolloState"]["data"]
        except (KeyError, json.JSONDecodeError):
            return []
        owner = {}
        for v in state.values():
            if v.get("__typename") == "StartupResult":
                for ref in v.get("highlightedJobListings") or []:
                    owner[ref.get("__ref")] = v.get("name")
        out = []
        for key, v in state.items():
            if v.get("__typename") != "JobListingSearchResult":
                continue
            exp = v.get("yearsExperienceMin")
            desc = v.get("description") or ""
            if exp is not None:
                desc = f"Experience required: {exp}+ years of experience.\n\n{desc}"
            locs = v.get("locationNames") or []
            out.append(RawJob(
                source="wellfound", external_id=str(v["id"]), title=(v.get("title") or "?").strip(),
                company=owner.get(key, "?"), url=f"https://wellfound.com/jobs/{v['id']}-{v.get('slug', '')}",
                location=", ".join(locs) + (" (Remote)" if v.get("remote") else ""), remote=bool(v.get("remote")),
                compensation=v.get("compensation"), description=desc.strip(),
                employment_type="Intern" if (v.get("jobType") or "") == "internship" else v.get("jobType"),
                posted_at=parse_ts(v.get("liveStartAt")),
            ))
        return out

    def fill_detail(self, job: RawJob, client: httpx.Client, budget: Budget) -> RawJob:  # noqa: ARG002
        return job


BOARDS = {b.name: b for b in (LinkedIn(), Internshala(), Unstop(), Wellfound())}
NEEDS_DETAIL = {"linkedin", "internshala"}  # the others already include the description
