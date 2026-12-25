"""Workday's "My Experience" and "Application Questions" steps, on a local page that behaves like Workday:
Add buttons that create numbered blocks, dropdowns that are buttons, Month/Year boxes, and a skills search that
only searches on Enter. Runs the extension's page script in headless Chrome against the real answer API."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import FIXTURE_PROFILE

EXT = Path(__file__).resolve().parents[2] / "extension"
PAGE = Path(__file__).parent / "fixtures" / "workday.html"
URL = "https://acme.wd5.myworkdayjobs.com/en-US/careers/job/Hyderabad/ML-Intern_R123/apply"


@pytest.fixture
def wd_client(settings, tmp_path):
    raw = yaml.safe_load(FIXTURE_PROFILE.read_text())
    raw["experience"] = [
        {"title": "AI Intern (promoted to Senior Intern)", "organization": "Example Labs", "location": "Hyderabad",
         "start": "2026-05", "end": "2026-06", "bullets": ["Built A.", "Shipped B."]},
        {"title": "Freelance Designer", "organization": "Self-employed", "location": "Hyderabad", "start": "2023-01",
         "end": None, "bullets": ["Designed C."]},
    ]
    raw["education"][0].update({"start": "2023-08", "end": "2027-05", "cgpa": 8.25, "cgpa_scale": 10})
    raw["spoken_languages"] = [{"language": "English", "level": "Fluent", "proficiency": "max"},
                               {"language": "Telugu", "level": "Native", "proficiency": "Advanced"}]
    raw["identity"].setdefault("links", {})["portfolio"] = "https://example.com/me"
    raw.setdefault("skills", {})["languages"] = {"strong": ["Python", "Java", "SQL"]}
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True))
    app = create_app(replace(settings, profile_path=path))
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def _open(browser):
    page = browser.new_page()
    page.route(URL, lambda route: route.fulfill(status=200, content_type="text/html", body=PAGE.read_text()))
    page.goto(URL)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    return page


def _fill(page, client, fields):
    payload = [{k: f.get(k) for k in ("key", "label", "kind", "required", "id", "name", "maxlength", "section", "current")}
               | {"options": f.get("options") or []} for f in fields]
    res = client.post("/api/assist/answers", json={"url": URL, "page_title": "ML Intern - Acme", "fields": payload,
                                                   "page_text": "Hyderabad, India"}).json()
    return page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": res["answers"], "unresolved": res["unresolved"],
                                                                "fields": fields, "resume": None})


def test_workday_skills_search(wd_client, browser):  # on its own: each search waits for Workday's answer
    page = _open(browser)
    fields = [f for f in page.evaluate("window.__jobAppFill.scan()") if f["id"] == "skills"]
    assert _fill(page, wd_client, fields)["failed"] == 0
    assert {"Python", "Java", "SQL"} <= set(page.locator(".chip").all_inner_texts())
    page.close()


def test_workday_text_is_saved_and_voluntary_questions(wd_client, browser):
    page = _open(browser)
    fields = [f for f in page.evaluate("window.__jobAppFill.scan()") if f["id"] in ("ctc", "race", "cit")]
    _fill(page, wd_client, fields)
    assert page.get_attribute("#ctc", "data-saved") == "0"   # Workday took it, not just shows it
    assert page.inner_text("#race") == "Indian (India)"      # never "American Indian"
    assert page.get_attribute("#cit", "data-chosen") == "Citizen (India)"
    # shown but flagged as empty (filled before this fix): pressing Fill again makes Workday take it
    page.evaluate("ctc.dataset.saved = ''; ctc.dataset.in = ''; ctc.setAttribute('aria-invalid', 'true')")
    again = [f for f in page.evaluate("window.__jobAppFill.scan()") if f["id"] == "ctc"]
    _fill(page, wd_client, again)
    assert page.get_attribute("#ctc", "data-saved") == "0"
    page.close()


def test_workday_experience_and_questions_are_filled(wd_client, browser):
    page = browser.new_page()
    page.route(URL, lambda route: route.fulfill(status=200, content_type="text/html", body=PAGE.read_text()))
    page.goto(URL)
    page.add_script_tag(content=(EXT / "page.js").read_text())

    blocks = wd_client.get("/api/assist/ping").json()["blocks"]
    assert blocks == {"work experience": 2, "education": 1, "language": 2, "website": 1}
    assert page.evaluate("(c) => window.__jobAppFill.addBlocks(c)", blocks) == 6
    assert page.evaluate("(c) => window.__jobAppFill.addBlocks(c)", blocks) == 0  # never more than you have
    assert page.locator("h4").all_inner_texts() == ["Work Experience 1", "Work Experience 2", "Education 1",
                                                     "Language 1", "Language 2", "Websites 1"]

    fields = page.evaluate("window.__jobAppFill.scan()")
    by = {(f["section"], f["label"].rstrip("*✱ ").strip()): f for f in fields}
    assert ("Work Experience 1", "From Month") in by and ("Education 1", "To (Actual or Expected) Year") in by
    assert by[("", "Are you at least 18 years old?")]["kind"] == "combobox"
    assert by[("Education 1", "Degree")]["kind"] == "combobox"
    fields = [f for f in fields if f["id"] != "skills"]  # test_workday_skills_search
    out = _fill(page, wd_client, fields)
    assert out["failed"] == 0, (out, [f["label"] for f in fields if f["key"] in out["failedKeys"]])

    v = page.input_value
    assert v("#jt-1") == "AI Intern" and v("#co-1") == "Example Labs" and v("#loc-1") == "Hyderabad, India"
    assert v("#from-w1-Month") == "05" and v("#from-w1-Year") == "2026" and v("#to-w1-Year") == "2026"
    # Workday took them (its own value), not just shows them, and no "required" error is left
    now = lambda sel: page.get_attribute(sel, "aria-valuenow")
    assert now("#from-w1-Month") == "5" and now("#from-w1-Year") == "2026" and now("#to-w1-Month") == "6"
    assert now("#from-e1-Year") == "2023" and now("#to-e1-Year") == "2027"
    flagged = page.eval_on_selector_all("[role=spinbutton][aria-invalid=true]", "els => els.map(e => e.id)")
    assert flagged in ([], ["to-w2-Month", "to-w2-Year"]), flagged  # only the job you still do has no end date
    assert v("#rd-1") == "- Built A.\n- Shipped B." and not page.is_checked("#cur-1")
    assert v("#jt-2") == "Freelance Designer" and page.is_checked("#cur-2") and v("#to-w2-Year") in ("", "YYYY")  # still there
    assert v("#sc-1") == "Example University" and v("#gpa-1") == "8.25"
    assert v("#from-e1-Year") == "2023" and v("#to-e1-Year") == "2027"
    text = page.inner_text
    assert text("#deg-1") == "Bachelor of Technology"
    assert text("#ln-1") == "English" and text("#ln-2") == "Telugu" and page.is_checked("#fl-1")
    assert text("#rd-l1") == "5 - Native" and text("#rd-l2") == "3 - Advanced"  # English: the top level; Telugu Advanced
    assert v("#url-1") == "https://example.com/me"
    assert text("#q18") == "Yes" and text("#qexp") == "No" and text("#qboard") == "No"
    # questions written as rich text above a button that only says "Select One Required" (Micron)
    labels = {f["id"]: f["label"] for f in fields if f["id"]}
    assert labels["r-before"] == "Have you applied on any previous occasions for employment in any capacity with Acme?"
    assert labels["r-plans"].startswith("Do you have any plans to join the board") and "Select One" not in labels.values()
    assert text("#r-offer") == "Immediately after offer acceptance"
    assert text("#r-before") == "No"  # nothing in the tracker was sent to Acme
    assert text("#r-fired") == "No" and text("#r-plans") == "No" and text("#r-gov") == "No"
    assert text("#state") == "Telangana"  # far down a list that only draws the rows in view
    assert page.locator("[role=listbox]").count() == 0           # no list left open
    assert page.evaluate("window.nextClicked") is False           # never presses Save and Continue

    # what you change before submitting is read back from the button dropdowns too
    got = page.evaluate("(k) => window.__jobAppFill.readValues(k)", [{"key": by[("", "Are you at least 18 years old?")]["key"],
                                                                      "label": "Are you at least 18 years old?"}])
    assert got[0]["value"] == "Yes"
    page.close()


def test_add_buttons_are_left_alone_off_workday(browser):
    page = browser.new_page()
    page.goto(PAGE.as_uri())
    page.add_script_tag(content=(EXT / "page.js").read_text())
    assert page.evaluate("window.__jobAppFill.addBlocks({'work experience': 2})") == 0
    assert page.locator("h4").count() == 0
    page.close()


SCHOOLS = """<div data-automation-id="applyFlowPage"><div data-automation-id="formField-school">
<label for="s">School or University<abbr>*</abbr></label><input id="s" placeholder="Search" data-automation-id="searchBox">
<ul role="listbox" id="l" style="max-height:90px;overflow-y:auto"></ul></div></div><script>
s.onkeydown = (e) => { if (e.key !== "Enter") return; const q = s.value.toLowerCase(); l.innerHTML = ""; setTimeout(() => {
  l.innerHTML = LIST.filter((x) => x.toLowerCase().includes(q)).map((x) => `<li role="option" style="height:30px">${x}</li>`).join("");
  l.querySelectorAll("li").forEach((o) => o.onclick = () => { s.dataset.chosen = o.textContent; l.innerHTML = ""; }); }, 300); };
</script>"""


@pytest.mark.parametrize(("listed", "chosen"), [
    (["ACME University, Nagpur", "Academy of Computing & Engineering", "Academy of Computing and Management"],
     "Academy of Computing and Management"),   # your short name only finds another campus: the full name is searched too
    (["Academy of Computing & Engineering", "Other"], "Other"),
    (["Academy of Computing & Engineering"], None),
])
def test_college_is_searched_by_both_names(browser, listed, chosen):
    import json

    page = browser.new_page()
    html = SCHOOLS.replace("LIST.", json.dumps(listed) + ".")
    page.route(URL, lambda route: route.fulfill(status=200, content_type="text/html", body=html))
    page.goto(URL)
    page.evaluate((EXT / "page.js").read_text())
    f = page.evaluate("window.__jobAppFill.scan()")[0]
    college = {"names": ["ACME University", "ACME"], "long": "Academy of Computing and Management", "home": "Pune",
               "others": ["Nagpur"], "search": ["ACME", "Academy of Computing"]}
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)", {"fields": [f], "unresolved": [], "resume": None, "answers": [
        {"key": f["key"], "kind": "combobox", "source": "profile", "value": {"type": "ACME", "want": ["ACME"], "college": college}}]})
    assert page.get_attribute("#s", "data-chosen") == chosen and out["failed"] == (0 if chosen else 1)
    page.close()
