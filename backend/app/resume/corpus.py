"""Job descriptions the keyword check learns from.

Two sources, merged:
- your tracker (data/tracker.db): every job the finder has matched to a role family;
- data/jd_corpus.json: a sample downloaded by `./resume.sh refresh` from the Greenhouse, Lever and Ashby
  boards in data/companies.yaml. Nothing is stored in the tracker, nothing is applied to.
"""

from __future__ import annotations

import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings

FREE_ATS = ("greenhouse", "lever", "ashby")  # one request per company, descriptions included


@dataclass
class JD:
    family: str
    title: str
    company: str
    text: str
    entry: bool          # intern / new-grad / junior level (or no seniority in the title)
    source: str = "tracker"


def corpus_path(settings: Settings) -> Path:
    return settings.data_dir / "jd_corpus.json"


def from_tracker(settings: Settings) -> list[JD]:
    db = Path(settings.database_url.removeprefix("sqlite:///"))
    if not db.exists():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT role_family, title, company, description FROM jobs "
            "WHERE role_family IS NOT NULL AND description IS NOT NULL AND length(description) > 300"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return [JD(f, t, c, d, entry=True) for f, t, c, d in rows]


def from_file(settings: Settings) -> list[JD]:
    path = corpus_path(settings)
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [JD(**j) for j in data.get("jobs", [])]


def load(settings: Settings) -> list[JD]:
    seen, out = set(), []
    for jd in from_tracker(settings) + from_file(settings):
        key = (jd.company.lower(), jd.title.lower())
        if key not in seen:
            seen.add(key)
            out.append(jd)
    return out


def corpus_age_days(settings: Settings) -> float | None:
    path = corpus_path(settings)
    if not path.exists():
        return None
    try:
        ts = datetime.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["fetched_at"])
    except (KeyError, ValueError, json.JSONDecodeError):
        return None
    return (datetime.now(UTC) - ts).total_seconds() / 86400


# ----------------------------------------------------------------------------- refresh

# Most specific first: the first family whose title pattern matches wins.
TITLE_RULES: list[tuple[str, re.Pattern[str]]] = [(f, re.compile(rx, re.I)) for f, rx in [
    ("graphic_designer", r"graphic|visual designer|brand designer|motion (designer|graphics|design)|illustrat|"
                         r"creative designer|animator|video editor"),
    ("ui_ux_designer", r"\bui\b|\bux\b|product design|interaction design|user experience|ux researcher"),
    ("product_executive", r"product manager|associate product|\bapm\b|product analyst|product owner|"
                          r"product executive|product operations|product ops|technical product"),
    ("full_stack_developer", r"full[- ]?stack|front[- ]?end|web developer|web engineer|product engineer|"
                             r"\breact\b|ui engineer"),
    ("data_scientist", r"data scien|data analy|analytics (engineer|intern|analyst)|business analy|"
                       r"\bbi (analyst|developer)|business intelligence"),
    ("agentic_ai_engineer", r"\bagent(ic|s)?\b|multi[- ]agent"),
    ("ai_engineer", r"\bllms?\b|gen ?ai|generative ai|applied ai|\bai engineer|\bai developer|\brag\b"),
    ("ml_engineer", r"machine learning engineer|\bml engineer|computer vision|ml ?ops|research engineer|"
                    r"ml infrastructure"),
    ("ai_ml_engineer", r"(machine learning|\bml\b|\bai\b|artificial intelligence|deep learning|\bnlp\b|"
                       r"data scien).*(engineer|developer|scientist|intern)|"
                       r"(engineer|developer|scientist|intern).*(machine learning|\bml\b|\bai\b|deep learning|\bnlp\b)"),
    ("software_engineer", r"(software|\bsde\b|\bswe\b|backend|back[- ]end|platform|infrastructure|systems|"
                          r"mobile|android|ios|java|python|golang|distributed).*(engineer|developer)|"
                          r"\bdeveloper\b|software engineer|\bsde\b"),
]]
NOT_ROLES = re.compile(r"\b(sales|account (executive|manager)|recruit|counsel|legal|marketing manager|"
                       r"solutions? (engineer|architect)|support engineer|customer|finance|accountant)\b", re.I)


def classify_title(title: str) -> str | None:
    """Role family from the job title alone (strict patterns, so the keyword statistics stay clean)."""
    if NOT_ROLES.search(title):
        return None
    return next((fam for fam, rx in TITLE_RULES if rx.search(title)), None)


ENTRY = re.compile(r"\b(intern(ship)?|new grad|graduate|entry[- ]level|junior|jr\.?|associate|trainee|fresher|"
                   r"early career|university|campus|apprentice|co-?op)\b", re.I)
SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|head|vp|architect|ii|iii|iv|2|3)\b", re.I)


def refresh(settings: Settings, profile: Any, progress=print) -> dict[str, int]:  # noqa: ANN001
    """Download job descriptions from the free career-site APIs and save them to data/jd_corpus.json."""
    from app import filters
    from app.companies import load_companies
    from app.sources import get_source, make_client

    boards = [b for b in load_companies(settings.companies_path) if b.enabled and b.ats in FREE_ATS]
    progress(f"Downloading job descriptions from {len(boards)} company career sites…")

    def one(board):  # noqa: ANN001, ANN202
        with make_client() as client:
            return board, get_source(board.ats).list_jobs(board, client)

    jobs: list[JD] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(one, b) for b in boards]
        for fut in as_completed(futures):
            try:
                board, raws = fut.result()
            except Exception as exc:  # noqa: BLE001
                progress(f"  skipped a board ({exc.__class__.__name__}: {exc})")
                continue
            kept = 0
            for r in raws:
                fam = classify_title(r.title)
                if not fam or not r.description or len(r.description) < 300:
                    continue
                skip = filters.check_title(r.title, profile)
                if skip and not skip.startswith("Senior"):
                    continue  # unrelated role types; senior ones are kept but marked
                entry = bool(ENTRY.search(r.title)) or not SENIOR.search(r.title)
                jobs.append(JD(fam, r.title, r.company, r.description[:20000], entry=entry, source=board.ats))
                kept += 1
            progress(f"  {board.name}: {kept} relevant of {len(raws)}")

    path = corpus_path(settings)
    path.write_text(json.dumps({"fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                                "jobs": [asdict(j) for j in jobs]}, ensure_ascii=False), encoding="utf-8")
    counts: dict[str, int] = {}
    for j in jobs:
        counts[j.family] = counts.get(j.family, 0) + 1
    return counts
