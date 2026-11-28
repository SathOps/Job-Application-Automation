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
