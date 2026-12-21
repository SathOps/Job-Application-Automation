"""The Chrome extension's API, plus the extension's page script run in a real (headless) Chrome."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import tracker
from app.assist import page_ids
from app.models import AppStatus, Application, JobStatus, Question, QuestionStatus
from app.profile import load_profile
from tests.conftest import FIXTURE_PROFILE

EXT = Path(__file__).resolve().parents[2] / "extension"
FORM = Path(__file__).parent / "fixtures" / "form.html"


@pytest.mark.parametrize(("url", "ids"), [
    ("https://in.linkedin.com/jobs/view/ml-intern-at-acme-4011223344?position=1", {"linkedin": "4011223344"}),
    ("https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4011223344", {"linkedin": "4011223344"}),
    ("https://internshala.com/internship/detail/ml-internship-at-emoolar1794204145", {"internshala_tail": "1794204145"}),
    ("https://wellfound.com/jobs/3650842-machine-learning-engineer", {"wellfound": "3650842"}),
    ("https://unstop.com/internships/machine-learning-engineer-vortizo-ai-1791403", {"unstop": "1791403"}),
    ("https://job-boards.greenhouse.io/embed/job_app?for=stripe&token=8031833", {"greenhouse": "stripe:8031833"}),
    ("https://jobs.lever.co/zeta/d7608271-a46f-4783-b5a9-05737398d320/apply",
     {"lever": "zeta:d7608271-a46f-4783-b5a9-05737398d320"}),
    ("https://jobs.smartrecruiters.com/BoschGroup/744000163675569-generative-ai-agent-systems-engineer",
     {"smartrecruiters": "BoschGroup:744000163675569"}),
    ("https://agilonhealth.wd1.myworkdayjobs.com/External/job/India_Bangalore/Associate-Software-Engineer_R003701-1/apply?source=LinkedIn",
     {"workday": "agilonhealth:R003701-1"}),
    ("https://statestreet.wd1.myworkdayjobs.com/en-US/Global/job/Bangalore-India/Technology-Early-Career-Entry-Program_R-800791",
     {"workday": "statestreet:R-800791"}),
    ("https://example.com/careers/123", {}),
])
def test_page_ids(url, ids):
    assert page_ids(url) == ids


def _seed(client, source="linkedin", ext_id="4011223344", url="https://in.linkedin.com/jobs/view/ml-intern-4011223344",
          company="Acme"):
    profile = load_profile(FIXTURE_PROFILE)
    s = client.app_state.session_factory()
    job, _ = tracker.upsert_job(s, source=source, external_id=ext_id, url=url, company=company, title="ML Intern",
                                location="Hyderabad, India", role_family="ai_ml_engineer", status=JobStatus.MATCHED,
                                priority=0.9)
    app = tracker.create_application(s, job, profile)
    s.commit()
    ids = (job.id, app.id)
    s.close()
    return ids


FIELDS = [
    {"key": "0|a", "label": "First Name*", "kind": "text", "required": True},
    {"key": "0|b", "label": "Email", "kind": "email", "required": True},
    {"key": "0|c", "label": "Are you legally authorized to work in India?", "kind": "radio", "required": True,
     "options": ["Yes", "No"]},
    {"key": "0|d", "label": "Resume", "kind": "file", "required": True},
    {"key": "0|e", "label": "Codeforces rating", "kind": "text", "required": True},
    {"key": "0|f", "label": "How did you hear about us?", "kind": "select", "required": False,
     "options": ["LinkedIn", "Company Website", "Other"]},
]


def test_answers_for_a_known_job(client):
    job_id, app_id = _seed(client)
    r = client.post("/api/assist/answers", json={"url": "https://www.linkedin.com/jobs/view/4011223344/",
                                                 "page_title": "ML Intern | Acme | LinkedIn", "fields": FIELDS}).json()
    assert r["application_id"] == app_id and r["job"]["company"] == "Acme"
    got = {a["key"]: a for a in r["answers"]}
    assert got["0|a"]["value"] == "Test" and got["0|b"]["value"] == "test@example.com"
    assert got["0|c"]["value"] == "Yes" and got["0|f"]["value"] == "Other"
    assert got["0|d"] == {"key": "0|d", "kind": "file", "resume": "ai-ml-engineer.pdf", "source": "resume"}
    assert [u["label"] for u in r["unresolved"]] == ["Codeforces rating"]
    with client.app_state.session_factory() as s:  # recorded so you can answer it once on the Questions page
        q = s.query(Question).filter_by(text="Codeforces rating").one()
        assert [a.id for a in q.applications] == [app_id]
        assert s.get(Application, app_id).status == AppStatus.QUEUED  # you're on the page: nothing is paused


def test_answers_on_an_unknown_page_still_work(client):
    r = client.post("/api/assist/answers", json={"url": "https://careers.example.com/apply/1",
                                                 "page_title": "Data Analyst Intern - Example", "fields": FIELDS[:2]}).json()
    assert r["application_id"] is None and len(r["answers"]) == 2


def test_resume_download_only_serves_your_resumes(client):
    assert client.get("/api/assist/resume/ai-ml-engineer.pdf").content.startswith(b"%PDF")
    assert client.get("/api/assist/resume/..%2F..%2Fprofile.yaml").status_code == 404
    assert client.get("/api/assist/resume/software-engineer.pdf").status_code == 404  # listed but file missing


def test_learn_and_submitted(client):
    job_id, app_id = _seed(client)
    r = client.post("/api/assist/learn", json={"application_id": app_id,
                                               "answers": [{"label": "Codeforces rating", "value": "Not rated yet"}]})
    assert r.json() == {"saved": 1}
    r = client.post("/api/assist/learn", json={"application_id": app_id,
                                               "answers": [{"label": "9. What is your PAN card number?", "value": "X"}]})
    assert r.json() == {"saved": 0}  # IDs you type are never remembered
    with client.app_state.session_factory() as s:
        q = s.query(Question).filter_by(text="Codeforces rating").one()
        assert q.status == QuestionStatus.ANSWERED and q.answer == "Not rated yet"
    r = client.post("/api/assist/submitted", json={"url": "https://in.linkedin.com/jobs/view/x-4011223344"}).json()
    assert r == {"application_id": app_id, "status": "submitted"}
    # a page the app didn't know about becomes a tracker entry
    r = client.post("/api/assist/submitted", json={"url": "https://careers.example.com/apply/9",
                                                   "page_title": "Designer at Example"}).json()
    with client.app_state.session_factory() as s:
        app = s.get(Application, r["application_id"])
        assert app.status == AppStatus.SUBMITTED and app.job.company == "careers.example.com"


def test_next_job_respects_daily_limits(client):
    _, li_app = _seed(client)
    _, is_app = _seed(client, source="internshala", ext_id="5552", url="https://internshala.com/internship/detail/x5552")
    _seed(client, source="greenhouse", ext_id="acme:1", url="https://job-boards.greenhouse.io/acme/jobs/1")
    first = client.get("/api/assist/next").json()
    assert first["application_id"] in (li_app, is_app) and first["remaining"] == 2  # greenhouse is the app's job
    client.post("/api/assist/submitted", json={"application_id": li_app})
    nxt = client.get("/api/assist/next").json()
    assert nxt["application_id"] == is_app and nxt["today"] == {"linkedin": 1}
    _, li2 = _seed(client, ext_id="4099", url="https://in.linkedin.com/jobs/view/y-4099")
    client.post("/api/assist/submitted", json={"application_id": is_app})
    done = client.get("/api/assist/next").json()
    assert done["application_id"] is None and "limits reached" in done["reason"]  # LinkedIn limit (1) used up
    st = client.get("/api/assist/status").json()
    assert st["waiting"] == {"linkedin": 1} and st["limits"]["linkedin"] == 1


def test_the_app_filler_ignores_job_board_jobs(client, settings):
    _seed(client)
    from app.apply.runner import run_apply

    run_apply(client.app_state.session_factory, settings, browser=object(), watch=False)  # no browser needed
    with client.app_state.session_factory() as s:
        assert s.query(Application).one().status == AppStatus.QUEUED  # left for the extension


# ----------------------------------------------------------------------------- the extension's page script

@pytest.fixture(scope="module")
def browser():
    pw_api = pytest.importorskip("playwright.sync_api")
    with pw_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(channel="chrome", headless=True)
        except Exception:  # noqa: BLE001
            pytest.skip("no Chrome available")
        yield b
        b.close()


def test_page_script_never_submits():
    import re

    src = (EXT / "page.js").read_text()
    code = re.sub(r"//.*", "", src)  # ignore comments
    assert ".submit(" not in code and "requestSubmit" not in code
    # keys: ArrowDown / Escape to open and close lists; Enter only as Workday's search-box key, in searchNow()
    # "Unidentified" names no key at all: it only wakes Lever's location search
    assert set(re.findall(r'key:\s*"([^"]+)"', code)) <= {"ArrowDown", "Escape", "Enter", "Unidentified"}
    search_now = code[code.index("function searchNow"):code.index("async function fillCombobox")]
    assert "if (!WORKDAY" in search_now and code.count('"Enter"') == search_now.count('"Enter"')
    # the only things it ever clicks: the field itself (checkbox/combobox), a radio/checkbox option, a dropdown option,
    # and Workday's "Add" / "Add Another" section buttons (btn), found only by that exact text
    assert set(re.findall(r"(\w+)\.click\(\)", code)) <= {"el", "opt", "pick", "btn", "country", "kekaAdd", "kekaBin"}
    # Keka's "+ Add Experience / Education Details", and the bins on its own rows and skills: found by the page function
    # they call, and only in the clean-up after its resume reader ran
    assert code.count("kekaAdd.click()") == 1 and "const kekaAdd = document.querySelector(`[onclick^=\"addNew${" in code
    assert code.count("kekaBin.click()") == 2 and code.count('const kekaBin = ') == 2
    assert "querySelector('[onclick^=\"removeSkill\"]')" in code and "querySelector(`[onclick^=\"remove${" in code
    # "country" is an entry of the open dropdown itself (a list that asks for the country first), nothing else
    assert code.count("country.click()") == 1 and "const country = !pick && via && opts.find(" in code
    assert "/^add( another)?$/i.test(txt(el))" in code and code.count("btn.click()") == 1
    # Ashby's answer buttons: only a pair that reads exactly "Yes" and "No", never a button with any other words
    assert "bs.length === 2" in code and "/^yes$/i.test(txt(bs[0])) && /^no$/i.test(txt(bs[1]))" in code
    # mouse-downs go to a dropdown's own box, and to a place in Lever's suggestion list
    assert code.count('"mousedown", {') == 2 and "pick.matches(LEVER_PLACE)) pick.dispatchEvent" in code
    assert "pick = opts" in code and 'deepAll(document, \'[role="option"]\')' in code


def test_extension_fills_a_form_end_to_end(client, browser):
    page = browser.new_page()
    page.goto(FORM.as_uri())
    page.add_script_tag(content=(EXT / "page.js").read_text())
    fields = page.evaluate("window.__jobAppFill.scan()")
    labels = {f["label"].rstrip("*✱ ").strip(): f for f in fields}
    assert "Are you legally authorized to work in India?" in labels
    page.fill("#email", "already@site.com")  # the site pre-filled this from your account
    fields = page.evaluate("window.__jobAppFill.scan()")
    payload = [{k: f.get(k) for k in ("key", "label", "kind", "required", "id", "name", "options", "maxlength")}
               | {"options": f.get("options") or []} for f in fields]
    res = client.post("/api/assist/answers", json={"url": FORM.as_uri(), "page_title": "ML Intern - Acme",
                                                   "fields": payload}).json()
    resume = {"name": "ai-ml-engineer.pdf", "b64": "JVBERi0xLjQgdGVzdA=="}
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": res["answers"], "unresolved": res["unresolved"],
                                                                "fields": fields, "resume": resume})
    assert out["filled"] >= 6
    assert page.input_value("#first_name") == "Test" and page.input_value("#last_name") == "Person"
    assert page.input_value("#email") == "already@site.com"            # kept what the site pre-filled
    assert page.is_checked("input[name=auth][value=y]") and page.is_checked("input[name=visa][value=n]")
    assert page.evaluate("document.getElementById('hear').selectedOptions[0].text") == "Other"
    assert page.evaluate("document.getElementById('resume').files[0].name") == "ai-ml-engineer.pdf"
    # privacy ticked; "Send me future job opportunities" ticked too: you want to be considered for future roles
    assert page.is_checked("#privacy") and page.is_checked("#news")
    assert "Thank you" not in page.inner_text("body")                  # never submitted
    assert "rgb(245, 158, 11)" in page.get_attribute("#cf", "style")    # Codeforces rating highlighted: needs you
    page.fill("#cf", "1450")
    learned = page.evaluate("(k) => window.__jobAppFill.readValues(k)",
                            [{"key": u["key"], "label": u["label"]} for u in res["unresolved"] if u["label"].startswith("Codeforces")])
    assert [{k: v for k, v in x.items() if k != "key"} for x in learned] == [{"label": "Codeforces Rating", "value": "1450"}]
    page.close()


def test_application_form_at_another_address_matches_by_title(client):
    _, app_id = _seed(client, source="smartrecruiters", ext_id="BoschGroup:744000163675569",
                      url="https://jobs.smartrecruiters.com/BoschGroup/744000163675569-ml-intern", company="Bosch")
    form = "https://jobs.smartrecruiters.com/oneclick-ui/company/BoschGroup/publication/ea685b10-c951-4dea-afb1-bb5342d78f4a"
    m = client.post("/api/assist/match", json={"url": form, "page_title": "Easy apply - ML Intern - Bosch Group"}).json()
    assert m["matched"] and m["application_id"] == app_id
    other = client.post("/api/assist/match", json={"url": form, "page_title": "Easy apply - Data Analyst - Bosch"}).json()
    assert not other["matched"]


SHADOW_FORM = """<!doctype html><html><body><form id="f">
<x-input id="fn" label="First name" required></x-input><x-input id="ln" label="Last name" required></x-input>
<x-input id="site" label="Website"></x-input></form>
<script>
customElements.define("x-input", class extends HTMLElement {
  connectedCallback() {
    const r = this.attachShadow({mode: "open"});
    r.innerHTML = `<label for="i">${this.getAttribute("label")}${this.hasAttribute("required") ? "*" : ""}</label><input id="i">`;
    r.querySelector("input").addEventListener("input", (e) => { this.value = e.target.value; });
  }
});
</script></body></html>"""


def test_extension_reads_and_fills_shadow_dom_forms(client, browser):
    page = browser.new_page()
    page.set_content(SHADOW_FORM)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    fields = page.evaluate("window.__jobAppFill.scan()")
    assert [(f["label"], f["required"]) for f in fields] == [("First name*", True), ("Last name*", True),
                                                             ("Website", False)]
    answers = [{"key": fields[0]["key"], "kind": "text", "value": "Test", "source": "profile"}]
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": answers, "unresolved": [], "fields": fields,
                                                                "resume": None})
    assert out["filled"] == 1
    assert page.evaluate("document.getElementById('fn').value") == "Test"  # the component saw the typing
    page.close()


# Two dropdowns open at once (seen on Wellfound): the location search must pick from its own list,
# never from the role list still open further down the page. A plain text city box gets its suggestion too.
DROPDOWN_FORM = """<!doctype html><html><body style="margin:0;font:16px sans-serif">
<label for="loc">Where are you located?</label>
<input id="loc" role="combobox" aria-autocomplete="list" style="position:absolute;top:40px;left:20px;width:300px">
<ul id="loc-list" style="position:absolute;top:70px;left:20px;width:300px;margin:0;display:none"></ul>
<label for="city" style="position:absolute;top:300px;left:20px">City</label>
<input id="city" autocomplete="off" style="position:absolute;top:330px;left:20px;width:300px">
<ul id="city-list" class="suggestions" style="position:absolute;top:360px;left:20px;width:300px;margin:0;display:none"></ul>
<ul id="roles" role="listbox" style="position:absolute;top:520px;left:20px;width:300px;margin:0">
  <li role="option">Engineering</li><li role="option">Android Developer</li></ul>
<script>
window.picked = [];
const hook = (input, list, items, attrs) => input.addEventListener("input", () => setTimeout(() => {
  list.innerHTML = items.filter((t) => t.toLowerCase().startsWith(input.value.toLowerCase().slice(0, 4)))
    .map((t) => `<li ${attrs}>${t}</li>`).join("");
  list.style.display = "block";
  list.querySelectorAll("li").forEach((li) => li.addEventListener("click", () => {
    input.value = li.textContent; window.picked.push(li.textContent); list.style.display = "none"; }));
}, 400));
hook(loc, document.getElementById("loc-list"),
     ["Hyderabad, Sindh, Pakistan", "Hyderabad, Telangana, India", "Hyderabad Thall, Punjab, Pakistan"], 'role="option"');
hook(city, document.getElementById("city-list"), ["Hyderabad, Telangana, India", "Hyderabad, Sindh, Pakistan"], "");
document.querySelectorAll("#roles li").forEach((li) => li.addEventListener("click", () => window.picked.push(li.textContent)));
</script></body></html>"""


def test_extension_picks_from_the_right_dropdown(client, browser):
    page = browser.new_page()
    page.set_content(DROPDOWN_FORM)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    fields = {f["id"]: f for f in page.evaluate("window.__jobAppFill.scan()")}
    answers = [
        {"key": fields["loc"]["key"], "kind": "combobox", "source": "profile",
         "value": {"type": "Hyderabad", "want": ["Hyderabad, Telangana, India", "Hyderabad, Telangana", "Hyderabad"]}},
        {"key": fields["city"]["key"], "kind": "text", "source": "profile", "value": "Hyderabad, Telangana, India"},
    ]
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)",
                        {"answers": answers, "unresolved": [], "fields": list(fields.values()), "resume": None})
    assert out["failed"] == 0
    assert page.evaluate("window.picked") == ["Hyderabad, Telangana, India", "Hyderabad, Telangana, India"]
    page.close()


# A skills multi-select whose open list has its own search box (seen on a campus hiring site): the search box is
# never treated as a question, and several matching skills are picked.
SKILLS_FORM = """<!doctype html><html><body style="margin:0;font:16px sans-serif">
<label for="skills" style="position:absolute;top:10px;left:20px">Primary Skills *</label>
<input id="skills" role="combobox" readonly style="position:absolute;top:40px;left:20px;width:300px">
<div class="dropdown-menu" id="menu" style="position:absolute;top:70px;left:20px;width:300px;display:none">
  <input class="search-input" placeholder="Type here">
  <ul role="listbox">
    <li role="option">(OOP) Object-Oriented Programming</li><li role="option">Python</li>
    <li role="option">(RAG)</li><li role="option">Photoshop</li><li role="option">Machine Learning</li></ul>
</div>
<script>
window.picked = [];
skills.addEventListener("click", () => { menu.style.display = "block"; });
menu.querySelectorAll("li").forEach((li) => li.addEventListener("click", () => {
  window.picked.push(li.textContent); li.setAttribute("aria-selected", "true");
  skills.value = window.picked.join(", "); }));
</script></body></html>"""


def test_skills_multiselect_and_its_search_box(client, browser):
    page = browser.new_page()
    page.set_content(SKILLS_FORM)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    page.click("#skills")  # the list is open, so its search box is on screen
    fields = page.evaluate("window.__jobAppFill.scan()")
    assert [f["id"] for f in fields] == ["skills"]  # the search box isn't a question
    answers = [{"key": fields[0]["key"], "kind": "combobox", "source": "profile",
                "value": {"type": None, "want": ["Python", "Machine Learning", "RAG", "OOP"], "multi": True}}]
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)",
                        {"answers": answers, "unresolved": [], "fields": fields, "resume": None})
    assert out["failed"] == 0
    assert page.evaluate("window.picked") == ["Python", "Machine Learning", "(RAG)", "(OOP) Object-Oriented Programming"]
    assert page.evaluate("document.querySelector('.search-input').value") == ""
    page.close()


SCHOOL_FORM = """<!doctype html><html><body>
<h3>Education Details</h3>
<div class="block"><div class="box"><div class="field"><label for="ug">Year Of Passing</label>
  <select id="ug"><option></option><option>2027</option></select></div></div></div>
<div class="block"><div class="head"><span>Previous Education 1</span><button>× Remove</button></div>
  <div class="box"><div class="field"><label for="t1">Education Type</label>
    <select id="t1"><option></option><option>10th</option><option>12th/Diploma</option></select></div>
  <div class="field"><label for="p1">Percentage</label><input id="p1"></div></div></div>
<div class="block"><div class="head"><span>Previous Education 2</span><button>× Remove</button></div>
  <div class="box"><div class="field"><label for="t2">Education Type</label>
    <select id="t2"><option></option><option>10th</option><option selected>12th/Diploma</option></select></div>
  <div class="field"><label for="p2">Percentage</label><input id="p2"></div></div></div>
</body></html>"""


def test_extension_reports_each_fields_block(client, browser):
    page = browser.new_page()
    page.set_content(SCHOOL_FORM)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    got = {f["id"]: (f["section"], f["current"]) for f in page.evaluate("window.__jobAppFill.scan()")}
    assert got["t1"] == ("Previous Education 1", "") and got["p1"][0] == "Previous Education 1"
    assert got["t2"] == ("Previous Education 2", "12th/Diploma") and got["p2"][0] == "Previous Education 2"
    assert got["ug"][0] == "Education Details"
    page.close()


# A dropdown whose options don't match the app's answer (Wellfound's proficiency list): the extension reports the
# real options, the app chooses among them, and the second fill picks it. Its read-back shows the chosen text.
PROFICIENCY_FORM = """<!doctype html><html><body style="margin:0;font:16px sans-serif">
<label for="prof">What is your proficiency in PyTorch and Python?*</label>
<div style="position:absolute;top:40px;left:20px;width:300px"><div id="shown"></div>
<input id="prof" role="combobox" aria-controls="prof-list" style="width:300px"></div>
<ul id="prof-list" role="listbox" style="position:absolute;top:70px;left:20px;width:300px;margin:0;display:none">
  <li role="option">Never used them</li><li role="option">Used them in a course</li>
  <li role="option">Built several projects with them</li></ul>
<script>
const list = document.getElementById("prof-list");
prof.addEventListener("click", () => { list.style.display = "block"; });
prof.addEventListener("blur", () => setTimeout(() => { list.style.display = "none"; }, 300));
list.querySelectorAll("li").forEach((li) => li.addEventListener("mousedown", () => {}));
list.querySelectorAll("li").forEach((li) => li.addEventListener("click", () => {
  document.getElementById("shown").textContent = li.textContent; prof.value = ""; list.style.display = "none"; }));
</script></body></html>"""


def test_dropdown_second_look_chooses_from_the_real_options(client, browser):
    page = browser.new_page()
    page.set_content(PROFICIENCY_FORM)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    fields = page.evaluate("window.__jobAppFill.scan()")
    res = client.post("/api/assist/answers", json={"url": "https://wellfound.com/x", "fields": fields}).json()
    first = page.evaluate("(p) => window.__jobAppFill.fill(p)",
                          {"answers": res["answers"], "unresolved": res["unresolved"], "fields": fields, "resume": None})
    key = fields[0]["key"]
    assert first["seen"][key] == ["Never used them", "Used them in a course", "Built several projects with them"]
    assert page.evaluate("document.getElementById('prof').value") == ""          # nothing half-typed left behind
    # second look: with the real options, the app's answer can be matched, or the AI (absent here) asked
    again = [{**fields[0], "options": first["seen"][key]}]
    engine_pick = client.post("/api/assist/answers", json={"url": "https://wellfound.com/x", "fields": again}).json()
    assert engine_pick["unresolved"] and not engine_pick["answers"]                # no AI in tests: left to you
    answers = [{"key": key, "kind": "combobox", "source": "ai",
                "value": {"type": None, "want": ["Built several projects with them"], "fallback": None}}]
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": answers, "unresolved": [], "fields": fields,
                                                                "resume": None})
    assert out["filled"] == 1
    shown = page.evaluate("(k) => window.__jobAppFill.readValues(k)", [{"key": key, "label": "Proficiency"}])
    assert shown[0]["value"] == "Built several projects with them"
    page.close()


# Wellfound's react-select: the input has no role (only aria-autocomplete), a click does nothing, the list opens on
# mouse-down or the down arrow, and typing a word that isn't an option empties the list.
REACT_SELECT_FORM = """<!doctype html><html><body style="margin:0;font:16px sans-serif">
<label for="rs-input">What is your proficiency in PyTorch and Python?*</label>
<div class="rs__control" id="control" style="position:absolute;top:40px;left:20px;width:300px">
  <div class="rs__single-value" id="shown"></div>
  <input id="rs-input" aria-autocomplete="list" autocomplete="off" style="width:300px"></div>
<div id="menu" style="position:absolute;top:70px;left:20px;width:300px;display:none"></div>
<script>
const opts = ["Expert", "Intermediate", "Beginner"], menu = document.getElementById("menu"), input = document.getElementById("rs-input");
window.opened = 0;
function render() {
  const q = input.value.toLowerCase();
  menu.innerHTML = opts.filter((o) => o.toLowerCase().includes(q))
    .map((o, i) => `<div class="rs__option" id="react-select-2-option-${i}">${o}</div>`).join("");
  menu.querySelectorAll(".rs__option").forEach((d) => d.addEventListener("click", () => {
    document.getElementById("shown").textContent = d.textContent; input.value = ""; menu.style.display = "none"; }));
}
const open = () => { window.opened++; render(); menu.style.display = "block"; };
document.getElementById("control").addEventListener("mousedown", (e) => {
  if (menu.style.display === "block" && e.target !== input) { menu.style.display = "none"; return; }
  open(); });
input.addEventListener("keydown", (e) => { if (e.key === "ArrowDown") open(); });
input.addEventListener("input", () => { render(); menu.style.display = "block"; });
input.addEventListener("blur", () => setTimeout(() => { menu.style.display = "none"; }, 300));
</script></body></html>"""


def test_react_select_dropdown_is_opened_and_answered(client, browser):
    page = browser.new_page()
    page.set_content(REACT_SELECT_FORM)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    fields = page.evaluate("window.__jobAppFill.scan()")
    assert fields[0]["kind"] == "combobox"
    key = fields[0]["key"]
    # the test profile has no skill levels, so the app has no answer yet: the extension still opens the list
    # and reports its real options for the second look
    first = page.evaluate("(p) => window.__jobAppFill.fill(p)",
                          {"answers": [], "unresolved": [{"key": key}], "fields": fields, "resume": None})
    assert first["seen"][key] == ["Expert", "Intermediate", "Beginner"]
    answers = [{"key": key, "kind": "combobox", "source": "profile",
                "value": {"type": None, "want": ["Advanced", "Proficient", "Expert"], "fallback": None}}]
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": answers, "unresolved": [], "fields": fields,
                                                                "resume": None})
    assert out["filled"] == 1 and page.inner_text("#shown") == "Expert"
    shown = page.evaluate("(k) => window.__jobAppFill.readValues(k)", [{"key": key, "label": "Proficiency"}])
    assert shown[0]["value"] == "Expert"
    page.close()


# "Skills*: Search and add your skills" (seen on many job sites): a labelled search box IS the question. It lists
# suggestions only after you type, and each pick becomes a chip and clears the box.
TAG_SEARCH_FORM = """<!doctype html><html><body style="margin:0;font:16px sans-serif">
<div class="field"><label for="sk">Skills<span>*</span></label>
<div id="chips"></div>
<input id="sk" placeholder="Search and add your skills" autocomplete="off" style="width:400px"></div>
<ul id="sugg" style="position:absolute;top:80px;left:8px;width:400px;margin:0;display:none"></ul>
<script>
const all = ["Python", "Python Scripting", "PyTorch", "Java", "JavaScript", "SQL", "Machine Learning", "Deep Learning",
             "Docker", "React", "Figma"];
const sk = document.getElementById("sk"), sugg = document.getElementById("sugg");
window.chips = [];
sk.addEventListener("input", () => setTimeout(() => {
  const q = sk.value.toLowerCase();
  sugg.innerHTML = q ? all.filter((s) => s.toLowerCase().includes(q) && !window.chips.includes(s))
    .map((s) => `<li role="option">${s}</li>`).join("") : "";
  sugg.style.display = q ? "block" : "none";
  sugg.querySelectorAll("li").forEach((li) => li.addEventListener("click", () => {
    window.chips.push(li.textContent); sk.value = ""; sugg.style.display = "none"; }));
}, 200));
</script></body></html>"""


def test_skills_search_box_is_filled_with_several_skills(client, browser):
    page = browser.new_page()
    page.set_content(TAG_SEARCH_FORM)
    page.add_script_tag(content=(EXT / "page.js").read_text())
    fields = page.evaluate("window.__jobAppFill.scan()")
    assert [(f["label"].rstrip("*"), f["kind"]) for f in fields] == [("Skills", "combobox")]
    want = {"type": None, "want": ["Python", "Java", "SQL", "Machine Learning", "Kubernetes", "Deep Learning"],
            "fallback": None, "multi": True}
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": [
        {"key": fields[0]["key"], "kind": "combobox", "value": want, "source": "profile"}],
        "unresolved": [], "fields": fields, "resume": None})
    assert out["filled"] == 1
    assert page.evaluate("window.chips") == ["Python", "Java", "SQL", "Machine Learning", "Deep Learning"]
    assert page.evaluate("document.getElementById('sk').value") == ""   # nothing half-typed left ("Kubernetes")
    page.close()


def test_a_long_consent_checkbox_never_fails_the_page(client):
    consent = "By registering for this opportunity, you agree to share the data mentioned in this form " * 8
    r = client.post("/api/assist/answers", json={"url": "https://unstop.com/x", "page_title": "x" * 900,
                                                 "fields": [{"key": "a", "label": consent, "kind": "checkbox",
                                                             "current": consent, "section": consent},
                                                            {"key": "b", "label": "First name", "kind": "text"}]})
    assert r.status_code == 200
    assert any(a["key"] == "b" for a in r.json()["answers"])


def test_a_box_you_already_ticked_is_never_unticked(browser):
    page = browser.new_page()
    page.set_content('<label><input type="checkbox" id="c" checked> By registering you agree to the terms</label>'
                     '<label><input type="checkbox" id="d"> I agree to the privacy policy</label>')
    page.add_script_tag(content=(EXT / "page.js").read_text())
    fields = page.evaluate("window.__jobAppFill.scan()")
    keys = {f["label"][:5]: f["key"] for f in fields}
    answers = [{"key": keys["By re"], "kind": "checkbox", "value": False, "source": "profile"},
               {"key": keys["I agr"], "kind": "checkbox", "value": True, "source": "profile"}]
    page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": answers, "unresolved": [], "fields": fields,
                                                         "resume": None})
    assert page.is_checked("#c") and page.is_checked("#d")
    page.close()
