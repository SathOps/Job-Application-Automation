"""Loads the knowledge base (data/profile.yaml), validates it, and produces the AI-safe view.

The AI-safe view is the only version of the profile that may ever be sent to Gemini: every dotted
path listed under `private:` in the YAML is removed from it.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


class _Loose(BaseModel):
    model_config = ConfigDict(extra="allow")


class Links(_Loose):
    linkedin: str | None = None
    github: str | None = None
    portfolio: str | None = None
    leetcode: str | None = None
    gitlab: str | None = None


class Identity(_Loose):
    full_name: str
    first_name: str
    last_name: str
    preferred_name: str | None = None
    middle_name: str | None = None       # filled only when a form has a Middle name field
    first_name_alone: str | None = None  # first name to use when a form also asks for the middle name
    email: str
    phone: str
    city: str
    state: str | None = None
    country: str
    address: str | None = None
    postal_code: str | None = None
    date_of_birth: str | None = None
    gender: str | None = None
    pronouns: str | None = None
    links: Links = Field(default_factory=Links)


class RoleFamily(BaseModel):
    key: str
    label: str
    resume: str


class Targeting(_Loose):
    role_families: list[RoleFamily]
    job_types: list[str] = Field(default_factory=lambda: ["internship", "full_time"])
    avoid_roles: list[str] = Field(default_factory=list)  # kinds of work ("Marketing", "Operations")
    avoid_tech: list[str] = Field(default_factory=list)   # titles built on something you can't do ("DevOps", ".NET")
    locations: list[str] = Field(default_factory=list)
    avoid_locations: list[str] = Field(default_factory=list)  # cities you never want (unless the post also lists one you do)
    remote_ok: bool = True
    min_stipend_inr_per_month: int | None = None
    min_ctc_lpa: float | None = None
    dream_companies: list[str] = Field(default_factory=list)
    blacklist: list[str] = Field(default_factory=list)
    max_applications_per_day: int | None = None
    # What to push hardest: these role families and cities jump ahead in the queue and get more searches.
    focus_families: list[str] = Field(default_factory=list)
    focus_locations: list[str] = Field(default_factory=list)
    other_roles_share: float = 1.0  # most of each search's queue that may go to roles outside focus_families
    source_boost: dict[str, float] = Field(default_factory=dict)  # queue boost per site (company sites first)


class AppSettings(_Loose):
    platforms: list[str] = Field(default_factory=list)
    focus: str | None = None
    submitting: str = "never"  # the app only fills forms; you always press Submit
    pause_on_new_questions: bool = True
    gmail_status_tracking: bool = False
    notifications: list[str] = Field(default_factory=list)
    ai_provider: str = "gemini"
    ai_tier: str = "free"
    discovery_interval_hours: float = 6
    auto_queue_per_run: int = 25
    auto_apply_per_run: int = 40      # the same, for sites the app applies to by itself (Greenhouse)
    apply_as_found: bool = False      # apply as soon as a search queues something, at any time of day
    quick_search_minutes: float = 60  # with apply_as_found: check the sites the app applies to this often
    min_match_score: float = 0.55
    min_match_score_by_family: dict[str, float] = Field(default_factory=dict)  # a higher bar for some role families
    min_match_score_unnamed: float = 0  # higher bar when the title isn't one of your roles (0 = the same bar)


class Profile(_Loose):
    identity: Identity
    targeting: Targeting
    settings: AppSettings = Field(default_factory=AppSettings)
    private: list[str] = Field(default_factory=list)

    def family(self, key: str) -> RoleFamily | None:
        return next((f for f in self.targeting.role_families if f.key == key), None)

    def is_dream_company(self, company: str) -> bool:
        return _company_in(company, self.targeting.dream_companies)

    def is_blacklisted(self, company: str) -> bool:
        return _company_in(company, self.targeting.blacklist)


def _norm_company(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _company_in(company: str, names: list[str]) -> bool:
    target = _norm_company(company)
    return any(_norm_company(n) and _norm_company(n) in target for n in names)


_cache: dict[Path, tuple[float, Profile, dict[str, Any]]] = {}


def load_raw(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return data


def load_profile(path: Path) -> Profile:
    """Load and validate the profile, re-reading only when the file changes."""
    return load_profile_with_raw(path)[0]


def load_profile_with_raw(path: Path) -> tuple[Profile, dict[str, Any]]:
    mtime = path.stat().st_mtime
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1], cached[2]
    raw = load_raw(path)
    profile = Profile.model_validate(raw)
    _cache[path] = (mtime, profile, raw)
    return profile, raw


def _drop_path(node: Any, parts: list[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _drop_path(item, parts)
        return
    if not isinstance(node, dict) or not parts:
        return
    head, rest = parts[0], parts[1:]
    if head not in node:
        return
    if rest:
        _drop_path(node[head], rest)
    else:
        del node[head]


def ai_safe_view(raw: dict[str, Any]) -> dict[str, Any]:
    """Copy of the profile with every `private:` path removed. Lists are walked item by item."""
    safe = copy.deepcopy(raw)
    for dotted in raw.get("private", []):
        _drop_path(safe, dotted.split("."))
    safe.pop("private", None)
    return safe


def resume_coverage(profile: Profile, resumes_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for rank, fam in enumerate(profile.targeting.role_families, start=1):
        path = resumes_dir / fam.resume
        rows.append(
            {
                "rank": rank,
                "key": fam.key,
                "label": fam.label,
                "resume": fam.resume,
                "present": path.is_file(),
            }
        )
    return rows


def readiness(profile: Profile, raw: dict[str, Any], resumes_dir: Path) -> list[dict[str, str]]:
    """Things still missing before automated applying should start."""
    issues: list[dict[str, str]] = []
    missing = [r for r in resume_coverage(profile, resumes_dir) if not r["present"]]
    if missing:
        issues.append(
            {
                "level": "blocker",
                "title": f"{len(missing)} of {len(profile.targeting.role_families)} resumes missing",
                "detail": "Add them to resumes/: " + ", ".join(r["resume"] for r in missing),
            }
        )
    certs = (raw.get("achievements") or {}).get("certifications") or []
    undated = [c.get("name", "?") for c in certs if isinstance(c, dict) and not c.get("year")]
    if undated:
        issues.append(
            {
                "level": "info",
                "title": f"{len(undated)} certificates have no year",
                "detail": "Add the files to certificates/ so the years can be filled in: " + ", ".join(undated),
            }
        )
    return issues
