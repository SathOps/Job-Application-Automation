"""Auto-submit: only no-login career sites, only forms answered entirely from your profile / saved answers,
never past a CAPTCHA, and only counted as submitted when the site confirms. All against local pages: nothing
is ever sent to a real site."""

from __future__ import annotations

import inspect

import pytest

from app.apply import submit as autosubmit

FORM = """<!doctype html><html><body>
<p>{desc}</p>
<form id="f" onsubmit="event.preventDefault()">
  <label for="first_name">First Name*</label><input id="first_name" name="first_name" required>
  {extra}
  <button id="submit_app" type="submit">Submit application</button>
</form>
<script>
window.clicks = 0;
document.getElementById("submit_app").addEventListener("click", () => {{
  window.clicks++;
  {on_submit}
}});
</script></body></html>"""
THANKS = 'setTimeout(() => { document.body.innerHTML = "<h1>Thank you for applying!</h1>"; }, 300);'


def page_with(browser, *, desc="", extra="", on_submit=THANKS):  # noqa: ANN001
    page = browser.new_page()
    page.set_content(FORM.format(desc=desc, extra=extra, on_submit=on_submit))
    return page


def test_submits_and_waits_for_the_sites_confirmation(browser):
    page = page_with(browser)
    ok, what = autosubmit.submit(page, "greenhouse", wait_seconds=5)
    assert ok and "confirmed" in what
    assert page.evaluate("window.clicks") == 1
    page.close()


def test_never_clicks_past_a_captcha(browser):
    page = page_with(browser, extra='<iframe src="https://www.google.com/recaptcha/api2/anchor?k=x" '
                                    'style="width:300px;height:80px"></iframe>')
    ok, what = autosubmit.submit(page, "greenhouse", wait_seconds=2)
    assert not ok and "CAPTCHA" in what
    assert page.evaluate("window.clicks") == 0
    page.close()


def test_success_words_already_on_the_page_are_not_a_confirmation(browser):
    page = page_with(browser, desc="Once your application has been received, our team will review it.",
                     on_submit="")  # the click does nothing: the site never confirmed
    ok, what = autosubmit.submit(page, "greenhouse", wait_seconds=2)
    assert not ok and "didn't confirm" in what
    page.close()


def test_a_site_error_after_submit_is_left_for_you(browser):
    page = page_with(browser, on_submit='document.body.insertAdjacentHTML("beforeend", "<p>This field is required</p>");')
    ok, what = autosubmit.submit(page, "greenhouse", wait_seconds=2)
    assert not ok and "error" in what
    page.close()


def test_sites_with_your_account_are_never_submitted(browser):
    page = page_with(browser)
    for source in ("lever", "ashby", "linkedin", "wellfound", "internshala", "workday", "smartrecruiters", "naukri", "unstop"):
        ok, _ = autosubmit.submit(page, source, wait_seconds=1)
        assert not ok
    assert page.evaluate("window.clicks") == 0
    page.close()


ROW = dict(label="First Name", required=True, value="Test", source="profile")


@pytest.mark.parametrize(("source", "rows", "resume", "held"), [
    ("greenhouse", [ROW, dict(ROW, label="Resume", source="resume")], "/r.pdf", None),
    ("greenhouse", [ROW, dict(ROW, label="Visa?", source="answer_bank")], "/r.pdf", None),
    ("lever", [ROW], "/r.pdf", "Lever"),
    ("greenhouse", [ROW, dict(ROW, label="Why us?", source="ai")], "/r.pdf", "AI-written"),
    ("ashby", [ROW], "/r.pdf", "Ashby"),
    ("greenhouse", [ROW], None, "Resume"),
    ("greenhouse", [ROW, dict(ROW, label="Notice", value=None, source="missing")], "/r.pdf", "unanswered"),
    ("wellfound", [ROW], "/r.pdf", "account"),
    ("greenhouse", [ROW, dict(ROW, label="Optional", required=False, value=None, source="skipped")], "/r.pdf", None),
])
def test_what_gets_held_for_you(source, rows, resume, held):
    reason = autosubmit.why_not(source, rows, resume)
    assert (reason is None) if held is None else (held in reason)


def test_auto_submit_is_off_unless_you_turn_it_on():
    assert not autosubmit.enabled(None) and not autosubmit.enabled("never")
    assert autosubmit.enabled("safe")


def test_only_submit_py_presses_submit():
    from app.apply import fill, runner, schedule

    for mod in (runner, schedule):
        assert ".click(" not in inspect.getsource(mod), mod.__name__
    assert "submit" not in inspect.getsource(fill).lower()  # the filler clicks dropdowns, never a submit button
    src = inspect.getsource(autosubmit)
    assert src.count(".click(") == 1  # one button press, guarded by everything above it


def test_runner_submits_a_complete_form_and_records_it(browser, session, settings, profile, monkeypatch):
    from app import tracker
    from app.apply import platforms, runner
    from app.models import AppStatus, ApplyRun, Job, JobStatus, SubmitMode

    page_html = FORM.format(desc="", extra='<label for="r">Resume*</label><input id="r" type="file" name="resume">',
                            on_submit=THANKS)
    form = settings.data_dir / "form.html"
    form.write_text(page_html)
    monkeypatch.setattr(platforms, "apply_url", lambda job: form.as_uri())
    monkeypatch.setitem(platforms.PLATFORMS, "greenhouse", platforms.Platform("greenhouse", "#first_name"))
    p = profile.model_copy(deep=True)
    p.settings.submitting = "safe"
    job = Job(source="greenhouse", external_id="acme:1", url="https://example.com/1", company="Acme", title="ML Intern",
              status=JobStatus.MATCHED, role_family="ai_ml_engineer", match_score=0.9)
    session.add(job)
    session.flush()
    app = tracker.create_application(session, job, p)
    app.resume_file = str(settings.resumes_dir / "ai-ml-engineer.pdf")
    run = ApplyRun(mode="fill", status="running")
    session.add(run)
    session.commit()
    ctx = runner.ApplyContext(session, run, p, {}, settings, None)
    outcome, page = runner.process_application(ctx, browser, app)
    assert outcome == runner.Outcome.SUBMITTED and page is None
    assert app.status == AppStatus.SUBMITTED and app.submit_mode == SubmitMode.AUTO
    assert (settings.data_dir / "screenshots" / f"app-{app.id}-submitted.png").exists()

    # turned off: the same form is filled and left for you
    p.settings.submitting = "never"
    job2 = Job(source="greenhouse", external_id="acme:2", url="https://example.com/2", company="Acme", title="ML Intern 2",
               status=JobStatus.MATCHED, role_family="ai_ml_engineer", match_score=0.9)
    session.add(job2)
    session.flush()
    app2 = tracker.create_application(session, job2, p)
    app2.resume_file = app.resume_file
    session.commit()
    outcome, page = runner.process_application(ctx, browser, app2)
    assert outcome == runner.Outcome.FILLED and app2.status == AppStatus.READY_TO_SUBMIT
    assert page.evaluate("window.clicks") == 0
    assert page.title() == "Acme – ML Intern 2"  # the company first, so each security code goes to its own form
    page.close()


def test_a_form_that_closes_after_submit_counts_as_submitted(browser):
    page = page_with(browser, on_submit='setTimeout(() => { document.getElementById("f").remove(); }, 300);')
    ok, what = autosubmit.submit(page, "greenhouse", wait_seconds=3)
    assert ok and "receipt email" in what
    page.close()


def test_the_picture_challenge_after_submit_is_reported_as_a_captcha(browser):
    show = ('document.body.insertAdjacentHTML("beforeend", \'<iframe title="recaptcha challenge expires in two minutes" '
            'src="https://www.google.com/recaptcha/enterprise/bframe?k=x" style="width:400px;height:500px"></iframe>\');')
    page = page_with(browser, on_submit=show)
    ok, what = autosubmit.submit(page, "greenhouse", wait_seconds=3)
    assert not ok and "CAPTCHA" in what
    page.close()


def test_a_security_code_step_after_submit_is_reported(browser):
    show = ('document.body.insertAdjacentHTML("beforeend", "<p>We sent a security code to your email. Enter the '
            '8-character code below.</p><input id=sc>");')
    page = page_with(browser, on_submit=show)
    ok, what = autosubmit.submit(page, "greenhouse", wait_seconds=3)
    assert not ok and "security code" in what
    page.close()


@pytest.mark.parametrize(("label", "value", "india", "held"), [
    ("Are you legally authorized to work in Hong Kong or currently hold a student visa?", "Yes", False, True),
    ("Are you legally authorized to work in the country where this job is located?", "Yes", False, True),
    ("Are you legally authorized to work in the country where this job is located?", "Yes", True, False),
    ("Are you legally authorized to work in the US?", "Yes", True, True),
    ("Are you able to legally work in Thailand without visa sponsorship?", "Yes", False, True),
    ("Will you now or in the future require sponsorship to be authorized to work in the US?", "Yes", False, False),
    ("Do you require work authorization?", "Yes", False, False),
    ("Are you a permanent US resident?", "Yes", False, True),
    ("Are you a permanent US resident?", "No", False, False),
    ("Can you confirm that you currently reside in the Greater Montreal Area?", "Yes", False, True),
    ("Are you currently based in Bangalore or open to relocate?", "Yes", True, False),
    ("Do you live in Hyderabad?", "Yes", True, False),
    ("Which U.S. State or Canadian Province do you reside in?", "Texas", False, True),
    ("Which U.S. State or Canadian Province do you reside in?", "None", False, False),
    ("Please choose the country in which you are located.", "India - Bangalore Region", True, False),
    ("Are you currently enrolled in a Graduate program in the U.S?", "Yes", False, True),
    ("Are you currently pursuing a Bachelor's or Master's degree?", "Yes", False, False),
    ("What is your current visa status?", "Yes", False, True),
    ("Are you currently enrolled in a degree program?", "Yes", False, False),
])
def test_a_claim_you_cant_make_is_never_sent_for_you(label, value, india, held):
    rows = [dict(ROW), dict(ROW, label=label, value=value, kind="text" if label.startswith("What is") else "combobox")]
    reason = autosubmit.why_not("greenhouse", rows, "/r.pdf", in_india=india)
    assert bool(reason) == held and (not held or label[:30] in reason)
