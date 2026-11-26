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
