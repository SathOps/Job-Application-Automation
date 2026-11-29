"""Links in an email (tests, interview booking, meetings): action links first, junk dropped, read-only."""

import inspect
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from app.mail.links import extract_links


def _raw(html: str, text: str = "") -> bytes:
    m = MIMEMultipart("alternative")
    m["Subject"], m["From"], m["Message-ID"] = "Your assessment", "Acme <jobs@acme.com>", "<abc@acme.com>"
    m.attach(MIMEText(text or "see html", "plain"))
    m.attach(MIMEText(html, "html"))
    return m.as_bytes()


def test_test_and_meeting_links_come_first_and_junk_is_dropped():
    html = ('<p>Hi! <a href="https://acme.com/careers">Our careers</a> '
            '<a href="https://www.hackerrank.com/test/abc123/login?b=xyz">Start your assessment</a> '
            '<a href="https://calendly.com/acme/interview">Book your interview</a> '
            '<a href="https://acme.com/unsubscribe?u=1">Unsubscribe</a> '
            '<a href="https://www.linkedin.com/company/acme">LinkedIn</a> '
            '<img src="https://acme.com/o.gif"></p>')
    links = extract_links(_raw(html))
    assert [l["url"] for l in links][:2] == ["https://www.hackerrank.com/test/abc123/login?b=xyz",
                                              "https://calendly.com/acme/interview"]
    assert links[0]["text"] == "Start your assessment" and links[0]["action"]
    assert not any("unsubscribe" in l["url"] or "linkedin.com/company" in l["url"] for l in links)
    assert any(l["url"] == "https://acme.com/careers" and not l["action"] for l in links)


def test_plain_text_links_are_found_too():
    m = MIMEText("Join the interview: https://meet.google.com/abc-defg-hij. Thanks", "plain")
    assert extract_links(m.as_bytes())[0]["url"] == "https://meet.google.com/abc-defg-hij"


def test_gmail_link_opens_that_exact_email(monkeypatch):
    from app.mail import api

    monkeypatch.setattr(api, "gmail_settings", lambda: {"address": "me@example.com"})
    url = api._gmail_url("<abc.123@mail.acme.com>")
    assert url == "https://mail.google.com/mail/u/me%40example.com/#search/rfc822msgid%3Aabc.123%40mail.acme.com"
    assert api._gmail_url(None) is None


def test_reading_one_email_never_changes_the_inbox():
    from app.mail.imap import GmailReader

    src = inspect.getsource(GmailReader.raw_by_message_id)
    assert "readonly=True" in src and "BODY.PEEK" in src
    assert "STORE" not in src and "EXPUNGE" not in src and "COPY" not in src



def test_tracked_links_to_social_pages_are_dropped():
    html = ('<a href="https://et.internshala.com/CL0/https:%2F%2Fwww.linkedin.com%2Fcompany%2Finternshala/1/abc">LinkedIn</a>'
            '<a href="https://et.internshala.com/CL0/https:%2F%2Finternshala.com%2Fstudent%2Finterview%2F123/1/def">Start Now</a>')
    links = extract_links(_raw(html))
    assert [l["text"] for l in links] == ["Start Now"] and links[0]["action"]


def test_overdue_assessments_drop_off_the_inbox(client):
    from datetime import timedelta

    from app.models import EmailRecord, utcnow

    s = client.app_state.session_factory()
    s.add_all([EmailRecord(message_id="<late@x>", received_at=utcnow(), sender="A <a@x.com>", subject="Late test",
                           kind="assessment", due_at=utcnow() - timedelta(hours=2)),
               EmailRecord(message_id="<soon@x>", received_at=utcnow(), sender="B <b@x.com>", subject="Soon test",
                           kind="assessment", due_at=utcnow() + timedelta(hours=5)),
               EmailRecord(message_id="<none@x>", received_at=utcnow(), sender="C <c@x.com>", subject="No date test",
                           kind="assessment")])
    s.commit(); s.close()
    subjects = [e["subject"] for e in client.get("/api/mail/emails").json()]
    assert "Late test" not in subjects and "Soon test" in subjects and "No date test" in subjects
    assert client.get("/api/mail/status").json()["counts"].get("assessment") == 2
