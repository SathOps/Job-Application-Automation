"""Phase 4: Gmail tracking (read-only) and notifications."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from email.message import EmailMessage

import pytest
from sqlalchemy import select

from app import tracker
from app.mail import sync
from app.mail.classify import Candidate, classify, match
from app.mail.imap import GmailReader, Mail, parse_message
from app.models import AppStatus, ApplicationEvent, EmailRecord, Notification, utcnow
from app.notify import notify


def mail(subject, body="", sender="Acme Recruiting <jobs@acme.com>", mid=None, when=None):
    domain = sender.split("@")[-1].rstrip(">")
    return Mail(message_id=mid or f"<{abs(hash(subject + body))}@x>", received_at=when or utcnow(), sender=sender,
                sender_domain=domain, subject=subject, body=body)


# ----------------------------------------------------------------------------- classify

@pytest.mark.parametrize(("subject", "body", "kind"), [
    ("Thank you for applying to Acme", "We have received your application for AI Intern.", "received"),
    ("Your application was sent to Acme", "", "received"),
    ("Interview invitation – AI Intern", "Please share your availability for a 30 minute call.", "interview"),
    ("Next steps with Acme", "Book a time here: calendly.com/acme/intro", "interview"),
    ("Acme coding challenge", "Please complete the HackerRank assessment within 3 days.", "assessment"),
    ("Your application to Acme", "Unfortunately, we have decided to move forward with other candidates.", "rejected"),
    ("Update on your application", "We regret to inform you that the position has been filled.", "rejected"),
    ("Offer letter – Acme", "We are delighted to extend an offer for the AI Intern role.", "offer"),
    ("10 new jobs for you", "Apply to these jobs: interview-ready roles", "other"),
    ("Job alert: AI Engineer", "Thank you for your interest in our job alerts", "other"),
    ("Lunch on Friday?", "See you there.", "other"),
    ("Interview Invite from Echotalk", "Complete the assessment before the interview.", "interview"),
    ("Workday Inbox - Your Daily Digest", "Unfortunately, one application was not selected.", "other"),
    ("You made the cut! Round 2 is next | HackCellence 2026", "Round 2 assessment", "other"),
    ("Thanks for filling in this form: Round 2", "", "other"),
    # receipts that mention interviews as a possible future step are still receipts
    ("Thank you for applying to GitLab", "We received your application. If you're selected for an interview, "
     "our team will be in touch.", "received"),
    ("Thank you for applying to Acme", "Please book a time here: calendly.com/acme", "interview"),
    ("Cloudflare Recruiting | Application Received - Software Engineer",
     "We have received your application. Of course, we'll keep you posted.", "received"),
    ("Your CV was downloaded", "A recruiter downloaded your CV. See job offers for you.", "other"),
    ("Free course: Python for AI", "Enroll now", "other"),
    ("⏳LIMITED TIME OFFER - $30 off Annual Subscription", "Ace your next interview with Premium.", "other"),
    ("Job | Wintech Services | Video Editor", "Apply now and land your dream job offer today.", "other"),
    ("Offer letter – Acme", "Please find attached your job offer for the AI Intern role.", "offer"),
])
def test_classify(subject, body, kind):
    assert classify(mail(subject, body)) == kind


def test_marketing_senders_are_ignored():
    assert classify(mail("Got a coding challenge for you", "HackerRank test",
                         sender='"HackerEarth" <community_marketing@hackerearth.com>')) == "other"


def test_rejection_beats_received_and_interview_wording():
    m = mail("Your interview with Acme", "Thank you for your application. Unfortunately we will not be moving forward.")
    assert classify(m) == "rejected"


# ----------------------------------------------------------------------------- match

CANDS = [Candidate(1, "Acme Technologies Pvt Ltd", "AI Intern"), Candidate(2, "Globex", "Data Science Intern"),
         Candidate(3, "Initech", "Software Engineer")]


def test_match_by_company_sender_domain():
    app_id, note = match(mail("Thanks for applying", "Hi Alex", sender="Talent <talent@acme.com>"), CANDS)
    assert app_id == 1 and "Acme" in note


def test_match_ats_sender_needs_company_in_subject():
    assert match(mail("Your application to Globex", "Data Science Intern", sender="no-reply@greenhouse.io"), CANDS)[0] == 2
    assert match(mail("Thank you for applying", "Hello", sender="no-reply@greenhouse.io"), CANDS)[0] is None


def test_match_unknown_company_and_ambiguity():
    assert match(mail("Interview", "", sender="hr@umbrella.com"), CANDS)[0] is None
    app_id, note = match(mail("Acme and Globex joint event", "", sender="events@example.org"), CANDS)
    assert app_id is None and "more than one" in note


def test_match_prefers_title_when_several_applications_at_one_company():
    cands = [Candidate(1, "Acme", "Data Analyst Intern", datetime(2026, 1, 1)),
             Candidate(2, "Acme", "Machine Learning Intern", datetime(2026, 1, 2))]
    assert match(mail("Acme: Data Analyst Intern application", "", sender="jobs@acme.com"), cands)[0] == 1
    assert match(mail("Thanks for applying to Acme", "", sender="jobs@acme.com"), cands)[0] == 2  # newest


# ----------------------------------------------------------------------------- sync

def _app(session, profile, company="Acme", n=1, status=None):
    job, _ = tracker.upsert_job(session, source="greenhouse", external_id=f"m{n}", url=f"https://e.com/{n}",
                                company=company, title="AI Intern", role_family="ai_ml_engineer")
    app = tracker.create_application(session, job, profile)
    app.created_at = utcnow() - timedelta(days=3)
    if status:
        tracker.set_status(session, app, status, force=True)
    session.flush()
    return app


@pytest.fixture
def sent(monkeypatch):
    """Capture notifications instead of showing / emailing them."""
    out = []

    def fake(session, channels, key, title, body, *, email=False, later=None, path=None):
        return notify(session, ["mac", "email"], key, title, body, email=email, later=later, path=path,
                      mac=lambda t, b, p=None: out.append(("mac", t)), mailer=lambda t, b, p=None: out.append(("email", t)))

    monkeypatch.setattr(sync, "notify", fake)
    return out


def test_process_moves_forward_and_notifies(session, profile, sent):
    app = _app(session, profile, status=AppStatus.READY_TO_SUBMIT)
    stats = sync.process(session, [mail("Thank you for applying to Acme", "We received your application.")], profile)
    assert app.status == AppStatus.SUBMITTED and stats["updated"] == 1 and sent == []  # no ping for confirmations
    sync.process(session, [mail("Interview with Acme", "Please share your availability.")], profile)
    assert app.status == AppStatus.INTERVIEW
    assert ("mac", "Interview invite from Acme") in sent and ("email", "Interview invite from Acme") in sent
    rec = session.scalar(select(EmailRecord).where(EmailRecord.kind == "interview"))
    assert rec.application_id == app.id and rec.applied


def test_old_confirmation_never_undoes_interview(session, profile, sent):
    app = _app(session, profile, status=AppStatus.INTERVIEW)
    sync.process(session, [mail("Thank you for applying to Acme", "We received your application.")], profile)
    assert app.status == AppStatus.INTERVIEW


def test_offer_skips_ahead_and_records_submission(session, profile, sent):
    app = _app(session, profile, status=AppStatus.READY_TO_SUBMIT)
    sync.process(session, [mail("Offer letter from Acme", "We are pleased to extend an offer.")], profile)
    assert app.status == AppStatus.OFFER and app.submitted_at is not None
    assert ("email", "🎉 Offer from Acme") in sent


def test_rejection_gets_mac_ping_but_no_email(session, profile, sent):
    app = _app(session, profile, status=AppStatus.SUBMITTED)
    sync.process(session, [mail("Your application to Acme", "Unfortunately we will not be moving forward.")], profile)
    assert app.status == AppStatus.REJECTED
    assert [c for c, _ in sent] == ["mac"]


def test_email_older_than_application_is_about_an_earlier_one(session, profile, sent):
    app = _app(session, profile, status=AppStatus.SUBMITTED)
    old = mail("Interview with Acme", "Share your availability", when=utcnow() - timedelta(days=30))
    sync.process(session, [old], profile)
    assert app.status == AppStatus.SUBMITTED  # the newer application is left alone
    rec = session.scalar(select(EmailRecord))
    assert rec.application_id != app.id and rec.match_note == sync.ADDED_NOTE
    assert rec.application.status == AppStatus.INTERVIEW and rec.application.job.source == "email"


def test_same_email_processed_once(session, profile, sent):
    _app(session, profile, status=AppStatus.SUBMITTED)
    m = mail("Interview with Acme", "Share your availability", mid="<same@x>")
    sync.process(session, [m], profile)
    sync.process(session, [m], profile)
    assert len(session.scalars(select(EmailRecord)).all()) == 1
    assert len([s for s in sent if s[0] == "mac"]) == 1


def test_old_emails_are_recorded_without_notifying(session, profile, sent):
    app = _app(session, profile, status=AppStatus.SUBMITTED)
    app.created_at = utcnow() - timedelta(days=40)
    old = mail("Interview with Acme", "Share your availability", when=utcnow() - timedelta(days=10))
    sync.process(session, [old], profile)
    assert app.status == AppStatus.INTERVIEW and sent == []  # status still updated, but no ping for old news


def test_check_inbox_notifies_after_saving(session, profile, sent):
    _app(session, profile, status=AppStatus.SUBMITTED)
    from email.utils import format_datetime
    from datetime import UTC
    now = format_datetime(datetime.now(UTC))
    fake = FakeImap({b"1": _raw("Interview with Acme", "Share your availability", "<n@x>", date=now)})
    sync.check_inbox(session, profile, reader=GmailReader("me", "pw", imap_factory=lambda: fake))
    assert session.scalar(select(Notification)).key == "email:<n@x>"
    assert ("mac", "Interview invite from Acme") in sent


def test_email_from_unknown_company_adds_the_application(session, profile, sent):
    stats = sync.process(session, [mail("Interview invitation", "Your availability please", sender="hr@umbrella.com")],
                         profile)
    assert stats["added"] == 1 and stats["unmatched"] == 0
    app = session.scalar(select(EmailRecord)).application
    assert app.job.company == "Umbrella" and app.status == AppStatus.INTERVIEW
    # the next email from them goes to the same application instead of adding another
    sync.process(session, [mail("Offer letter", "We are pleased to extend an offer.", sender="hr@umbrella.com")], profile)
    assert app.status == AppStatus.OFFER
    assert len({r.application_id for r in session.scalars(select(EmailRecord))}) == 1


def test_email_that_doesnt_say_the_company_is_kept_for_you(session, profile, sent):
    stats = sync.process(session, [mail("Interview invitation", "Your availability please",
                                        sender="Jane <jane.recruits@gmail.com>")], profile)
    assert stats["unmatched"] == 1
    assert session.scalar(select(EmailRecord)).application_id is None


def test_outside_applications_from_real_emails(session, profile, sent):
    when = utcnow() - timedelta(days=40)
    mails = [
        mail("We have received your application", "Hi, Thanks for applying for the Agentic AI Engineer role at FlytBase.",
             sender="FlytBase Careers <hello@flytbase.com>", when=when),
        mail("Visa - Application Update", "Thank you for your application.", sender="Visa People Team <visa@myworkday.com>",
             when=when + timedelta(days=1)),
        mail("Application Update: Software Engineering INTERN, 200041085",
             "Thank you for applying for the position of Software Engineering INTERN, 200041085. Unfortunately…",
             sender="Microsoft Careers <DoNotReply@email.careers.microsoft.com>", when=when + timedelta(days=2)),
    ]
    sync.process(session, mails, profile)
    got = {r.application.job.company: (r.application.job.title, r.application.status)
           for r in session.scalars(select(EmailRecord))}
    assert got == {"FlytBase": ("Agentic AI Engineer", AppStatus.SUBMITTED),
                   "Visa": (sync_title(), AppStatus.SUBMITTED),
                   "Microsoft": ("Software Engineering INTERN", AppStatus.REJECTED)}


def sync_title():
    from app.mail.classify import NO_TITLE
    return NO_TITLE


def test_same_email_twice_is_a_duplicate(session, profile, sent):
    a = mail("Your internship application has been shortlisted", "Congratulations on progressing to the next stage. We'd like to invite you to an interview.",
             sender="Sapphire IQ <admin@sapphireiq.in>", mid="<a@x>", when=utcnow() - timedelta(hours=9))
    b = mail(a.subject, a.body, sender=a.sender, mid="<b@x>", when=utcnow())
    sync.process(session, [a, b], profile)
    first, second = session.scalars(select(EmailRecord).order_by(EmailRecord.received_at)).all()
    assert first.application.job.company == "Sapphire IQ" and first.application.status == AppStatus.INTERVIEW
    assert second.ignored and second.application_id == first.application_id
    assert len([t for c, t in sent if c == "mac"]) == 1  # one ping, not two


def test_waiting_emails_are_resolved_later(session, profile, sent):
    session.add_all([
        EmailRecord(message_id="<w1>", received_at=utcnow() - timedelta(days=50), sender="Visa People Team <visa@myworkday.com>",
                    subject="Visa - Application Update", kind="received",
                    snippet="#outlook a { padding:0; } body { margin:0;padding:0; } table, td { border-collapse:collapse; } @imp"),
        EmailRecord(message_id="<w2>", received_at=utcnow() - timedelta(days=10), sender="Visa People Team <visa@myworkday.com>",
                    subject="Visa - Application Update", kind="rejected", snippet=""),
        EmailRecord(message_id="<w3>", received_at=utcnow(), sender="someone@gmail.com", subject="Interview", kind="interview",
                    snippet=""),
    ])
    session.flush()
    newer = _app(session, profile, status=AppStatus.QUEUED)
    newer.job.company = "Visa Inc."  # queued today: not what the old emails are about
    assert sync.resolve_waiting(session) == 2
    w1, w2, w3 = session.scalars(select(EmailRecord).order_by(EmailRecord.received_at)).all()
    assert w1.application_id == w2.application_id != newer.id
    assert w2.application.status == AppStatus.REJECTED and newer.status == AppStatus.QUEUED
    assert "{" not in w1.snippet and w3.application_id is None


def test_html_emails_skip_stylesheets():
    from app.sources import html_to_text, strip_css
    html = "<html><head><style>#outlook a { padding:0; } p { margin:0; }</style></head><body><p>Hi Alex</p></body></html>"
    assert html_to_text(html) == "Hi Alex"
    assert strip_css("Thanks for applying {to} us") == "Thanks for applying {to} us"  # ordinary text is left alone


def test_domains_match_on_dot_boundaries():
    from app.mail.classify import on_domain
    assert on_domain("visa.myworkday.com", ("myworkday.com",)) and not on_domain("acme.com", ("me.com",))


def test_job_alerts_are_ignored(session, profile, sent):
    _app(session, profile)
    stats = sync.process(session, [mail("Jobs for you at Acme", "Recommended jobs", sender="jobs@linkedin.com")], profile)
    assert stats["job_emails"] == 0 and sent == []


# ----------------------------------------------------------------------------- notify

def test_notify_sends_once_per_key_and_respects_channels(session):
    calls = []
    kw = dict(mac=lambda t, b: calls.append("mac"), mailer=lambda t, b: calls.append("email"))
    assert notify(session, ["mac", "email"], "k1", "T", "B", email=True, **kw)
    assert not notify(session, ["mac", "email"], "k1", "T", "B", email=True, **kw)
    assert notify(session, ["mac", "email"], "k2", "T", "B", **kw)          # email=False: mac only
    assert notify(session, ["email"], "k3", "T", "B", **kw) is False        # nothing to send on
    assert calls == ["mac", "email", "mac"]


def test_notify_records_errors_without_raising(session):
    def boom(t, b):
        raise OSError("smtp down")
    assert notify(session, ["email"], "k", "T", "B", email=True, mailer=boom)
    assert "smtp down" in session.scalar(select(Notification)).error


# ----------------------------------------------------------------------------- IMAP (read-only)

def _raw(subject, body, mid, date="Tue, 24 Nov 2026 10:00:00 +0530"):
    m = EmailMessage()
    m["From"] = "Acme Talent <talent@acme.com>"
    m["Subject"] = subject
    m["Message-ID"] = mid
    m["Date"] = date
    m.set_content(body)
    return m.as_bytes()


class FakeImap:
    def __init__(self, messages):
        self.messages = messages  # uid -> raw
        self.calls = []
        self.literal = None

    def login(self, user, pw):
        self.calls.append(("login", user))

    def select(self, box, readonly=False):
        self.calls.append(("select", box, readonly))
        return "OK", [b"2"]

    def uid(self, cmd, *args):
        lit, self.literal = self.literal, None
        self.calls.append(("uid", cmd, *args, *([lit.decode()] if lit else [])))
        if cmd == "SEARCH":
            return "OK", [b" ".join(self.messages)]
        uid, what = args
        raw = self.messages[uid]
        if "HEADER.FIELDS" in what:
            mid = parse_message(raw).message_id.encode()
            return "OK", [(b"hdr", b"Message-ID: " + mid + b"\r\n")]
        return "OK", [(b"body", raw)]

    def store(self, *a):  # pragma: no cover - must never be called
        raise AssertionError("the inbox must never be modified")

    def logout(self):
        self.calls.append(("logout",))


def test_gmail_reader_is_read_only_and_skips_known():
    fake = FakeImap({b"1": _raw("Thanks for applying", "Received", "<a@x>"), b"2": _raw("Interview", "Hi", "<b@x>")})
    mails = GmailReader("me@gmail.com", "pw", imap_factory=lambda: fake).fetch(30, {"<a@x>"})
    assert [m.message_id for m in mails] == ["<b@x>"]
    m = mails[0]
    assert m.sender_domain == "acme.com" and m.received_at == datetime(2026, 11, 24, 4, 30)
    assert ("select", "INBOX", True) in fake.calls
    fetches = [c[3] for c in fake.calls if c[:2] == ("uid", "FETCH")]
    assert fetches and all("PEEK" in f for f in fetches)
    search = next(c for c in fake.calls if c[:2] == ("uid", "SEARCH"))
    assert search[2] == "X-GM-RAW" and "newer_than:30d" in search[3]
    assert fake.calls[-1] == ("logout",)


def test_check_inbox_end_to_end(session, profile, sent):
    app = _app(session, profile, status=AppStatus.SUBMITTED)
    from datetime import datetime, timezone
    from email.utils import format_datetime
    today = format_datetime(datetime.now(timezone.utc))  # emails from before the application are ignored
    fake = FakeImap({b"1": _raw("Acme coding challenge", "Please complete the HackerRank test.", "<c@x>", today)})
    stats = sync.check_inbox(session, profile, reader=GmailReader("me", "pw", imap_factory=lambda: fake))
    assert app.status == AppStatus.SUBMITTED  # a test is a task for you, not an interview
    events = session.scalars(select(ApplicationEvent).where(ApplicationEvent.application_id == app.id)).all()
    assert any("Assessment" in (e.message or "") and "deadline" in (e.message or "") for e in events)


def test_mail_module_never_writes_to_the_inbox():
    from pathlib import Path
    src = (Path(sync.__file__).parent / "imap.py").read_text()
    for forbidden in ("STORE", ".store(", "EXPUNGE", ".expunge(", ".append(\"", "COPY", "MOVE", "\\\\Seen"):
        assert forbidden not in src
    assert "readonly=True" in src


# ----------------------------------------------------------------------------- API

def test_mail_api_status_link_ignore(client, settings, monkeypatch):
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "")
    st = client.get("/api/mail/status").json()
    assert st["configured"] is False and st["unmatched"] == 0
    assert client.post("/api/mail/check").status_code == 409

    factory = client.app_state.session_factory
    with factory() as s:
        from app.profile import load_profile
        prof = load_profile(settings.profile_path)
        app = _app(s, prof, status=AppStatus.SUBMITTED)
        s.add_all([EmailRecord(message_id="<u1>", received_at=utcnow(), sender="hr@x.com", subject="Interview",
                               snippet="", kind="interview"),
                   EmailRecord(message_id="<u2>", received_at=utcnow(), sender="hr@y.com", subject="Thanks",
                               snippet="", kind="received")])
        s.commit()
        app_id = app.id
    assert client.get("/api/mail/status").json()["unmatched"] == 2
    emails = client.get("/api/mail/emails?unmatched=true").json()
    by_subject = {e["subject"]: e for e in emails}
    r = client.post(f"/api/mail/emails/{by_subject['Interview']['id']}/link", json={"application_id": app_id}).json()
    assert r["applied"] and r["application"]["status"] == "interview"
    client.post(f"/api/mail/emails/{by_subject['Thanks']['id']}/ignore")
    assert client.get("/api/mail/status").json()["unmatched"] == 0
    assert client.get(f"/api/applications/{app_id}").json()["status"] == "interview"


def test_not_mine_removes_an_application_added_from_email(client, monkeypatch):
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "")
    factory = client.app_state.session_factory
    with factory() as s:
        from app.profile import Profile  # noqa: F401
        sync.process(s, [mail("Interview invitation", "Your availability please", sender="hr@umbrella.com",
                              when=utcnow() - timedelta(days=5))], type("P", (), {"settings": type("S", (), {"notifications": []})()})())
        s.commit()
    [e] = client.get("/api/mail/emails").json()
    assert e["application"]["added_from_email"] and e["application"]["company"] == "Umbrella"
    assert client.get("/api/mail/status").json()["counts"] == {"interview": 1}
    r = client.post(f"/api/mail/emails/{e['id']}/ignore").json()
    assert r["ignored"] and r["application"] is None
    assert client.get("/api/applications").json()["total"] == 0
    assert client.get("/api/mail/status").json()["counts"] == {}


def test_sender_you_dismissed_before_is_dismissed_again(session, profile, sent):
    sender = "Sapphire IQ <admin@sapphireiq.in>"
    session.add(EmailRecord(message_id="<old>", received_at=utcnow() - timedelta(days=60), sender=sender,
                            subject="Orientation session", kind="interview", snippet="", ignored=True))
    session.flush()
    stats = sync.process(session, [mail("Your internship application has been shortlisted",
                                               "next stage: invitation to an interview", sender=sender)],
                         profile)
    rec = session.scalar(select(EmailRecord).where(EmailRecord.message_id != "<old>"))
    assert rec.ignored and rec.match_note == sync.DISMISSED_NOTE and rec.application_id is None
    assert stats["added"] == 0 and sent == []


ISHALA = "Internshala <student@internshala.com>"


@pytest.mark.parametrize(("subject", "body", "sender", "kind"), [
    ("Interview Invite from Innoknowvex for Artificial Intelligence (AI) Internship",
     "Record a 10 min interview before the deadline.", ISHALA, "assessment"),
    ("Deadline Approaching! Interview Invite from Innoknowvex", "Complete your 10-minute video interview.", ISHALA,
     "assessment"),
    ("Interview Invite from Acme", "Join the interview on Google Meet at 4 PM.", ISHALA, "interview"),
    ("Next steps for your application", "Please complete a 15-minute AI interview within 3 days.",
     "Acme Recruiting <jobs@acme.com>", "assessment"),
    ("Shortlisted for Generative AI Mentor Internship | Book Your Interview Slot",
     "Thank you for applying. Book your interview slot here.", "Examate <team@examate.in>", "interview"),
    ("Application to ShortLoop successfully submitted",
     "If the team is interested they will reach out to set up an interview.", "Wellfound <team@hi.wellfound.com>",
     "received"),
])
def test_ai_interviews_are_assessments(subject, body, sender, kind):
    assert classify(mail(subject, body, sender=sender)) == kind


@pytest.mark.parametrize(("subject", "body", "kind"), [
    ("Your application at Acme", "Thanks for applying! If there's a fit, we'll reach out to schedule an interview.", "received"),
    ("Update from Acme", "Your application was received. We'd like to invite you to an interview next week.", "interview"),
    ("Next steps at Acme", "We'd like to set up an interview with our team.", "interview"),
])
def test_interview_mentioned_only_in_passing(subject, body, kind):
    assert classify(mail(subject, body)) == kind


def test_pay_to_register_shortlists_are_not_interviews():
    m = mail("Alex Rao - Your internship application has been shortlisted",
             "Congratulations! To confirm, pay the registration fee of Rs. 1499 and register to reserve your seat.",
             sender="Sapphire IQ <admin@sapphireiq.in>")
    assert classify(m) == "other"


def test_shortlisted_without_an_interview_is_a_status_update():
    m = mail("Alex Rao - Your internship application has been shortlisted",
             "Complete your registration here: https://example.com/register", sender="Sapphire IQ <admin@sapphireiq.in>")
    assert classify(m) == "received"
    assert classify(mail("You've been shortlisted!", "Book your interview slot: https://calendly.com/acme")) == "interview"


# ----------------------------------------------------------------------------- marking receipts as read

class MarkingImap(FakeImap):
    """Like FakeImap, plus Message-ID search and STORE, recording every change asked of the mailbox."""

    def __init__(self, messages):
        super().__init__(messages)
        self.stored = []

    def uid(self, cmd, *args):
        if cmd == "SEARCH" and args[:2] == ("HEADER", "Message-ID"):
            want = args[2].strip('"')
            hits = [u for u, raw in self.messages.items() if parse_message(raw).message_id == want]
            return "OK", [b" ".join(hits)]
        if cmd == "STORE":
            self.stored.append(args)
            return "OK", [b""]
        return super().uid(cmd, *args)


def test_only_receipts_are_marked_read(session, profile, sent):
    from datetime import timezone
    from email.utils import format_datetime
    now = format_datetime(datetime.now(timezone.utc))
    fake = MarkingImap({b"1": _raw("Thank you for applying to Acme", "We received your application.", "<r@x>", now),
                        b"2": _raw("Interview invite", "We'd like to invite you to an interview.", "<i@x>", now)})
    stats = sync.check_inbox(session, profile, reader=GmailReader("me", "pw", imap_factory=lambda: fake))
    assert stats["marked_read"] == 1
    assert fake.stored == [(b"1", "+FLAGS", r"(\Seen)")]  # the receipt only; the interview stays unread


def test_mark_read_can_only_add_the_read_flag():
    from pathlib import Path

    from app.mail.markread import mark_read
    src = re.sub(r'""".*?"""', "", (Path(sync.__file__).parent / "markread.py").read_text(), flags=re.S)
    for forbidden in ("EXPUNGE", "MOVE", "COPY", "-FLAGS", "Deleted", "X-GM-LABELS", "APPEND", ".store(", "Flagged"):
        assert forbidden not in src
    assert src.count('"STORE"') == 1 and r'"+FLAGS", r"(\Seen)"' in src
    fake = MarkingImap({b"7": _raw("Thanks for applying", "x", "<a@x>")})
    assert mark_read("me", "pw", ["<a@x>", 'bad" id', "<missing@x>"], imap_factory=lambda: fake) == 1
    assert fake.stored == [(b"7", "+FLAGS", r"(\Seen)")]


@pytest.mark.parametrize(("subject", "body", "sender", "kind"), [
    ("Your CV was downloaded", "Congratulations! A recruiter selected your profile. Explore the job offer here.",
     "foundit <opportunities@foundit.in>", "other"),
    ("Alex Rao Kumar, explore new opportunities based on your profile", "Congratulations, you've been selected "
     "for exclusive offers", "Monster <jobmessenger@monsterindia.com>", "other"),
    ("Application for Junior AI Engineer received, Thank you!", "We will review it.", "Acme <no-reply@acme.com>",
     "received"),
    ("Update on your application", "We're pleased to offer you the AI Engineer Intern role.", "Acme <hr@acme.com>",
     "offer"),
    ("Offer letter - AI Engineer Intern", "Please find attached.", "Acme <hr@acme.com>", "offer"),
])
def test_offers_need_an_application_subject(subject, body, sender, kind):
    assert classify(mail(subject, body, sender=sender)) == kind



@pytest.mark.parametrize(("sender", "subject", "body"), [
    ("Unstop <noreply@unstop.news>", "Applied for internship? Here's your preparation kit.",
     "Ace your interview with these tips. Practice interview questions now."),
    ("Unstop <noreply@emails.unstop.com>", "Here's your preparation kit", "Crack your next interview."),
    ("Careers <hello@news.example.com>", "Interview tips for freshers", "Read how to ace your interview."),
    ("Team <team@acme.com>", "How to crack your coding interview", "Our masterclass on interviews starts Monday."),
])
def test_interview_promotions_are_not_invites(sender, subject, body):
    assert classify(mail(subject, body, sender=sender)) == "other"


def test_a_real_invite_still_counts_from_a_job_site():
    m = mail("Interview invite from Unstop", "Your interview is scheduled for 3 PM tomorrow. Interview link: https://meet.example",
             sender="Unstop <noreply@emails.unstop.com>")
    assert classify(m) == "interview"



def test_a_security_code_email_is_not_a_test_or_a_submission():
    m = mail("Security code for your application to HackerRank Careers",
             "Copy and paste this code into the security code field on your application: X1Y2Z3",
             sender="Greenhouse <no-reply@us.greenhouse-mail.io>")
    assert classify(m) == "other"



def test_a_receipt_explaining_a_possible_no_is_not_a_rejection():
    m = mail("Exciting News: We have received your Application || AI Researcher Intern ||",
             "Thank you for applying. Our team will review your profile. If we are unable to proceed with your "
             "application, we will let you know by email.", sender="HackerRank Careers <careers@hackerrank.com>")
    assert classify(m) == "received"
    no = mail("Update on your application", "Unfortunately we are unable to proceed with your application.")
    assert classify(no) == "rejected"



def test_a_receipt_from_a_test_platform_company_is_a_receipt():
    m = mail("Exciting News: We have received your Application || AI Researcher Intern || HackerRank",
             "Thanks for applying. If shortlisted, our team will reach out.", sender="HackerRank <careers@hackerrank.com>")
    assert classify(m) == "received"
    t = mail("Your HackerRank test for the SDE Intern role", "Please complete the coding test within 48 hours.")
    assert classify(t) == "assessment"



def test_notification_opens_the_page_it_is_about(monkeypatch):
    import app.notify as n

    calls = []
    monkeypatch.setattr(n, "_notifier", lambda: "/opt/homebrew/bin/terminal-notifier")
    monkeypatch.setattr(n.sys, "platform", "darwin")
    monkeypatch.setattr(n.subprocess, "run", lambda args, **k: calls.append(args))
    n.mac_notify("Interview invite from Acme", "Subject", "/inbox?kind=interview")
    assert calls and calls[0][0].endswith("terminal-notifier")
    assert calls[0][calls[0].index("-open") + 1] == "http://127.0.0.1:8000/inbox?kind=interview"


def test_a_registration_confirmation_is_a_receipt_not_a_test():
    m = mail("Your registration for Ensemble Global's 2027 Internship Programme is confirmed",
             "You'll receive the online assessment link and test schedule soon.", sender="MyCareernet <alerts@mycareernet.co>")
    assert classify(m) == "received"


def test_two_applications_at_one_company_each_get_their_own_receipt(session, profile, sent):
    """Enterpret, Pinterest and Tower Research, 2026-12-19: both receipts went to one application."""
    now = utcnow()
    old, one, two = (_app(session, profile, n=n, status=s) for n, s in
                     ((1, AppStatus.SUBMITTED), (2, AppStatus.READY_TO_SUBMIT), (3, AppStatus.READY_TO_SUBMIT)))
    one.job.title, two.job.title = "Machine Learning Intern", "Backend Intern"
    one.filled_at, two.filled_at = now - timedelta(minutes=10), now - timedelta(minutes=5)
    session.flush()
    first = mail("Thank you for applying to Acme", "We got it.", mid="<r1@x>", when=now - timedelta(minutes=7))
    sync.process(session, [first], profile)
    assert (one.status, two.status) == (AppStatus.SUBMITTED, AppStatus.READY_TO_SUBMIT)
    again = mail(first.subject, first.body, mid="<r2@x>", when=now - timedelta(minutes=2))
    sync.process(session, [again], profile)
    assert two.status == AppStatus.SUBMITTED
    third = mail(first.subject, first.body, mid="<r3@x>", when=now)  # nothing left waiting: the same email twice
    sync.process(session, [third], profile)
    assert session.scalars(select(EmailRecord).order_by(EmailRecord.received_at.desc())).first().ignored


def test_two_receipts_a_minute_apart_go_to_the_jobs_they_name(session, profile, sent):
    """Astranis, 2026-12-19: both forms were filled before the first receipt, so the second looked like a repeat."""
    now = utcnow()
    one, two = (_app(session, profile, n=n, status=AppStatus.READY_TO_SUBMIT) for n in (1, 2))
    one.job.title, two.job.title = "Backend Intern", "Enterprise Systems Intern"
    one.filled_at, two.filled_at = now - timedelta(minutes=10), now - timedelta(minutes=9)
    session.flush()
    first = mail("Acme: Thank you for applying", "Thanks for the Backend Intern form.", mid="<r1@x>",
                 when=now - timedelta(minutes=3))
    repeat = mail(first.subject, first.body, mid="<r2@x>", when=now - timedelta(minutes=2))
    second = mail(first.subject, "Thanks for the Enterprise Systems Intern form.", mid="<r3@x>", when=now)
    sync.process(session, [first, repeat], profile)
    assert (one.status, two.status) == (AppStatus.SUBMITTED, AppStatus.READY_TO_SUBMIT)  # a true repeat changes nothing
    sync.process(session, [second], profile)
    assert two.status == AppStatus.SUBMITTED


@pytest.mark.parametrize(("subject", "body", "kind"), [
    ("Acme Employment Application - thanks!", "We will review it.", "received"),
    ("Your application to Acme", "Thank you for your interest. We are reviewing it and will be in touch.", "received"),
    ("Your application to Acme", "Thank you. After review we will be in touch. Unfortunately, we have decided to move "
     "forward with other candidates.", "rejected"),
    ("Finish your application to Acme", "Thank you. We review every form and will be in touch.", "other"),
    ("Security code for your application to Acme", "Thank you. We will review it and be in touch.", "other"),
    ("Final step to complete your job application", "Thank you. We will review it and be in touch.", "other"),
    ("Your application window is closing soon", "Thank you. We review every form and will be in touch.", "other"),
    ("Third-party OAuth application added", "Thank you for using Acme.", "other"),
])
def test_receipts_that_never_say_received(subject, body, kind):
    assert classify(mail(subject, body)) == kind


def test_a_receipt_goes_to_the_job_it_names():
    cands = [Candidate(1, "Acme", "Software Engineering Intern 2027 (Zurich)", datetime(2026, 1, 1)),
             Candidate(2, "Acme", "Software Engineer Intern, AI Enablement (USA)", datetime(2026, 1, 2))]
    m = mail("Your application for Software Engineering Intern 2027 (Zurich) at Acme", "", sender="jobs@acme.com")
    assert match(m, cands)[0] == 1 and match(m, cands[::-1])[0] == 1


def test_inbox_checked_sooner_while_the_extension_fills(client, monkeypatch):
    from datetime import timedelta

    from app.mail.watcher import MailWatcher
    from app.models import AppSetting, utcnow

    w = MailWatcher(client.app_state.session_factory, client.app_state.settings)
    monkeypatch.setattr(w, "_minutes", lambda: 30.0)
    assert not w._due(5) and not w._due(29) and w._due(30)
    for ago, soon in ((2, True), (40, False)):
        with w.factory() as s:
            s.merge(AppSetting(key="extension_last_seen", value=(utcnow() - timedelta(minutes=ago)).isoformat()))
            s.commit()
        assert w._due(5) is soon and not w._due(4)
