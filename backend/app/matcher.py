"""Decides which role family a job belongs to and how well you match it.

Two implementations:
- GeminiMatcher: uses the Gemini API (free tier), several jobs per request to save quota.
- KeywordMatcher: offline fallback when there's no API key or the daily quota is used up.

Only the AI-safe part of the profile (no contact details, marks or diversity answers) is sent.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.models import AiUsage
from app.profile import Profile, ai_safe_view

# No answer in time, or the connection dropped. Newer versions of Google's library use httpx2, older ones httpx.
NO_ANSWER: tuple[type[Exception], ...] = (httpx.TransportError,)
try:
    import httpx2

    NO_ANSWER += (httpx2.TransportError,)
except ImportError:
    pass

log = logging.getLogger(__name__)
PACIFIC = ZoneInfo("America/Los_Angeles")  # Gemini free-tier daily quotas reset at midnight Pacific


@dataclass
class MatchInput:
    ref: int                 # caller's id for the job
    title: str
    company: str
    location: str
    job_type: str
    description: str


@dataclass
class MatchResult:
    ref: int
    role_family: str | None  # None = not a fit for any family
    score: float             # 0..1
    reason: str
    sponsorship: str = "unknown"  # yes | no | unknown | not_needed
    entry_level: bool | None = None


class Matcher(Protocol):
    name: str

    def match(self, jobs: list[MatchInput]) -> list[MatchResult]: ...


# ----------------------------------------------------------------------------- keyword fallback

FAMILY_KEYWORDS: dict[str, dict[str, list[str]]] = {
    "agentic_ai_engineer": {
        "title": ["agent", "agentic", "multi-agent", "autonomous"],
        "body": ["agent", "agentic", "langchain", "langgraph", "llamaindex", "tool calling", "function calling",
                 "multi-agent", "autonomous", "mcp", "orchestrat", "llm"],
    },
    "ai_engineer": {  # LLM application engineering: "AI Engineer", "Applied AI", "GenAI/LLM Engineer"
        "title": ["ai engineer", "applied ai", "genai", "gen ai", "generative ai", "llm", "rag", "ai developer",
                  "ai application"],
        "body": ["llm", "rag", "retrieval", "prompt", "openai", "gemini", "anthropic", "embedding", "vector",
                 "fastapi", "evaluation", "fine-tun", "hugging face", "api"],
    },
    "ai_ml_engineer": {
        "title": ["ai", "artificial intelligence", "machine learning", "ml", "deep learning", "nlp", "data scien"],
        "body": ["machine learning", "deep learning", "pytorch", "tensorflow", "transformer", "nlp", "neural",
                 "model training", "llm", "python", "scikit", "hugging face"],
    },
    "software_engineer": {
        "title": ["software", "sde", "swe", "backend", "back end", "developer", "programmer", "engineer"],
        "body": ["java", "python", "data structures", "algorithms", "api", "microservices", "sql", "backend",
                 "object-oriented", "distributed systems", "git"],
    },
    "ml_engineer": {
        "title": ["machine learning", "ml engineer", "computer vision", "data scien", "mlops", "research engineer"],
        "body": ["computer vision", "opencv", "cnn", "model deployment", "mlops", "feature engineering",
                 "recommendation", "classification", "pytorch", "tensorflow", "pipelines"],
    },
    "data_scientist": {
        "title": ["data scien", "data analy", "analytics", "business analy", "bi analyst", "business intelligence"],
        "body": ["sql", "python", "pandas", "statistics", "data analysis", "data visualization", "power bi",
                 "tableau", "excel", "dashboards", "exploratory", "machine learning", "a/b test"],
    },
    "full_stack_developer": {
        "title": ["full stack", "full-stack", "fullstack", "frontend", "front end", "front-end", "web developer",
                  "react", "product engineer"],
        "body": ["react", "next.js", "typescript", "javascript", "node", "fastapi", "tailwind", "rest api",
                 "postgresql", "mongodb", "frontend", "full stack"],
    },
    "graphic_designer": {
        "title": ["graphic", "visual designer", "brand designer", "motion", "illustrat", "creative"],
        "body": ["photoshop", "illustrator", "after effects", "branding", "posters", "social media creatives",
                 "motion graphics", "typography", "canva"],
    },
    "ui_ux_designer": {
        "title": ["ui", "ux", "product designer", "interaction designer", "user experience", "design intern"],
        "body": ["figma", "wireframe", "prototype", "user research", "usability", "design system", "interaction",
                 "accessibility", "ux"],
    },
    "product_executive": {
        "title": ["product", "apm", "associate product", "product analyst", "product executive", "product ops"],
        "body": ["product roadmap", "requirements", "prd", "user stories", "stakeholders", "metrics",
                 "product management", "a/b test", "analytics"],
    },
}


def _count(words: list[str], text: str) -> int:
    return sum(1 for w in words if re.search(rf"(?<![a-z]){re.escape(w)}", text))


class KeywordMatcher:
    name = "keywords"

    def __init__(self, profile: Profile):
        self.order = [f.key for f in profile.targeting.role_families]

    def match(self, jobs: list[MatchInput]) -> list[MatchResult]:
        out = []
        for j in jobs:
            title, body = j.title.lower(), j.description.lower()
            scores = {}
            for fam in self.order:
                kw = FAMILY_KEYWORDS.get(fam, {"title": [], "body": []})
                t, b = _count(kw["title"], title), _count(kw["body"], body)
                scores[fam] = (3 * min(t, 2) + min(b, 6)) / 12  # title hits weigh most; capped at 1.0
            best = max(scores, key=lambda k: (scores[k], -self.order.index(k))) if scores else None
            s = round(min(1.0, scores.get(best, 0)), 2) if best else 0.0
            if not best or s < 0.25:
                out.append(MatchResult(j.ref, None, s, "No clear match to your role families (keyword check)"))
            else:
                out.append(MatchResult(j.ref, best, s, "Keyword match (AI matching is off)"))
        return out


# ----------------------------------------------------------------------------- Gemini

class _JobVerdict(BaseModel):
    ref: int
    role_family: str = Field(description="One of the candidate's role family keys, or 'none'")
    score: float = Field(description="0 to 1: how strong a fit the candidate is, given their level and skills")
    entry_level: bool = Field(description="True if this role is realistic for an intern / fresh graduate")
    sponsorship: Literal["yes", "no", "unknown", "not_needed"]
    reason: str = Field(description="One short sentence, max 25 words, written to the candidate")


class QuotaExhausted(Exception):
    pass


def pick_model(client) -> str:  # noqa: ANN001
    """Prefer the newest 'flash-lite' model (highest free-tier quota), then 'flash'."""
    names = []
    for m in client.models.list():
        actions = m.supported_actions or []
        name = (m.name or "").removeprefix("models/")
        if "generateContent" in actions and "gemini" in name and not re.search(r"preview|exp|tts|image|live|audio",
                                                                                name):
            names.append(name)

    def rank(n: str) -> tuple:
        ver = [float(x) for x in re.findall(r"gemini-(\d+(?:\.\d+)?)", n)] or [0.0]
        tier = 2 if "flash-lite" in n else 1 if "flash" in n else 0
        return (tier > 0, tier, ver[0], "latest" not in n)

    names.sort(key=rank, reverse=True)
    if not names:
        raise RuntimeError("No usable Gemini model found for this API key")
    return names[0]


def usage_today(session: Session) -> AiUsage:
    day = pacific_day()
    row = session.get(AiUsage, day)
    if row is None:
        row = AiUsage(day=day, requests=0, exhausted=False)
        session.add(row)
        session.flush()
    return row


def pacific_day() -> str:
    return datetime.now(PACIFIC).date().isoformat()


def candidate_brief(raw_profile: dict[str, Any]) -> dict[str, Any]:
    """Compact, AI-safe summary of the candidate for matching (built from the AI-safe view only)."""
    safe = ai_safe_view(raw_profile)
    edu = (safe.get("education") or [{}])[0]
    skills = safe.get("skills") or {}
    return {
        "education": {"degree": edu.get("short") or edu.get("degree"), "graduating": edu.get("end")},
        "level": "Final-year student; open to internships and fresher (0-1 years) full-time roles",
        "experience": [f"{e.get('title')} at {e.get('organization')}" for e in safe.get("experience") or []],
        "projects": [{"name": p.get("name"), "stack": (p.get("stack") or [])[:10]} for p in safe.get("projects") or []],
        "skills": {k: v for k, v in skills.items() if k != "never_claim" and v},
        "role_families": [{"key": f["key"], "label": f["label"]}
                          for f in (safe.get("targeting") or {}).get("role_families", [])],
        "never_apply_to": (safe.get("targeting") or {}).get("avoid_roles", []),
        "work_authorization": "Indian citizen; needs a visa outside India",
    }


SYSTEM = """You screen job postings for one candidate (profile below). For EACH job, decide:
- role_family: the single best-fitting key from the candidate's role_families, or "none" if the job is not one of them
  or is in never_apply_to. Decide by what the job IS (its title and main duties), never by the candidate's ranking:
  agentic_ai_engineer only for roles building AI agents; a general AI/ML, research or "AI intern" role is
  ai_ml_engineer; software / backend / security internships are software_engineer.
- score: 0-1 fit. Weigh level first (the candidate is a final-year student: internships and 0-1 year roles only; a
  role needing 2+ years is at most 0.2), then skills overlap with their projects and skills. 0.8+ = strong fit.
- entry_level: true only if an intern / fresh graduate could realistically get it.
- sponsorship: for jobs outside India, "yes"/"no"/"unknown" from the text; "not_needed" for jobs in India.
- reason: one short sentence to the candidate explaining the score.
Judge only from the posting text. Return one entry per job, using the job's ref.

CANDIDATE:
{brief}"""


class GeminiMatcher:
    def __init__(self, profile: Profile, raw_profile: dict[str, Any], session: Session, *, api_key: str,
                 model: str | None = None, daily_limit: int = 200, rpm: int = 10, batch_size: int = 8):
        self.client = gemini_client(api_key)
        self.session = session
        self.daily_limit = daily_limit
        self.min_interval = 60.0 / max(1, rpm)
        self.batch_size = batch_size
        self.families = {f.key for f in profile.targeting.role_families}
        self.system = SYSTEM.format(brief=json.dumps(candidate_brief(raw_profile), ensure_ascii=False))
        self.model = model or self._pick_model()
        self.name = self.model
        self.requests_made = 0
        self._last = 0.0

    def _pick_model(self) -> str:
        return pick_model(self.client)

    def _usage(self) -> AiUsage:
        day = pacific_day()
        row = self.session.get(AiUsage, day)
        if row is None:
            row = AiUsage(day=day, requests=0, exhausted=False)
            self.session.add(row)
            self.session.flush()
        return row

    def remaining_today(self) -> int:
        u = self._usage()
        return 0 if u.exhausted else max(0, self.daily_limit - u.requests)

    def _call(self, batch: list[MatchInput]) -> list[_JobVerdict]:
        from google.genai import errors, types

        usage = self._usage()
        if usage.exhausted or usage.requests >= self.daily_limit:
            raise QuotaExhausted("Daily Gemini budget used up")
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        payload = [{"ref": j.ref, "title": j.title, "company": j.company, "location": j.location,
                    "type": j.job_type, "description": j.description[:2500]} for j in batch]
        config = types.GenerateContentConfig(
            system_instruction=self.system,
            response_mime_type="application/json",
            response_schema=list[_JobVerdict],
            temperature=0,
        )
        for attempt in range(3):
            self._last = time.monotonic()
            try:
                resp = self.client.models.generate_content(
                    model=self.model, contents=json.dumps(payload, ensure_ascii=False), config=config)
                usage.requests += 1
                self.requests_made += 1
                self.session.flush()
                parsed = resp.parsed
                if parsed is None:
                    parsed = [_JobVerdict.model_validate(x) for x in json.loads(resp.text or "[]")]
                return list(parsed)
            except errors.ClientError as exc:
                usage.requests += 1
                self.requests_made += 1
                if exc.code == 429:
                    if "per day" in str(exc).lower() or "PerDay" in str(exc) or attempt == 2:
                        usage.exhausted = True
                        self.session.flush()
                        raise QuotaExhausted(str(exc)[:200]) from exc
                    time.sleep(20 * (attempt + 1))  # per-minute limit: wait and retry
                    continue
                raise
            except (errors.ServerError, *NO_ANSWER):  # their side, or no answer in time
                time.sleep(5 * (attempt + 1))
        return []

    def match(self, jobs: list[MatchInput]) -> list[MatchResult]:
        out: list[MatchResult] = []
        for i in range(0, len(jobs), self.batch_size):
            batch = jobs[i:i + self.batch_size]
            verdicts = {v.ref: v for v in self._call(batch)}
            for j in batch:
                v = verdicts.get(j.ref)
                if v is None:
                    continue  # model skipped it: stays unscored, retried next run
                fam = v.role_family if v.role_family in self.families else None
                score = max(0.0, min(1.0, float(v.score)))
                if not v.entry_level:
                    score = min(score, 0.3)
                out.append(MatchResult(j.ref, fam, round(score, 2), v.reason.strip()[:300],
                                       sponsorship=v.sponsorship, entry_level=v.entry_level))
        return out


def gemini_client(api_key: str):  # noqa: ANN201
    """With a time limit: a request cut off by the Mac going to sleep would otherwise be waited on for ever."""
    from google import genai
    from google.genai import types

    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=90_000))


def gemini_settings() -> dict[str, Any]:
    return {
        "api_key": os.environ.get("GEMINI_API_KEY", "").strip(),
        "model": os.environ.get("GEMINI_MODEL", "").strip() or None,
        "daily_limit": int(os.environ.get("GEMINI_DAILY_REQUEST_LIMIT", "200")),
        "rpm": int(os.environ.get("GEMINI_REQUESTS_PER_MINUTE", "10")),
    }
