"""Builds the role-family resumes (one PDF each) from data/profile.yaml.

Everything comes from the knowledge base: the `resume:` section says which lines go on which resume;
the facts themselves (jobs, projects, skills, education) are written once, above it. The PDFs are
rendered by headless Chrome from one plain, single-column HTML template, then shrunk step by step
until they fit the page limit.
"""

from __future__ import annotations

import html
import io
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter

TEMPLATE = Path(__file__).with_name("template.html")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
SECTION_TITLES = {
    "summary": "Summary",
    "skills": "Skills",
    "experience": "Experience",
    "projects": "Projects",
    "education": "Education",
    "leadership": "Leadership",
    "achievements": "Achievements & Certifications",
}


class ResumeConfigError(ValueError):
    """Something in the `resume:` section of profile.yaml doesn't point at a real entry."""


@dataclass
class Built:
    family: str
    label: str
    path: Path
    pages: int
    size_pt: float
    gap: float
    fits: bool
    lines: list[str] = field(default_factory=list)       # every sentence printed (for the parse check)
    headings: list[str] = field(default_factory=list)    # section headings, in order
    skills: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers

def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def prose(text: Any) -> str:
    """Escaped sentence text where hyphenated words ("open-ended", "role-based") never break across lines:
    a line ending in "open-" reads back as two words in some ATS parsers."""
    return re.sub(r"(\S+-\S+)", r'<span class="nw">\1</span>', esc(text))


def fmt_month(value: Any, *, future_is_expected: bool = False) -> str:
    """'2026-05' -> 'May 2026'; None -> 'Present'."""
    if value in (None, "", "present", "Present"):
        return "Present"
    if isinstance(value, date):
        y, m = value.year, value.month
    else:
        m_ = re.match(r"(\d{4})(?:-(\d{1,2}))?", str(value))
        if not m_:
            return str(value)
        y, m = int(m_.group(1)), int(m_.group(2) or 0)
    text = f"{MONTHS[m - 1]} {y}" if m else str(y)
    if future_is_expected and (y, m or 12) > (date.today().year, date.today().month):
        text += " (Expected)"
    return text


def span(start: Any, end: Any, *, expected: bool = False) -> str:
    return f"{fmt_month(start)} – {fmt_month(end, future_is_expected=expected)}"


def short_url(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url).rstrip("/")


def pick(items: list[str], spec: Any, where: str) -> list[str]:
    """Choose lines: None = all; a number N = the first N; a list = line numbers (0-based) and/or new lines."""
    if spec is None:
        return list(items)
    if isinstance(spec, int):
        return list(items[:spec])
    out = []
    for s in spec:
        if isinstance(s, int):
            if not 0 <= s < len(items):
                raise ResumeConfigError(f"{where}: line {s} doesn't exist (there are {len(items)}, numbered 0–{len(items) - 1})")
            out.append(items[s])
        else:
            out.append(str(s))
    return out


def find_by(entries: list[dict], key: str, value: str, where: str) -> dict:
    norm = value.strip().lower()
    for e in entries:
        if str(e.get(key, "")).strip().lower() == norm:
            return e
    names = ", ".join(str(e.get(key)) for e in entries)
    raise ResumeConfigError(f"{where}: no entry named '{value}'. Known: {names}")


# ----------------------------------------------------------------------------- composing one resume

def compose(raw: dict[str, Any], family: str) -> tuple[str, Built]:
    """Return (html, Built-without-pdf-info) for one role family."""
    rcfg = raw.get("resume") or {}
    fams = rcfg.get("families") or {}
    if family not in fams:
        raise ResumeConfigError(f"resume.families has no entry for '{family}'")
    fc = fams[family] or {}
    ident = raw["identity"]
    links = ident.get("links") or {}
    label = next((f["label"] for f in raw["targeting"]["role_families"] if f["key"] == family), family)
    where = f"resume.families.{family}"

    lines: list[str] = []
    headings: list[str] = []
    parts: list[str] = []

    # --- header
    contact_bits = []
    for c in rcfg.get("contact") or ["phone", "email", "city", "linkedin", "github", "portfolio"]:
        if c == "phone" and ident.get("phone"):
            contact_bits.append(f'<span>{esc(ident["phone"])}</span>')
        elif c == "email" and ident.get("email"):
            contact_bits.append(f'<span><a href="mailto:{esc(ident["email"])}">{esc(ident["email"])}</a></span>')
        elif c == "city":
            contact_bits.append(f'<span>{esc(ident.get("city", ""))}, {esc(ident.get("country", ""))}</span>')
        elif links.get(c):
            contact_bits.append(f'<span><a href="{esc(links[c])}">{esc(short_url(links[c]))}</a></span>')
    headline = fc.get("headline") or label
    parts.append(
        "<header>"
        f"<h1>{esc(ident['full_name'])}</h1>"
        f'<div class="headline">{esc(headline)}</div>'
        f'<div class="contact">{" | ".join(contact_bits)}</div>'
        "</header>"
    )

    titles = {**SECTION_TITLES, **(fc.get("section_titles") or {})}
    sections = fc.get("sections") or rcfg.get("sections") or list(SECTION_TITLES)
    skills_flat: list[str] = []

    for sec in sections:
        body = ""
        if sec == "summary" and fc.get("summary"):
            text = " ".join(str(fc["summary"]).split())
            lines.append(text)
            body = f"<p>{prose(text)}</p>"

        elif sec == "skills" and fc.get("skills"):
            rows = []
            for cat, items in fc["skills"].items():
                items = [str(i) for i in items]
                skills_flat += items
                rows.append(f"<p><b>{esc(cat)}:</b> {esc(', '.join(items))}</p>")
            body = f'<div class="skills">{"".join(rows)}</div>'

        elif sec == "experience" and fc.get("experience"):
            blocks = []
            for spec in fc["experience"]:
                spec = {"org": spec} if isinstance(spec, str) else spec
                if "entry" in spec:
                    # a role written only for this resume (e.g. a campus leadership role shown as experience);
                    # it isn't added to `experience:`, so forms never treat it as a job
                    job = dict(spec["entry"])
                    label_e = job.get("title", "entry")
                else:
                    job = find_by(raw.get("experience") or [], "organization", spec["org"], f"{where}.experience")
                    label_e = spec["org"]
                bullets = pick(job.get("bullets") or [], spec.get("bullets"), f"{where}.experience '{label_e}'")
                title = spec.get("title") or job["title"]
                org = job.get("organization", "")
                loc = spec.get("location") or job.get("location") or ""
                sub_html = esc(spec["sub"]) if spec.get("sub") else esc(org) + (" | " + esc(loc) if loc else "")
                if spec.get("links"):  # show the job's links (e.g. a GitLab profile) as readable URLs
                    for u in (job.get("links") or {}).values():
                        if u:
                            sub_html += f' | <a href="{esc(u)}">{esc(short_url(u))}</a>'
                when = spec.get("when") or job.get("when") or span(job.get("start"), job.get("end"))
                lines += bullets
                blocks.append(
                    '<div class="item">'
                    f'<div class="row"><span class="title">{esc(title)}</span>'
                    f'<span class="when">{esc(when)}</span></div>'
                    f'<div class="sub">{sub_html}</div>'
                    + (f"<ul>{''.join(f'<li>{prose(b)}</li>' for b in bullets)}</ul>" if bullets else "")
                    + "</div>"
                )
            body = "".join(blocks)

        elif sec == "projects" and fc.get("projects"):
            blocks = []
            for spec in fc["projects"]:
                spec = {"name": spec} if isinstance(spec, str) else spec
                proj = find_by(raw.get("projects") or [], "name", spec["name"], f"{where}.projects")
                bullets = pick(proj.get("highlights") or [], spec.get("bullets"), f"{where}.projects '{spec['name']}'")
                if spec.get("summary", True) and proj.get("summary"):
                    bullets = [proj["summary"], *bullets]
                plinks = proj.get("links") or {}
                link_html = " | ".join(
                    f'<a href="{esc(u)}">{esc({"github": "GitHub", "live": "Live Demo", "colab": "Colab"}.get(k, k.title()))}</a>'
                    for k, u in plinks.items() if u
                )
                stack = [str(s) for s in (spec.get("stack") or proj.get("stack") or [])]  # a resume can list its own tools
                limit = spec.get("stack_limit", rcfg.get("stack_limit"))
                if limit and not spec.get("stack"):
                    stack = stack[: int(limit)]
                note = f" | {esc(spec['note'])}" if spec.get("note") else ""   # e.g. "Final-year research, team of 4"
                lines += bullets
                blocks.append(
                    '<div class="item">'
                    f'<div class="row"><span><span class="title">{esc(spec.get("title") or proj["name"])}</span>'
                    f'{" | " + link_html if link_html else ""}</span>'
                    f'<span class="when">{esc(spec.get("when") or proj.get("dates", ""))}</span></div>'
                    + (f'<div class="tech"><b>Tech:</b> {esc(", ".join(stack))}{note}</div>' if stack else "")
                    + (f"<ul>{''.join(f'<li>{prose(b)}</li>' for b in bullets)}</ul>" if bullets else "")
                    + "</div>"
                )
            body = "".join(blocks)

        elif sec == "education" and raw.get("education"):
            blocks = []
            for ed in raw["education"]:
                inst = str(ed.get("institution", "")).split(" (")[0]
                degree = ed.get("resume_degree") or ed.get("degree", "")
                sub = inst + (f" | CGPA: {ed['cgpa']}/{ed.get('cgpa_scale', 10)}" if ed.get("cgpa") else "")
                facts = []
                cw_spec = fc.get("coursework", False)   # true = the list under education, or a list for this resume
                cw = cw_spec if isinstance(cw_spec, list) else (ed.get("coursework") or [])
                if cw and cw_spec:
                    facts.append("Relevant coursework: " + ", ".join(str(c) for c in cw))
                lines += facts
                blocks.append(
                    '<div class="item">'
                    f'<div class="row"><span class="title">{esc(degree)}</span>'
                    f'<span class="when">{esc(span(ed.get("start"), ed.get("end"), expected=True))}</span></div>'
                    f'<div class="sub">{esc(sub)}</div>'
                    + "".join(f"<div>{esc(f)}</div>" for f in facts)
                    + "</div>"
                )
            body = "".join(blocks)

        elif sec in ("leadership", "achievements") and fc.get(sec):
            items = pick([str(x) for x in rcfg.get(sec) or []], fc[sec], f"{where}.{sec}")
            lines += items
            body = f"<ul>{''.join(f'<li>{prose(i)}</li>' for i in items)}</ul>" if items else ""

        if body:
            headings.append(titles.get(sec, sec.title()))
            parts.append(f"<section><h2>{esc(titles.get(sec, sec.title()))}</h2>{body}</section>")

    doc = (
        TEMPLATE.read_text(encoding="utf-8")
        .replace("{{TITLE}}", esc(f"{ident['full_name']} – {label} Resume"))
        .replace("{{PAPER}}", esc(rcfg.get("paper", "A4")))
        .replace("{{FONT}}", esc(rcfg.get("font", "Arial")))
        .replace("{{SIZE}}", str(float(rcfg.get("size_pt", 10.5))))
        .replace("{{BODY}}", "\n".join(parts))
    )
    built = Built(family=family, label=label, path=Path(), pages=0, size_pt=0, gap=0, fits=False,
                  lines=lines, headings=headings, skills=skills_flat)
    return doc, built


# ----------------------------------------------------------------------------- rendering

class Renderer:
    """Keeps one headless Chrome open so rebuilding all resumes takes seconds."""

    def __init__(self) -> None:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(channel="chrome", headless=True)
        except Exception:  # noqa: BLE001  (no Google Chrome: fall back to Playwright's own Chromium)
            self._browser = self._pw.chromium.launch(headless=True)
        self._page = self._browser.new_page()

    def close(self) -> None:
        self._browser.close()
        self._pw.stop()

    def __enter__(self) -> Renderer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def pdf(self, doc: str, size_pt: float, gap: float) -> bytes:
        self._page.set_content(doc, wait_until="load")
        self._page.evaluate(
            "([fs, gap]) => { const r = document.documentElement.style;"
            " r.setProperty('--fs', fs + 'pt'); r.setProperty('--gap', gap); }",
            [size_pt, gap],
        )
        return self._page.pdf(prefer_css_page_size=True, print_background=True)


def fit_attempts(size_pt: float, min_size_pt: float) -> list[tuple[float, float]]:
    """Font size first (down to the minimum), then tighter spacing."""
    out, s = [], size_pt
    while s >= min_size_pt - 1e-6:
        out.append((round(s, 2), 1.0))
        s -= 0.25
    for gap in (0.8, 0.6):
        out.append((round(min_size_pt, 2), gap))
    return out


def page_count(pdf: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf)).pages)


def with_metadata(pdf: bytes, title: str, author: str, subject: str, keywords: list[str]) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf)))
    writer.add_metadata({
        "/Title": title,
        "/Author": author,
        "/Subject": subject,
        "/Keywords": ", ".join(dict.fromkeys(keywords)),
        "/Creator": "Job Application Automation resume builder",
    })
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def build_family(raw: dict[str, Any], family: str, out_dir: Path, renderer: Renderer) -> Built:
    doc, built = compose(raw, family)
    rcfg = raw.get("resume") or {}
    max_pages = int(rcfg.get("pages", 1))
    fam_entry = next((f for f in raw["targeting"]["role_families"] if f["key"] == family), None)
    if not fam_entry:
        raise ResumeConfigError(f"'{family}' isn't in targeting.role_families, so it has no file name")

    pdf, used = b"", (0.0, 0.0)
    for size_pt, gap in fit_attempts(float(rcfg.get("size_pt", 10.5)), float(rcfg.get("min_size_pt", 9.5))):
        pdf, used = renderer.pdf(doc, size_pt, gap), (size_pt, gap)
        if page_count(pdf) <= max_pages:
            break
    ident = raw["identity"]
    pdf = with_metadata(pdf, f"{ident['full_name']} – {built.label} Resume", ident["full_name"],
                        f"Resume for {built.label} roles", built.skills)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / fam_entry["resume"]
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(pdf)
    tmp.replace(path)  # atomic: the form filler never sees a half-written file
    built.path, built.size_pt, built.gap = path, used[0], used[1]
    built.pages = page_count(pdf)
    built.fits = built.pages <= max_pages
    return built


def families_in_order(raw: dict[str, Any]) -> list[str]:
    configured = (raw.get("resume") or {}).get("families") or {}
    return [f["key"] for f in raw["targeting"]["role_families"] if f["key"] in configured]


def build_all(raw: dict[str, Any], out_dir: Path, only: list[str] | None = None,
              renderer: Renderer | None = None) -> list[Built]:
    fams = families_in_order(raw)
    if only:
        unknown = [f for f in only if f not in fams]
        if unknown:
            raise ResumeConfigError(f"Unknown role family: {', '.join(unknown)}. Known: {', '.join(fams)}")
        fams = [f for f in fams if f in only]
    own = renderer is None
    renderer = renderer or Renderer()
    try:
        return [build_family(raw, f, out_dir, renderer) for f in fams]
    finally:
        if own:
            renderer.close()


def write_html(raw: dict[str, Any], family: str, path: Path) -> Path:
    """Write the HTML version (handy for previewing layout changes in a browser)."""
    doc, _ = compose(raw, family)
    path.write_text(doc, encoding="utf-8")
    return path
