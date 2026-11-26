"""ATS check: reads each resume PDF back the way an applicant tracking system does, then scores it.

Two scores, kept separate because they mean different things:
- Parsing (0-100): can a machine read every line, in order, under standard headings? Formatting alone
  decides this, so every resume should score 100.
- Keywords (0-100): how many of the skills that jobs in this role family keep asking for appear on the
  resume, weighted by how often they're asked for. Learned from real job descriptions (your tracker plus
  `./resume.sh refresh`), or from a built-in list until there are enough of those.

The "ATS estimate" combines them (35% parsing + 65% keywords), roughly how resume scanners such as
Jobscan weigh it. Real ATSs (Workday, Greenhouse, Lever) don't show a score at all: they parse your
resume into fields, and recruiters search and filter those fields by keyword. That's what both checks
measure.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pypdf import PdfReader

from app.resume import vocab
from app.resume.build import compose
from app.resume.corpus import JD

PARSE_WEIGHT, KEYWORD_WEIGHT = 0.35, 0.65
MIN_JDS = 5          # job descriptions needed before a family's keywords are learned from real jobs
MAX_KEYWORDS = 30    # keywords scored per family
MIN_SHARE = 0.12     # a keyword must appear in at least this share of the family's jobs


@dataclass
class Check:
    name: str
    score: float      # 0..1
    weight: int
    detail: str = ""


@dataclass
class KeywordResult:
    score: float                                  # 0..100
    basis: str                                    # where the keywords came from
    jobs: int
    top: list[tuple[str, float, bool]] = field(default_factory=list)   # (term, share of jobs, on resume)
    missing_in_profile: list[str] = field(default_factory=list)       # you have it; it's just not on this resume
    missing_elsewhere: list[str] = field(default_factory=list)        # not in profile.yaml at all


@dataclass
class Report:
    family: str
    label: str
    file: Path
    parse: float
    checks: list[Check]
    keywords: KeywordResult | None

    @property
    def overall(self) -> float:
        if self.keywords is None:
            return self.parse
        return PARSE_WEIGHT * self.parse + KEYWORD_WEIGHT * self.keywords.score


# ----------------------------------------------------------------------------- text extraction

def extract_pypdf(pdf: Path) -> str:
    return "\n".join((p.extract_text() or "") for p in PdfReader(pdf).pages)


def extract_pdftotext(pdf: Path) -> str | None:
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    out = subprocess.run([exe, "-enc", "UTF-8", str(pdf), "-"], capture_output=True, check=False)
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


DASHES = str.maketrans({"–": "-", "—": "-", "‐": "-", "‑": "-", "’": "'", "‘": "'", "“": '"', "”": '"',
                        "•": " ", " ": " "})


def norm(text: str) -> str:
    t = text.translate(DASHES).lower()
    t = re.sub(r"\s+", " ", t)
    return re.sub(r"\s+([,.;:)%])", r"\1", t).strip()


BAD_CHARS = re.compile(r"[ﬀ-ﭏ-�]|\(cid:\d+\)")


# ----------------------------------------------------------------------------- parsing checks

def parse_checks(pdf: Path, raw: dict[str, Any], family: str) -> list[Check]:
    _, built = compose(raw, family)
    ident = raw["identity"]
    max_pages = int((raw.get("resume") or {}).get("pages", 1))
    texts = {"pypdf": extract_pypdf(pdf)}
    if (pt := extract_pdftotext(pdf)) is not None:
        texts["pdftotext"] = pt
    normed = {k: norm(v) for k, v in texts.items()}
    checks: list[Check] = []

    chars = min(len(v) for v in texts.values())
    expected = sum(len(x) for x in built.lines)
    checks.append(Check("Text can be extracted (not an image)", 1.0 if chars >= max(200, expected) else 0.0, 20,
                        f"{chars} characters read"))

    want = {"name": ident["full_name"], "email": ident.get("email", ""), "phone": ident.get("phone", "")}
    missing = []
    for label, value in want.items():
        if not value:
            continue
        if label == "phone":
            digits = re.sub(r"\D", "", value)[-10:]
            ok = all(digits in re.sub(r"\D", "", t) for t in texts.values())
        else:
            ok = all(norm(value) in t for t in normed.values())
        if not ok:
            missing.append(label)
    checks.append(Check("Name, email and phone readable", 1 - len(missing) / 3, 10,
                        "all found" if not missing else f"not found: {', '.join(missing)}"))

    order_ok, lost = True, []
    for name, t in normed.items():
        pos = -1
        for h in built.headings:
            i = t.find(norm(h), pos + 1)
            if i < 0:
                lost.append(f"{h} ({name})")
            elif i < pos:
                order_ok = False
            else:
                pos = i
    score = 0.0 if lost else (1.0 if order_ok else 0.5)
    checks.append(Check("Standard section headings, in order", score, 15,
                        ", ".join(built.headings) if score == 1 else f"problems: {', '.join(lost) or 'order'}"))

    total, found, first_bad = 0, 0, None
    for line in built.lines:
        n = norm(line)
        for t in normed.values():
            total += 1
            if n in t:
                found += 1
            elif first_bad is None:
                first_bad = line
    share = found / total if total else 1.0
    checks.append(Check("Every line reads back whole and in order", share, 25,
                        f"{share:.0%} of lines intact" + (f"; first broken: “{first_bad[:70]}…”" if first_bad else "")))

    bad = sorted({m.group(0) for t in texts.values() for m in BAD_CHARS.finditer(t)})
    checks.append(Check("No broken characters (ligatures, symbols, icons)", 0.0 if bad else 1.0, 10,
                        "none" if not bad else f"found: {' '.join(repr(b) for b in bad[:6])}"))

    reader = PdfReader(pdf)
    pages = len(reader.pages)
    checks.append(Check(f"Fits in {max_pages} page{'s' if max_pages > 1 else ''}", 1.0 if pages <= max_pages else 0.0,
                        10, f"{pages} page{'s' if pages > 1 else ''}"))

    images, unembedded = 0, set()
    for page in reader.pages:
        res = page.get("/Resources") or {}
        xobj = res.get("/XObject") or {}
        images += sum(1 for o in xobj.values() if o.get_object().get("/Subtype") == "/Image")
        for f in (res.get("/Font") or {}).values():
            f = f.get_object()
            desc = f.get("/FontDescriptor")
            if f.get("/Subtype") == "/Type0":
                desc = f["/DescendantFonts"][0].get_object().get("/FontDescriptor")
            desc = desc.get_object() if desc else {}
            if not any(k in desc for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                unembedded.add(str(f.get("/BaseFont")))
    checks.append(Check("No images, icons or graphics", 1.0 if images == 0 else 0.0, 5,
                        "none" if images == 0 else f"{images} image(s)"))
    checks.append(Check("Fonts embedded", 1.0 if not unembedded else 0.0, 5,
                        "all embedded" if not unembedded else ", ".join(sorted(unembedded))))
    return checks


def parse_score(checks: list[Check]) -> float:
    return 100 * sum(c.score * c.weight for c in checks) / sum(c.weight for c in checks)


# ----------------------------------------------------------------------------- keywords

def profile_text(raw: dict[str, Any]) -> str:
    keep = {k: raw.get(k) for k in ("experience", "projects", "achievements", "education", "resume")}
    keep["skills"] = {k: v for k, v in (raw.get("skills") or {}).items() if k != "never_claim"}
    return yaml.safe_dump(keep, allow_unicode=True)


def _weight(term: str) -> float:
    return 0.5 if term in vocab.SOFT else 1.0


def keyword_score(resume_text: str, raw: dict[str, Any], family: str, corpus: list[JD]) -> KeywordResult:
    terms = vocab.vocabulary(raw)
    have = vocab.terms_in(resume_text, terms)
    in_profile = vocab.terms_in(profile_text(raw), terms)

    jds = [j for j in corpus if j.family == family]
    entry = [j for j in jds if j.entry]
    if len(entry) >= MIN_JDS * 2:
        jds, level = entry, "entry-level "
    else:
        level = ""
    if len(jds) >= MIN_JDS:
        counts: dict[str, int] = {}
        for j in jds:
            company = re.sub(r"[^a-z0-9]", "", j.company.lower())
            for t in vocab.terms_in(f"{j.title}\n{j.text}", terms):
                name = re.sub(r"[^a-z0-9]", "", t.lower())
                if name and (name in company or company in name):
                    continue  # a company naming itself ("OpenAI" in OpenAI's own postings) isn't a skill ask
                counts[t] = counts.get(t, 0) + 1
        ranked = sorted(((t, c / len(jds)) for t, c in counts.items()), key=lambda x: -x[1])
        top = [(t, s) for t, s in ranked if s >= MIN_SHARE][:MAX_KEYWORDS] or ranked[:10]
        basis = f"{len(jds)} {level}job descriptions"
        n_jobs = len(jds)
    else:
        top = [(t, 1.0) for t in vocab.FAMILY_CORE.get(family, [])]
        basis = f"built-in keyword list (only {len(jds)} saved job descriptions; run `./resume.sh refresh`)"
        n_jobs = len(jds)

    total = sum(s * _weight(t) for t, s in top) or 1.0
    got = sum(s * _weight(t) for t, s in top if t in have)
    missing = [t for t, _ in top if t not in have]
    return KeywordResult(
        score=100 * got / total, basis=basis, jobs=n_jobs,
        top=[(t, s, t in have) for t, s in top],
        missing_in_profile=[t for t in missing if t in in_profile],
        missing_elsewhere=[t for t in missing if t not in in_profile],
    )


def jd_score(resume_text: str, raw: dict[str, Any], jd_text: str) -> KeywordResult:
    """Keyword match against one specific job description."""
    terms = vocab.vocabulary(raw)
    wanted = vocab.terms_in(jd_text, terms)
    have = vocab.terms_in(resume_text, terms)
    in_profile = vocab.terms_in(profile_text(raw), terms)
    low = jd_text.lower()
    mentions = {t: max(1, sum(1 for _ in re.finditer(re.escape(t.lower()), low))) for t in wanted}
    top = sorted(((t, float(min(mentions[t], 3))) for t in wanted), key=lambda x: -x[1])
    total = sum(s * _weight(t) for t, s in top) or 1.0
    got = sum(s * _weight(t) for t, s in top if t in have)
    missing = [t for t, _ in top if t not in have]
    return KeywordResult(100 * got / total, "this job description", 1, [(t, s, t in have) for t, s in top],
                         [t for t in missing if t in in_profile], [t for t in missing if t not in in_profile])


# ----------------------------------------------------------------------------- running

def check_file(pdf: Path, raw: dict[str, Any], family: str, corpus: list[JD] | None,
               jd_text: str | None = None) -> Report:
    label = next((f["label"] for f in raw["targeting"]["role_families"] if f["key"] == family), family)
    checks = parse_checks(pdf, raw, family)
    text = extract_pypdf(pdf)
    if jd_text:
        kw = jd_score(text, raw, jd_text)
    elif corpus is not None:
        kw = keyword_score(text, raw, family, corpus)
    else:
        kw = None
    return Report(family, label, pdf, parse_score(checks), checks, kw)


def bar(score: float, width: int = 20) -> str:
    filled = round(score / 100 * width)
    return "█" * filled + "░" * (width - filled)


def summary_table(reports: list[Report]) -> str:
    lines = [f"{'Resume':<24} {'Parsing':>8} {'Keywords':>9} {'ATS estimate':>13}"]
    for r in reports:
        kw = f"{r.keywords.score:>8.0f}" if r.keywords else "       –"
        lines.append(f"{r.label:<24} {r.parse:>8.0f} {kw} {r.overall:>8.0f}  {bar(r.overall, 12)}")
    return "\n".join(lines)


def details(r: Report, *, verbose: bool = True) -> str:
    out = [f"## {r.label}  ({r.file.name})", "",
           f"**ATS estimate {r.overall:.0f}** · parsing {r.parse:.0f} · "
           + (f"keywords {r.keywords.score:.0f}" if r.keywords else "keywords not checked"), ""]
    failing = [c for c in r.checks if c.score < 1]
    if verbose or failing:
        out.append("Parsing checks:")
        for c in r.checks if verbose else failing:
            mark = "✓" if c.score >= 1 else ("~" if c.score > 0 else "✗")
            out.append(f"- {mark} {c.name}: {c.detail}")
        out.append("")
    k = r.keywords
    if k:
        out.append(f"Keywords (from {k.basis}):")
        shown = [f"{'✓' if ok else '✗'} {t}" + (f" {s:.0%}" if k.jobs >= MIN_JDS and "built-in" not in k.basis
                                                    and k.basis != "this job description" else "")
                 for t, s, ok in k.top]
        out.append("  " + " · ".join(shown))
        if k.missing_in_profile:
            out.append(f"- **Add these, you already have them** (they're in profile.yaml, just not on this resume): "
                       f"{', '.join(k.missing_in_profile)}")
        if k.missing_elsewhere:
            out.append(f"- Jobs ask for these and your profile doesn't mention them (only add one once it's true): "
                       f"{', '.join(k.missing_elsewhere)}")
        out.append("")
    return "\n".join(out)
