"""Assessment deadlines read from the email."""

from datetime import datetime

import pytest

from app.mail.deadline import find_deadline

RECEIVED = datetime(2026, 11, 26, 6, 30)  # 26 Nov 2026, 12:00 IST


@pytest.mark.parametrize(("text", "due"), [
    ("Please complete the AI interview within 48 hours.", datetime(2026, 11, 28, 6, 30)),
    ("Complete the assessment within 3 days of receiving this email.", datetime(2026, 11, 29, 6, 30)),
    ("Deadline: 30 Nov 2026, 11:59 PM IST", datetime(2026, 11, 30, 18, 29)),
    ("Please submit by November 30, 2026 at 5:00 PM PST.", datetime(2026, 12, 1, 1, 0)),
    ("The test link is valid till 29/11/2026", datetime(2026, 11, 29, 18, 29)),
    ("Last date to attempt: 2026-11-28 23:00", datetime(2026, 11, 28, 17, 30)),
    ("Complete it before 2nd Dec.", datetime(2026, 12, 2, 18, 29)),
])
def test_deadlines(text, due):
    assert find_deadline(text, RECEIVED) == due


def test_no_deadline_and_the_earliest_wins():
    assert find_deadline("Thanks for applying! We'll be in touch.", RECEIVED) is None
    assert find_deadline("Finish within 24 hours (no later than 30 Nov 2026).", RECEIVED) == datetime(2026, 11, 27, 6, 30)
