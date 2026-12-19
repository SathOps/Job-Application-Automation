"""End-to-end applier tests in a real (headless) Chrome against a local test form."""

from __future__ import annotations

from pathlib import Path


import app.apply.runner as runner_mod
from app.apply import platforms
from app.apply.formscan import scan

FORM = Path(__file__).parent / "fixtures" / "form.html"


def test_scan_reads_labels_types_and_requirements(browser):
    page = browser.new_page()
    page.goto(FORM.as_uri())
    fields = {f.clean_label: f for f in scan(page)}
    page.close()
    assert fields["Are you legally authorized to work in India?"].kind == "radio"   # Lever-style question text
    assert fields["Are you legally authorized to work in India?"].options == ["Yes", "No"]
    assert fields["Will you now or in the future require visa sponsorship?"].required
    assert fields["How did you hear about us?"].options == ["LinkedIn", "Company Website", "Other"]
    assert fields["I agree to the privacy policy"].kind == "checkbox"
    assert fields["Resume/CV"].kind == "file"
    assert not fields["Phone"].required and fields["Codeforces Rating"].required
    assert sum(1 for f in fields.values() if f.label.startswith("First Name")) == 1  # hidden twin input skipped


def test_the_filler_has_no_way_to_submit():
    import inspect

    assert "submit" not in platforms.Platform.__dataclass_fields__
    from app.apply import fill

    src = inspect.getsource(runner_mod)
    assert ".click(" not in src  # the runner never clicks anything on the pages it opens
    fill_src = inspect.getsource(fill)
    assert "Enter" not in fill_src and "submit" not in fill_src.lower()  # Enter can submit a form: never pressed


def test_the_resume_goes_only_where_a_resume_is_asked(browser, session, profile):
    """Greenhouse labels every upload button "Attach" (2026-12-19: the resume also went in as the cover letter)."""
    from app.apply.answers import AnswerEngine, JobContext
    from app.apply.formscan import scan

    page = browser.new_page()
    box = lambda i, name: (f'<div role="group" aria-labelledby="l-{i}"><div id="l-{i}">{name}</div><label for="{i}">Attach</label>'  # noqa: E731
                           f'<input id="{i}" type="file"></div>')
    page.set_content("<form>" + box("resume", "Resume/CV *") + box("cover_letter", "Cover Letter")
                     + box("question_1", "Please provide a recent transcript of your undergraduate studies *")
                     + '<label for="cv2">Attach</label><input id="cv2" type="file"></form>')
    fields = scan(page)
    assert [f.label for f in fields][:3] == ["Resume/CV *", "Cover Letter", "Please provide a recent transcript of your undergraduate studies *"]
    engine = AnswerEngine(profile, {}, session, JobContext("Acme", "ML Intern", "Pune, India", "", "internship", True), None)
    got = [engine.answer(f) for f in fields]
    assert [bool(a) for a in got] == [True, False, False, True]
    page.close()
