"""Resume builder and ATS checker."""

from __future__ import annotations

import pytest

from app.resume import vocab
from app.resume.build import ResumeConfigError, compose, fmt_month, pick
from app.resume.check import JD, keyword_score, norm
from app.resume.corpus import classify_title

RAW = {
    "identity": {"full_name": "Test Person", "email": "t@example.com", "phone": "+91 9000000000",
                 "city": "Hyderabad", "country": "India", "links": {"github": "https://github.com/test"}},
    "education": [{"degree": "B.Tech CSE", "institution": "Some University (Long Name)", "start": "2023-08",
                   "end": "2027-05", "cgpa": 8.1, "cgpa_scale": 10}],
    "experience": [{"title": "Intern", "organization": "Acme", "location": "Remote", "start": "2026-05",
                    "end": "2026-07", "bullets": ["Built A.", "Built B.", "Built C."], "stack": ["Python"]}],
    "projects": [{"name": "Proj", "summary": "Does things.", "stack": ["Python", "FastAPI", "Docker"],
                  "highlights": ["H0", "H1"], "links": {"github": "https://github.com/test/proj"}, "dates": "2026"}],
    "skills": {"languages": {"strong": ["Python"]}, "tools": ["Docker"]},
    "targeting": {"role_families": [{"key": "software_engineer", "label": "Software Engineer",
                                     "resume": "se.pdf"}]},
    "resume": {
        "leadership": ["Led a club."],
        "achievements": ["Won a thing."],
        "families": {"software_engineer": {
            "headline": "Software Engineer",
            "summary": "Student   who builds\n software.",
            "skills": {"Languages": ["Python"], "Tools": ["Docker", "Git"]},
            "experience": [{"org": "Acme", "bullets": [2, 0, "A new line."]}],
            "projects": [{"name": "Proj", "bullets": [1]}],
            "leadership": [0],
        }},
    },
}


def test_compose_picks_lines_in_order():
    doc, built = compose(RAW, "software_engineer")
    assert built.headings == ["Summary", "Skills", "Experience", "Projects", "Education", "Leadership"]
    assert "Student who builds software." in built.lines           # whitespace normalised
    exp = built.lines.index("Built C.")
    assert built.lines[exp:exp + 3] == ["Built C.", "Built A.", "A new line."]
    assert "Does things." in built.lines and "H1" in built.lines and "H0" not in built.lines
    assert "Some University | CGPA: 8.1/10" in doc
    assert "Won a thing." not in doc                                 # achievements not selected
    assert "font-variant-ligatures: none" in doc


def test_per_resume_overrides():
    """Company line + links, inline roles, custom dates, own tool lists and per-resume coursework."""
    raw = {**RAW,
           "education": [{**RAW["education"][0], "coursework": ["Global Course"]}],
           "experience": [{**RAW["experience"][0], "links": {"gitlab": "https://git.example.org/me"}}]}
    raw["resume"] = {**RAW["resume"], "families": {"software_engineer": {
        "experience": [
            {"org": "Acme", "sub": "Acme Labs | Remote (Hybrid)", "links": True, "when": "Summer 2026", "bullets": [0]},
            {"entry": {"title": "Club Lead", "bullets": ["Ran the club."]}, "sub": "Campus Club", "when": "2026 – Present"},
        ],
        "projects": [{"name": "Proj", "title": "Proj Renamed", "when": "2025", "summary": False,
                      "stack": ["Rust", "Go"], "note": "Team of 4", "bullets": ["Did X."]}],
        "coursework": ["Course A", "Course B"],
        "sections": ["experience", "projects", "education"],
    }}}
    doc, built = compose(raw, "software_engineer")
    assert 'Acme Labs | Remote (Hybrid) | <a href="https://git.example.org/me">git.example.org/me</a>' in doc
    assert "Summer 2026" in doc and "Club Lead" in doc and "Campus Club" in doc and "2026 – Present" in doc
    assert "Ran the club." in built.lines and "Built A." in built.lines and "Built B." not in built.lines
    assert "Proj Renamed" in doc and "Rust, Go | Team of 4" in doc and "Does things." not in built.lines
    assert "Relevant coursework: Course A, Course B" in built.lines and "Global Course" not in doc
    assert built.headings == ["Experience", "Projects", "Education"]


def test_bad_references_are_explained():
    bad = {**RAW, "resume": {**RAW["resume"], "families": {"software_engineer": {
        "experience": [{"org": "Nowhere"}]}}}}
    with pytest.raises(ResumeConfigError, match="no entry named 'Nowhere'"):
        compose(bad, "software_engineer")
    with pytest.raises(ResumeConfigError, match="line 5 doesn't exist"):
        pick(["a", "b"], [5], "x")


def test_dates():
    assert fmt_month("2026-05") == "May 2026"
    assert fmt_month(None) == "Present"
    assert fmt_month("2099-05", future_is_expected=True) == "May 2099 (Expected)"


@pytest.mark.parametrize("text, present, absent", [
    ("Deep\nLearning and Hugging Face", {"Deep Learning", "Hugging Face"}, set()),
    ("We react quickly to the rest of the market", set(), {"React", "REST APIs"}),
    ("React.js, RESTful APIs and C++", {"React", "REST APIs", "C++"}, {"C"}),
    ("Experience with Go, Rust and Java", {"Go", "Rust", "Java"}, {"JavaScript"}),
    ("Let's go beyond. Go-to-market teams.", {"Go-to-Market"}, {"Go"}),
    ("Summer internship, Spring 2027", set(), {"Spring Boot"}),
    ("I am a UI/UX designer", {"UX Design", "UI Design"}, set()),
])
def test_vocabulary_matching(text, present, absent):
    found = vocab.terms_in(text, vocab.vocabulary(None))
    assert present <= found
    assert not (absent & found)


def test_keyword_score_uses_job_descriptions_and_ignores_self_mentions():
    corpus = [JD("software_engineer", "Software Engineer", "Docker Inc", "Python and Docker and Kubernetes", True)
              for _ in range(6)]
    res = keyword_score("Python Docker", RAW, "software_engineer", corpus)
    names = [t for t, _, _ in res.top]
    assert "Docker" not in names            # Docker Inc naming itself isn't a skill requirement
    assert "Kubernetes" in res.missing_elsewhere
    assert res.score == pytest.approx(50.0)  # Python yes, Kubernetes no, equal share


def test_keyword_score_falls_back_to_builtin_list():
    res = keyword_score("Python Java", RAW, "software_engineer", [])
    assert "built-in" in res.basis and 0 < res.score < 100


def test_classify_title():
    assert classify_title("Software Engineer Intern") == "software_engineer"
    assert classify_title("Product Design Intern") == "ui_ux_designer"
    assert classify_title("Brand Designer") == "graphic_designer"
    assert classify_title("Applied AI Engineer") == "ai_engineer"
    assert classify_title("GenAI Engineer Intern") == "ai_engineer"
    assert classify_title("AI Agent Developer") == "agentic_ai_engineer"
    assert classify_title("Full-Stack Engineer") == "full_stack_developer"
    assert classify_title("Data Analyst Intern") == "data_scientist"
    assert classify_title("Data Scientist") == "data_scientist"
    assert classify_title("Account Executive") is None


def test_norm():
    assert norm("A – B\n  •  c ,") == "a - b c,"


def test_built_pdf_parses_cleanly(tmp_path):
    """End to end: render with headless Chrome, read it back, every parsing check passes."""
    from app.resume.build import build_all
    from app.resume.check import check_file

    try:
        built = build_all(RAW, tmp_path)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no headless browser available: {exc}")
    assert built[0].fits and built[0].path.exists()
    report = check_file(built[0].path, RAW, "software_engineer", corpus=[])
    assert report.parse == pytest.approx(100), [(c.name, c.detail) for c in report.checks if c.score < 1]
