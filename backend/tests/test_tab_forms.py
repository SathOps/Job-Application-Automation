"""Lever and Ashby forms, filled by the extension in your own Chrome (these sites reject automated browsers)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from app import tracker
from app.apply.answers import Answer, AnswerEngine, JobContext
from app.apply.fill import choose_option, other_option
from app.apply.formscan import Field
from app.models import AppStatus, Application, JobStatus, QuestionStatus
from app.profile import load_profile, load_profile_with_raw
from tests.conftest import FIXTURE_PROFILE
from tests.test_assist import EXT, browser  # noqa: F401

FIX = Path(__file__).parent / "fixtures"


def _seed(client, source, n=1, company="Acme"):
    s = client.app_state.session_factory()
    ids = []
    for i in range(n):
        jid = f"d7608271-a46f-4783-b5a9-05737398d3{i:02d}"
        job, _ = tracker.upsert_job(s, source=source, external_id=f"{company.lower()}{i}:{jid}", url=f"https://x.test/{source}/{i}",
                                    company=f"{company} {i}", title="ML Intern", location="San Francisco, USA",
                                    role_family="ai_ml_engineer", status=JobStatus.MATCHED, priority=0.9 - i / 100)
        ids.append(tracker.create_application(s, job, load_profile(FIXTURE_PROFILE)).id)
    s.commit()
    s.close()
    return ids


def _fill(client, browser, name, title, url):  # noqa: F811
    """What the extension does: scan, ask the app, fill, then a second look at lists whose options didn't match."""
    page = browser.new_page()
    page.goto((FIX / name).as_uri())
    page.evaluate((EXT / "page.js").read_text())
    fields = page.evaluate("window.__jobAppFill.scan()")
    keep = ("key", "label", "kind", "required", "id", "name", "options", "maxlength", "section", "current")
    ask = lambda fs: client.post("/api/assist/answers", json={  # noqa: E731
        "url": url, "page_title": title, "fields": [{k: f.get(k) for k in keep} | {"options": f.get("options") or []} for f in fs]}).json()
    go = lambda fs, r: page.evaluate("(p) => window.__jobAppFill.fill(p)", {  # noqa: E731
        "answers": r["answers"], "unresolved": r["unresolved"], "fields": fs, "resume": None})
    res = ask(fields)
    out = go(fields, res)
    if out["seen"]:
        again = [dict(f, kind="combobox", options=out["seen"][f["key"]]) for f in fields if f["key"] in out["seen"]]
        go(again, ask(again))
    return page, fields, res


def test_ashby_form(client, browser):  # noqa: F811
    _seed(client, "ashby")
    url = "https://jobs.ashbyhq.com/acme0/d7608271-a46f-4783-b5a9-05737398d300/application"
    page, fields, res = _fill(client, browser, "ashby.html", "ML Intern @ Acme", url)
    by = {f["label"]: f for f in fields}
    auth = by["Are you authorized to work lawfully in the United States?"]
    assert (auth["kind"], auth["options"], auth["required"]) == ("radio", ["Yes", "No"], True)
    assert by["Degree Type"]["options"] == ["Undergraduate/Bachelors", "Master's", "Other"]  # one question, not three
    assert by["Start Date Month"]["section"] == "Education 1"
    pressed = page.eval_on_selector_all("[aria-pressed=true]", "e => e.map((x) => x.textContent)")
    assert pressed == ["No", "Yes"]                      # US: not authorized; yes, a Bachelor's
    ticked = page.eval_on_selector_all("input[type=checkbox]:checked", "e => e.map((x) => x.id)")
    assert ticked == ["d0", "h2", "pp0"]                 # Bachelor's only, "Other" only, privacy notice
    assert not page.is_checked("#arb0")                  # an arbitration agreement is yours to accept
    assert any("Arbitration" in u["label"] for u in res["unresolved"])
    assert page.input_value("#startbox") == date.today().strftime("%m/%d/%Y")
    assert page.evaluate("[sm.value, sy.value]") == ["August", "2023"]
    assert page.input_value("#uni") == "Other"           # never another university that shares the word "University"
    assert page.title() == "ML Intern @ Acme"            # the "Submit" / "No" pair isn't an answer: never pressed
    learned = page.evaluate("(k) => window.__jobAppFill.readValues(k)", [{"key": auth["key"], "label": "auth"},
                                                                         {"key": by["Degree Type"]["key"], "label": "deg"}])
    assert [x["value"] for x in learned] == ["No", "Undergraduate/Bachelors"]
    page.close()


def test_lever_form(client, browser):  # noqa: F811
    page, fields, _ = _fill(client, browser, "lever.html", "Acme - ML Intern", "https://jobs.lever.co/acme0/x/apply")
    assert [f["label"] for f in fields][1:] == ["Current location", "What gender do you identify as?", "What is your location?"]
    assert page.input_value("#location-input") == page.input_value("#selected-location") == "Hyderabad, Telangana, IND"
    assert page.evaluate("document.querySelector('[name=c]').value") == "India"
    page.close()


def test_a_box_the_site_emptied_is_not_called_filled(browser):  # noqa: F811
    page = browser.new_page()
    page.set_content('<form><label for="a">Town</label><input id="a"><label for="b">B</label><input id="b"></form>'
                     '<script>a.addEventListener("blur", () => { a.value = ""; });</script>')
    page.evaluate((EXT / "page.js").read_text())
    f = page.evaluate("window.__jobAppFill.scan()")
    out = page.evaluate("(p) => window.__jobAppFill.fill(p)", {"answers": [
        {"key": x["key"], "kind": "text", "value": "v", "source": "profile"} for x in f], "unresolved": [], "fields": f, "resume": None})
    assert (out["filled"], out["failedKeys"]) == (1, [f[0]["key"]])
    page.close()


def test_batch_lists_only_forms_without_an_account(client):
    lever, ashby = _seed(client, "lever", 4, "Leverco"), _seed(client, "ashby", 4, "Ashbyco")
    for src in ("linkedin", "workday", "internshala", "unstop", "wellfound", "greenhouse"):
        _seed(client, src, 1, src.title())
    r = client.get("/api/assist/batch").json()
    assert len(r["jobs"]) == 5 and r["waiting"] == 8
    assert {j["source"] for j in r["jobs"]} <= {"lever", "ashby"}
    assert all(j["url"].startswith(("https://jobs.lever.co/", "https://jobs.ashbyhq.com/")) and
               j["url"].endswith(("/apply", "/application")) for j in r["jobs"])
    seen = [j["application_id"] for j in r["jobs"]]
    rest = client.get("/api/assist/batch", params={"skip": ",".join(map(str, seen))}).json()
    assert sorted(seen + [j["application_id"] for j in rest["jobs"]]) == sorted(lever + ashby)
    keka = _seed(client, "keka", 2, "Kekaco")
    only = client.get("/api/assist/batch", params={"n": 5, "source": "keka"}).json()
    assert sorted(j["application_id"] for j in only["jobs"]) == sorted(keka) and only["waiting"] == 2
    assert {j["source"] for j in only["jobs"]} == {"keka"}
    assert client.get("/api/assist/batch", params={"source": "linkedin"}).json()["waiting"] == 10   # never a site with logins


def test_extension_never_submits_or_leaves_those_pages():
    import re

    m = json.loads((EXT / "manifest.json").read_text())
    assert m["background"] == {"service_worker": "background.js"}
    code = re.sub(r"(?m)(^|\s)//.*", "", "".join((EXT / f).read_text() for f in ("fill.js", "background.js", "popup.js")))
    assert ".click(" not in code and ".submit(" not in code and "requestSubmit" not in code and "debugger" not in code
    bg = (EXT / "background.js").read_text()
    assert r"/^https:\/\/(jobs\.lever\.co|jobs\.ashbyhq\.com|[\w-]+\.keka\.com)\//" in bg
    assert bg.index("FORM_PAGES.test(job.url)") < bg.index("chrome.tabs.create")
    # by themselves: Keka only, behind the tab you're using, a few at a time, and only while the switch is on
    auto = bg[bg.index("async function autoKeka"):bg.index("let busy")]
    assert auto.index("if (!on) return") < auto.index('job.source !== "keka" || !FORM_PAGES.test(job.url)') < auto.index("chrome.tabs.create")
    assert "active: false" in auto and "active: true" not in auto and "open.length >= AUTO_TABS" in auto
    # a form left empty (the app restarted during a fill) is tried again, a few times, and never one you typed in
    assert auto.index("if (!on) return") < auto.index("await fillEmptyKeka()") < auto.index("chrome.tabs.create")
    again = bg[bg.index("async function fillEmptyKeka"):bg.index("async function autoKeka")]
    assert "boxes.every((b) => !b.value.trim())" in again and ">= TRIES" in again and "chrome.tabs.create" not in again


def test_choices_that_only_share_a_filler_word():
    assert choose_option(["Queen Mary University of London", "University of Oxford"], "Acme University") is None
    assert choose_option(["Master's", "PhD"], "Bachelor's") is None
    assert choose_option(["-", "Yes"], "-") == "-"


def _engine(session, company="Acme"):
    p, raw = load_profile_with_raw(FIXTURE_PROFILE)
    return AnswerEngine(p, raw, session, JobContext(company, "ML Intern", "San Francisco, USA", "", "internship", False), None)


def _ask(session, label, kind="text", options=()):
    a = _engine(session).answer(Field(key="k", label=label, kind=kind, options=list(options), required=True))
    return a.value if a else None


def test_agreements_are_yours(session):
    for label in ("I have read and understood the Arbitration Agreement", "I confirm I have read the above.",
                  "AI Policy for Application", "I agree to the NDA",
                  "I confirm this is true and reflects my own experience and thinking"):
        for kind in ("checkbox", "radio"):
            assert _ask(session, label, kind, ["Yes", "No"] if kind == "radio" else []) is None, label
    assert _ask(session, "I agree to the privacy policy", "checkbox") is True


def test_new_rules(session):
    assert _ask(session, "How did you hear about Hex? (eg LinkedIn, Friend, Product Hunt, etc.)")[0] == "Other"
    years = ["2025", "2026", "2027", "Other"]
    year = load_profile_with_raw(FIXTURE_PROFILE)[1]["education"][0]["end"][:4]
    assert _ask(session, "Please include your intended graduation year for the degree you are currently pursuing", "select", years) == [year]
    places = ["New York, NY", "San Francisco, CA", "None of these"]
    assert _ask(session, "Please indicate all of the locations you would be interested in relocating to", "checkbox_group", places) == places[:2]
    assert _ask(session, "Phone", "radio", ["Yes - I consent to receiving WhatsApp messages",
                                            "No - I do not consent to receiving WhatsApp messages"]) == "No"


def test_based_there_or_open_to_relocating_is_a_yes(session):
    for q in ("Are you currently based in Bangalore or open to relocate?", "Are you located in Pune, or willing to relocate?"):
        assert _ask(session, q, "radio", ["Yes", "No"]) == "Yes"
    assert choose_option(["Yes", "No"], _ask(session, "Are you currently based in Bangalore?", "radio", ["Yes", "No"])) == "No"


def test_saved_answer_that_is_not_in_this_list_is_asked_again(client):
    (a, b) = _seed(client, "greenhouse", 2, "Snork")
    s = client.app_state.session_factory()
    one, two = s.get(Application, a), s.get(Application, b)
    q = tracker.record_question(s, "Which team?", application=one)
    tracker.answer_question(s, q, "Vision")
    again = tracker.ask(s, "Which team?", options=["Search", "Ads"], application=one)
    tracker.set_status(s, one, AppStatus.NEEDS_INPUT, "x")
    assert again.id != q.id and again.status == QuestionStatus.PENDING and again.options == ["Search", "Ads"]
    assert tracker.answer_question(s, again, "Search") == [one] and one.status == AppStatus.QUEUED
    f = Field(key="k", label="Which team?", kind="combobox")
    assert _engine(s, one.job.company).answer(f).value == "Search"   # only for that company
    assert _engine(s, two.job.company).answer(f).value == "Vision"   # everyone else keeps your usual answer
    f.options = ["Search", "Ads"]
    assert _engine(s, two.job.company).other_choice(f, Answer("Vision", "answer_bank")) is None
    s.close()


def test_a_list_is_answered_again_once_its_options_are_known(session):
    """WPP (India) asks about sponsorship with "Citizen / Permanent Resident / …" and no Yes / No."""
    p, raw = load_profile_with_raw(FIXTURE_PROFILE)
    e = AnswerEngine(p, raw, session, JobContext("WPP", "ML Intern", "Mumbai, India", "", "internship", True), None)
    f = Field(key="k", label="Do you now, or will you in the future, require sponsorship for employment visa status?", kind="combobox")
    first = e.answer(f)
    f.options = ["Citizen", "Permanent Resident", "Visa Holder", "Require Sponsorship"]
    assert choose_option(f.options, first.value) is None
    assert choose_option(f.options, e.other_choice(f, first).value) == "Citizen"


def _at(session, place, label, kind="radio", options=("Yes", "No")):
    p, raw = load_profile_with_raw(FIXTURE_PROFILE)
    e = AnswerEngine(p, raw, session, JobContext("Acme", "ML Intern", place, "", "internship", "India" in place), None)
    a = e.answer(Field(key="k", label=label, kind=kind, options=list(options), required=True))
    return a.value if a else None


def test_false_answers_of_2026_12_19(session):
    thai = ("This role does not include visa sponsorship and is only open to people with current work authorization in "
            "Thailand. Are you able to legally work in Thailand without visa sponsorship?")
    assert _at(session, "Bangkok, Thailand", thai) == "No"
    assert _at(session, "Pune, India", "Are you able to work in India without sponsorship?") == "Yes"
    for q in ("Are you currently pursuing a Masters Degree?", "Are you currently pursuing a PhD?",
              "Are you currently enrolled in a Master's program?"):
        assert _at(session, "Austin, USA", q) == "No"
    assert _at(session, "Austin, USA", "Are you pursuing a Bachelor's, Master's or PhD in Computer Science?") == "Yes"
    assert _at(session, "Seoul", "Expected graduation date (Year/Month)?", "text", ()) == "2027/05"
    assert "work visa" in _at(session, "Dublin", "If you require sponsorship, please list the type of support you may require.", "text", ())
    assert _at(session, "Pune, India", "Please choose the country in which you are located.", "combobox", ()) == ["India"]


def test_a_not_is_never_matched_by_its_opposite():
    vet = ["I identify as a protected veteran", "I prefer not to answer"]
    assert choose_option(vet, ["I am not a protected veteran", "I am not a veteran", "No"]) != vet[0]
    assert choose_option(["I am not a student here", "Visitor"], "I am a student here") is None
    assert choose_option([*vet, "I am not a veteran"], ["I am not a protected veteran", "I am not a veteran"]) == "I am not a veteran"


def test_other_is_never_another_region():
    assert other_option(["Other - Africa", "Other - Asia", "Other - Europe"]) == "Other - Asia"
    assert other_option(["Christian Brothers University"]) is None and other_option(["Other - Africa"]) is None
    assert other_option(["0 - Other"]) == "0 - Other"


STATES = [f"State {i}" for i in range(50)] + ["Indiana", "Texas", "Ontario", "Nova Scotia"]
RESIDE = "Which U.S. State or Canadian Province do you reside in?"


def test_a_us_state_is_never_made_up(client):
    """Affirm lists only states and provinces (2026-12-19): "none" fits nothing, so you're asked, never guessed for."""
    (a,) = _seed(client, "greenhouse", 1, "Snork")
    s = client.app_state.session_factory()
    app = s.get(Application, a)
    for text in (RESIDE, tracker.question_at(RESIDE, app.job.company)):
        tracker.answer_question(s, tracker.record_question(s, text), "none")
    e, f = _engine(s, app.job.company), Field(key="k", label=RESIDE, kind="combobox", required=True)
    first = e.answer(f)
    assert first.value == "none" and choose_option(STATES, "none") is None
    f.options = STATES
    assert e.other_choice(f, first) is None
    assert tracker.ask(s, RESIDE, options=STATES, application=app).status == QuestionStatus.PENDING
    for outside in ("Outside the U.S. and Canada", "Outside of US/Canada", "Not in the US", "N/A", "Other"):
        f.options = [*STATES, outside]
        assert choose_option(f.options, e.other_choice(f, first).value) == outside
    s.close()


def test_a_long_list_is_seen_to_its_end(browser):  # noqa: F811
    from app.apply.fill import fill_combobox

    page = browser.new_page()
    page.set_content("<label for=b>State</label><input id=b role=combobox aria-controls=l><ul id=l role=listbox>"
                     + "".join(f"<li role=option>{o}</li>" for o in [*STATES, "Outside the US"]) + "</ul>")
    res = fill_combobox(page, Field(key="#b", label="State", kind="combobox", id="b"), "none")
    assert not res.ok and res.options[-1] == "Outside the US"
    page.close()


def test_a_visa_question_answered_for_this_company_is_not_asked_again(session, profile):
    """Waymo, 2026-12-20: "If yes, what kind?" was answered "Other", then asked again."""
    from app import tracker
    from app.apply.answers import Answer, never_banked
    from app.apply.fill import choose_option
    from app.apply.formscan import Field
    from app.models import Question, QuestionStatus

    label = "If yes, what kind? (If you do not require work authorization sponsorship please select Not Applicable.)"
    assert never_banked(label)
    for company, answer in (("Waymo", "Other"), (None, "Not applicable")):
        text = tracker.question_at(label, company) if company else label
        session.add(Question(key=tracker.normalize_question(text), text=text, answer=answer, status=QuestionStatus.ANSWERED))
    session.flush()
    f = Field(key="#v", kind="combobox", label=label, required=True, options=["CPT", "OPT", "J-1", "Other", "Not applicable"])
    tried = Answer("Yes", "profile")
    assert choose_option(f.options, _engine(session, "Waymo").other_choice(f, tried).value) == "Other"
    assert _engine(session, "Elsewhere Inc").other_choice(f, tried) is None  # never another company's answer
