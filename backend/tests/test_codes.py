"""Security codes: read from the inbox only to SHOW you; never saved, never typed into a form."""

from datetime import UTC, datetime, timedelta

from app.mail.codes import company_of, extract_code, recent_codes
from app.mail.imap import Mail


def test_greenhouse_code_is_found():
    body = "Copy and paste this code into the security code field on your application: Yt5BGHqZ\\n\\nThanks"
    assert extract_code(body.replace("\\\\n", "\n")) == "Yt5BGHqZ"
    assert extract_code("Your OTP is: 482913") == "482913"
    assert extract_code("Your verification code\n\n  7KQ29X  \n\nIt expires soon") == "7KQ29X"
    assert extract_code("Thanks for applying! We'll be in touch.") is None


def test_company_comes_from_the_subject():
    assert company_of("Security code for your application to HackerRank Careers") == "HackerRank"
    assert company_of("Security code for your application to Rubrik Job Board") == "Rubrik"
    assert company_of("Security code for your application to Karya") == "Karya"


class FakeReader:
    def __init__(self, mails):
        self.mails = mails

    def search(self, query, limit=30):  # noqa: ARG002
        return self.mails


def test_only_codes_from_the_last_hour_newest_first():
    now = datetime.now(UTC)
    m = lambda subj, body, ago: Mail(message_id=f"<{subj}{ago}>", received_at=now - timedelta(minutes=ago),  # noqa: E731
                                     sender="Greenhouse <no-reply@greenhouse-mail.io>", sender_domain="greenhouse-mail.io",
                                     subject=subj, body=body)
    codes = recent_codes(FakeReader([
        m("Security code for your application to Karya", "paste this into the security code field on your application: AAAA1111", 5),
        m("Security code for your application to Nuro", "paste this into the security code field on your application: BBBB2222", 2),
        m("Security code for your application to Old", "paste this into the security code field on your application: CCCC3333", 300),
        m("Thank you for applying", "no code here", 1),
    ]), now=now)
    assert [(c["company"], c["code"]) for c in codes] == [("Nuro", "BBBB2222"), ("Karya", "AAAA1111")]


def test_codes_are_never_stored_or_typed():
    import inspect

    from app.mail import codes

    src = inspect.getsource(codes)
    assert "session" not in src and ".add(" not in src and "commit" not in src   # nothing saved
    assert ".fill(" not in src and ".type(" not in src                           # nothing typed


def test_each_code_names_the_form_it_is_for(session, profile):
    from app import tracker
    from app.mail.api import label_codes
    from app.models import ApplicationEvent, AppStatus

    t = datetime(2026, 12, 19, 15, 24, 0)
    apps = []
    for i, title in enumerate(["Back-end Intern", "Data Intern", "Full-stack Intern"]):
        job, _ = tracker.upsert_job(session, source="greenhouse", external_id=f"acme:{i}", url=f"https://x.test/{i}", company="Acme", title=title)
        app = tracker.create_application(session, job, profile)
        app.status = AppStatus.READY_TO_SUBMIT
        app.events.append(ApplicationEvent(kind="status", at=t + timedelta(seconds=30 * i + 2), message="Auto-submit stopped: The site emailed you a security code: …"))
        apps.append(app)
    code = lambda name, secs, company="Acme": {"company": company, "code": name, "subject": "",  # noqa: E731
                                               "received_at": (t + timedelta(seconds=secs)).replace(tzinfo=UTC).isoformat()}
    codes = [code("other", 61, "Nuro"), code("c2", 60), code("c1", 30), code("c0", 0)]
    got = lambda cs=codes: [(c["code"], c["title"]) for c in label_codes(session, cs)]  # noqa: E731
    session.flush()
    assert got() == [("other", None), ("c2", "Full-stack Intern"), ("c1", "Data Intern"), ("c0", "Back-end Intern")]
    apps[1].status = AppStatus.SUBMITTED       # sent: its code is no use any more
    apps[0].events.append(ApplicationEvent(kind="status", at=t + timedelta(seconds=122), message="The site emailed you a security code"))
    session.flush()
    assert got([code("new", 120), *codes]) == [("new", "Back-end Intern"), ("other", None), ("c2", "Full-stack Intern")]


def test_a_form_filled_again_closes_its_old_tab():
    import inspect

    from app.apply import runner

    src = inspect.getsource(runner.run_apply)
    assert src.index("open_pages.pop(app.id") < src.index("process_application(ctx, br, app)")
