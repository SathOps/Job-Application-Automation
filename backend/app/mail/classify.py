"""Works out what a job email means and which application it's about. Rules only: no email content goes to an AI."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.mail.imap import Mail


def _rx(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


NOT_ABOUT_YOU = _rx(r"job alert", r"jobs? (you may be interested|for you|matching your|recommended)", r"recommended jobs",
                    r"new jobs? (posted|in|near|for)", r"people you may know", r"newsletter", r"weekly digest",
                    r"is hiring\b.{0,40}(see|view) jobs", r"\d+\+? new (jobs|opportunities)", r"apply to these jobs",
                    r"profile (was )?viewed", r"who viewed your profile", r"webinar", r"\b(free|online|new|our|this|paid) courses?\b",
                    r"\bcourses? (on|in|for|starts?)\b", r"% off", r"your (cv|resume) (was|has been) (downloaded|viewed)",
                    r"recruiters? (have |has )?(viewed|downloaded) your",
                    r"limited[- ]time offer", r"[$₹€£]\s?\d+ off\b", r"(annual|monthly|yearly) (subscription|plan)",
                    r"daily digest", r"hackathon", r"hackcellence", r"got something (fun|for you)", r"don['’]t miss",
                    r"thanks for filling (in|out) this form", r"tech stack selection", r"campus ambassador")
MARKETING_SENDER = re.compile(r"^(community_?marketing|marketing|newsletter|news|promo(tions)?|events?|offers?|opportunities|deals)@", re.I)
# newsletter / marketing domains ("noreply@unstop.news" sent an interview "preparation kit", 2026-11-28)
MARKETING_DOMAIN = re.compile(r"@([a-z0-9-]+\.)*([a-z0-9-]+\.news|(news|newsletter|newsletters|mailer|marketing|promo|"
                              r"promotions|campaign|campaigns|digest|updates)\.[a-z0-9.-]+)$", re.I)
VERIFY_CODE = re.compile(r"security code|verification code|verify your (email|application)|one[- ]time (password|code|pin)|"
                         r"\botp\b|confirm your email|email verification", re.I)
# promotions about interviews, not interviews: prep kits, tips, guides, mock tests, masterclasses
PROMO = re.compile(r"preparation kit|prep kit|interview (tips|prep(aration)?|guide|questions|hacks|tricks)|"
                   r"how to (crack|ace|prepare|clear)|crack (your|the|any) |cheat ?sheet|masterclass|bootcamp|"
                   r"mock (test|interview)s?\b.{0,40}(free|join|register|practice)|ebook|e-book|free (guide|kit|resources)|"
                   r"here'?s your (prep|preparation|guide|kit)|applied for (an? )?(internship|job)s?\?", re.I)
OFFER = _rx(r"(pleased|happy|delighted|excited) to (extend|offer|make you)", r"offer letter", r"letter of (offer|intent)",
            r"(your|our|this|the) job offer\b(?!s)", r"offer of (employment|internship)", r"we('d| would) like to offer", r"extend(ing)? (you )?an offer",
            r"congratulations.{0,120}\b(selected|offer)\b")
REJECTED = _rx(r"unfortunately", r"regret to inform", r"not (be )?moving forward", r"(decided|chosen) (not )?to (move|proceed) "
               r"(forward )?with (other|another)", r"other candidates", r"not (been )?selected", r"will not be (moving|proceeding)",
               r"position has (now )?been filled", r"decided to pursue other", r"not a (fit|match) (for|at)",
               r"unable to (offer|proceed|move)", r"won't be (moving|proceeding)", r"no longer (under consideration|being considered)")
ASSESSMENT = _rx(r"\bassessment\b", r"coding (challenge|test|round|assignment)", r"online test", r"take[- ]home",
                 r"hackerrank", r"hackerearth", r"codility", r"codesignal", r"mettl", r"aptitude test",
                 r"technical (test|assignment)")
INTERVIEW = _rx(r"\binterview", r"schedule (a|your|the) (call|chat|conversation|time|meeting|round)", r"(phone|video|intro) (screen|call)",
                r"calendly\.com", r"book a (time|slot)", r"shortlisted", r"next round", r"meet (with )?(our|the) (team|hiring)",
                r"share your availability", r"your availability for")
RECEIVED = _rx(r"thank(s| you) for (applying|your application|your interest in)", r"application (has been |was )?(received|submitted|sent)",
               r"we('ve| have) received your application", r"received your application", r"your application (to|for) .{0,80} (has been|was) (received|sent|submitted)",
               r"application was sent to", r"successfully applied", r"applied successfully",
               r"application (to|for) .{1,80}?(was |has been |is )?(successfully )?(submitted|sent|received)\b")
# receipts that never say "received": "Employment Application - thanks!", or "thank you … we're reviewing … in touch"
THANKS_SUBJECT = re.compile(r"\bapplication\b\W{1,5}(many )?thank(s| you)\b", re.I)
UNFINISHED = re.compile(r"\b(finish|complete|continue|resume|incomplete|unfinished|final step|closing soon)\b", re.I)
REVIEWING = (re.compile(r"\bthank(s| you)\b", re.I), re.compile(r"\breview(ing)?\b", re.I),
             re.compile(r"\bin touch\b", re.I))
# "You're shortlisted, now pay to register": pay-to-join schemes, never a real interview or offer
PAY_TO_PROCEED = _rx(r"(registration|enrol?ment|processing|training|onboarding|security|confirmation|program(me)?) "
                     r"(fee|charges?|amount|cost)", r"pay (a |the |an )?(nominal |one[- ]time |small )?(fee|amount|charges?)",
                     r"(fee|amount|charges?) of (rs\.?|inr|₹)\s?\d", r"(rs\.?|inr|₹)\s?[\d,]+.{0,60}\b(regist|enrol|confirm|seat)",
                     r"\b(regist|enrol|confirm|book|reserve)\w* your seat")
# an offer needs the subject to be about you and an application, so "Your CV was downloaded… congratulations"
# notices from job boards can never become offers
APP_CONTEXT = _rx(r"applica", r"\bapplied\b", r"candida", r"\boffer\b", r"congratulations", r"\bselect(ed|ion)\b",
                  r"onboarding", r"joining", r"welcome (to|aboard)", r"internship", r"\bposition\b", r"\brole\b",
                  r"next steps", r"\bupdate\b")
# AI / recorded one-way interviews (Internshala's "10-min AI interview"): a timed task you do on your own,
# so they're assessments (urgent, with a deadline), not interviews with a person
AI_INTERVIEW = _rx(r"\bai[- ]?(powered |based |led |driven )?interview", r"(one[- ]way|asynchronous|async|recorded|self[- ]recorded) "
                   r"(video )?interview", r"interview (bot|agent|assistant)\b", r"\d+\s*-?\s*min(ute)?s?\s+(ai |video |recorded )?interview")
RECORDED = _rx(r"\brecord", r"\bvideo\b", r"\d+\s*-?\s*min(ute)?s?\b")
LIVE = _rx(r"zoom\.us", r"meet\.google", r"google meet", r"teams\.microsoft", r"microsoft teams", r"calendly\.com",
           r"in[- ]person", r"phone call", r"telephonic", r"book (a|your) (time|slot|interview slot)", r"interview slot",
           r"share your availability")
# an actual next step, not just "if you're selected for an interview we'll be in touch"
INVITE = _rx(r"calendly\.com", r"book a (time|slot)", r"share your availability", r"your availability for",
             r"schedule (a|your|the) (call|chat|conversation|time|meeting|round|interview)", r"invite you (to|for) (an? )?interview",
             r"invitation (to|for) (an? )?interview", r"(like|love|want|wish) to (set up|schedule|arrange|invite)",
             r"(are|would) you (be )?available (for|on|to)",
             r"interview (is )?scheduled (for|on)", r"your interview (is|has been) (scheduled|confirmed|booked)",
             r"(join|attend) (the|your|an?) (interview|call)( on| at)", r"interview (slot|link|details)")

def is_ai_interview(mail: Mail, head: str | None = None) -> bool:
    """A timed AI / recorded interview you take alone (Internshala's interview invites are these), not a live one."""
    head = head if head is not None else f"{mail.subject}\n{mail.body[:6000]}"
    if LIVE.search(head):
        return False
    if AI_INTERVIEW.search(head):
        return True
    sender = mail.sender.split("<")[-1].strip(" >").lower()
    return (sender.endswith("internshala.com") and INTERVIEW.search(mail.subject) is not None
            and RECORDED.search(head) is not None)


REGISTERED = re.compile(r"registration .{0,80}(is |has been )?(confirmed|successful|complete)|successfully registered|"
                        r"you('ve| have) (successfully )?registered", re.I)
CONDITIONAL = re.compile(r"\b(if|in case|should|whether|unless|may|might|once|when)\b[^.!?]{0,140}$", re.I)


def _only_conditional(rx: re.Pattern[str], text: str) -> bool:
    """Every match sits in an "if we are unable to proceed…" clause: a receipt explaining what may happen later."""
    hits = list(rx.finditer(text))
    return bool(hits) and all(CONDITIONAL.search(text[max(0, m.start() - 160):m.start()]) for m in hits)


def classify(mail: Mail) -> str:
    """offer | rejected | assessment | interview | received | other"""
    head = f"{mail.subject}\n{mail.body[:6000]}"
    sender_addr = mail.sender.split("<")[-1].strip(" >").lower()
    if MARKETING_SENDER.search(sender_addr) or MARKETING_DOMAIN.search(sender_addr):
        return "other"
    # "Security code for your application to HackerRank": a code you type to FINISH applying, not a test, and not
    # a sign the application went in (it hasn't yet)
    if VERIFY_CODE.search(mail.subject):
        return "other"
    if PROMO.search(mail.subject) and not INVITE.search(head):
        return "other"
    if NOT_ABOUT_YOU.search(mail.subject) or (NOT_ABOUT_YOU.search(head) and not (
            REJECTED.search(head) or INTERVIEW.search(mail.subject) or RECEIVED.search(mail.subject))):
        return "other"
    if PAY_TO_PROCEED.search(head) and not INVITE.search(head):
        return "other"
    if OFFER.search(mail.subject) or (OFFER.search(head) and APP_CONTEXT.search(mail.subject)):
        return "offer"
    if REJECTED.search(head) and not (RECEIVED.search(mail.subject) and _only_conditional(REJECTED, head)):
        return "rejected"
    if is_ai_interview(mail, head):
        return "assessment"
    # the subject says what the email is for ("Interview invite from X" that mentions a test in the body = interview)
    if INTERVIEW.search(mail.subject):
        # "Your application has been shortlisted" with no interview anywhere is a status update, not an invite
        if re.search(r"shortlist|next round", mail.subject, re.I) and not (
                re.search(r"\binterview", head, re.I) or INVITE.search(head)):
            return "received"
        return "interview"
    # "We have received your application || HackerRank": the company is a test platform, the email is a receipt
    # "Your registration for Ensemble Global's 2027 Internship Programme is confirmed": a sign-up receipt
    if (RECEIVED.search(mail.subject) or REGISTERED.search(mail.subject)) and \
            not re.search(r"\b(test|assessment|assignment|challenge|quiz)", mail.subject, re.I):
        return "interview" if INVITE.search(head) else "received"
    if ASSESSMENT.search(mail.subject):
        return "assessment"
    # "Thank you for applying" receipts often mention interviews or assessments as future steps
    if RECEIVED.search(mail.subject):
        if INVITE.search(head):
            return "interview"
        return "received"
    if ASSESSMENT.search(head):
        return "assessment"
    # an interview mentioned only in the body counts when it's an actual invite, not
    # "if the team is interested they'll reach out to set up an interview"
    # (a body that only TALKS about interviews, like a prep kit, isn't an invite: it needs invite wording)
    if INTERVIEW.search(head) and INVITE.search(head):
        return "interview"
    if RECEIVED.search(head):
        return "received"
    if re.search(r"\bapplication\b", mail.subject, re.I) and not UNFINISHED.search(mail.subject) and (
            THANKS_SUBJECT.search(mail.subject) or all(rx.search(mail.body[:6000]) for rx in REVIEWING)):
        return "received"
    return "other"


# ----------------------------------------------------------------------------- matching to an application

STOP = {"pvt", "ltd", "private", "limited", "inc", "llc", "llp", "corp", "corporation", "technologies", "technology",
        "tech", "labs", "lab", "solutions", "software", "services", "systems", "global", "india", "the", "co", "company",
        "group", "ai", "hq", "careers", "jobs", "team", "recruiting", "talent"}
ATS_DOMAINS = ("greenhouse.io", "greenhouse-mail.io", "lever.co", "hire.lever.co", "ashbyhq.com", "myworkday.com",
               "workday.com", "smartrecruiters.com", "linkedin.com", "internshala.com", "unstop.com", "wellfound.com",
               "angel.co", "naukri.com", "naukri.net", "icims.com", "taleo.net", "successfactors.com", "jobvite.com")


def on_domain(domain: str, domains: tuple[str, ...]) -> bool:
    """domain is one of `domains` or a subdomain of one ("acme.com" is not "me.com")."""
    domain = domain.lower()
    return any(domain == d or domain.endswith("." + d) for d in domains)


def company_tokens(name: str) -> list[str]:
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in STOP and len(w) > 1]
    joined = "".join(words)
    return [joined] if joined and len(joined) >= 3 else words


@dataclass
class Candidate:
    application_id: int
    company: str
    title: str
    created_at: object = None
    waiting: bool = False  # filled in before this email came, and no receipt for it yet


def title_rank(title: str, mail: Mail) -> int:
    """How clearly the email names this job: 2 its full title, 1 its first words, 0 not at all. Whole words:
    "Engineer" once matched "Engineering", so Zurich's receipt went to another Pinterest job (2026-12-19)."""
    plain = lambda s: " ".join(re.findall(r"[a-z0-9]+", s.lower()))  # noqa: E731
    text, name = f" {plain(mail.subject)} {plain(mail.body[:8000])} ", plain(title)
    if name and f" {name} " in text:
        return 2
    words = [w for w in re.findall(r"[a-z]+", title.lower()) if len(w) > 3][:3]
    return 1 if words and all(f" {w} " in text for w in words) else 0


def match(mail: Mail, candidates: list[Candidate]) -> tuple[int | None, str]:
    """Pick the application this email is about. Returns (application_id, note)."""
    subject = re.sub(r"[^a-z0-9]+", "", mail.subject.lower())
    body = re.sub(r"[^a-z0-9]+", "", mail.body[:8000].lower())
    sender = re.sub(r"[^a-z0-9]+", "", (mail.sender.split("<")[0] + " " + mail.sender_domain).lower())
    domain = mail.sender_domain.lower()
    on_ats = on_domain(domain, ATS_DOMAINS)
    scored = []
    for c in candidates:
        toks = company_tokens(c.company)
        if not toks:
            continue
        score = 0
        if any(t in subject for t in toks):
            score += 3
        if any(t in sender for t in toks) and not on_ats:
            score += 4  # the company's own email domain / sender name
        elif any(t in sender for t in toks):
            score += 2
        if any(t in body for t in toks):
            score += 1
        title_words = [w for w in re.findall(r"[a-z]+", c.title.lower()) if len(w) > 3 and w not in {"intern", "engineer"}]
        if title_words and sum(w in body or w in subject for w in title_words) >= max(1, len(title_words) // 2):
            score += 1
        if score >= 3:
            scored.append((score, c))
    if not scored:
        return None, "No application from that company in your tracker"
    scored.sort(key=lambda x: x[0], reverse=True)
    best = scored[0]
    if len(scored) > 1 and scored[1][0] == best[0] and scored[1][1].company.lower() != best[1].company.lower():
        return None, "Matches more than one company; link it yourself"
    same_company = [c for _, c in scored if c.company.lower() == best[1].company.lower()]
    if len(same_company) > 1:  # several applications at one company: the one it names, else the one waiting for a receipt
        ranks = {c.application_id: title_rank(c.title, mail) for c in same_company}
        top = max(ranks.values())
        named = [c for c in same_company if ranks[c.application_id] == top]
        if top and len(named) == 1:
            return named[0].application_id, f"Matched {named[0].company} – {named[0].title}"
        newest = max([c for c in named if c.waiting] or named, key=lambda c: c.created_at or 0)
        return newest.application_id, f"Matched {newest.company} (most recent of {len(same_company)} applications there)"
    return best[1].application_id, f"Matched {best[1].company} – {best[1].title}"


# ----------------------------------------------------------------------------- applications you made outside the app

FREE_MAIL = ("gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com", "live.com",
             "icloud.com", "me.com", "proton.me", "protonmail.com", "rediffmail.com", "zoho.com")
# job boards send on the company's behalf, so their sender name is the board's, not the company's
JOB_BOARDS = ("linkedin.com", "internshala.com", "unstop.com", "wellfound.com", "angel.co", "naukri.com", "naukri.net",
              "indeed.com", "glassdoor.com", "instahyre.com", "cutshort.io", "hirist.com", "foundit.in", "iimjobs.com")
GENERIC_NAME = re.compile(r"\b(careers?|jobs?|recruit(ing|ment|ers?)?|talent( acquisition)?( team)?|people( team)?|hr|"
                          r"human resources|hiring( team)?|team|no[- ]?reply|do ?not ?reply|notifications?|admin|"
                          r"support|info|university|campus|via\b.*|at\b|from\b)\b", re.I)
COMPANY_IN_TEXT = [
    re.compile(r"^(?P<c>[A-Z][\w&.' ]{1,40}?)\s+[-–|:]\s+(your )?application", re.M),
    re.compile(r"(?:applying|applied|application) (?:to|at|with) (?P<c>[A-Z][\w&.']*(?: [A-Z][\w&.']*){0,3})"),
    re.compile(r"application was sent to (?P<c>[A-Z][\w&.']*(?: [A-Z][\w&.']*){0,3})"),
    re.compile(r"\b(?:role|position|internship|career) (?:at|with) (?P<c>[A-Z][\w&.']*(?: [A-Z][\w&.']*){0,3})"),
]
TITLE_IN_TEXT = [
    re.compile(r"application update:\s*(?P<t>[^,|\n]{3,80})", re.I),
    re.compile(r"position of (?P<t>[^,.\n]{3,80})", re.I),
    re.compile(r"(?:for|to) (?:the|our) (?P<t>[A-Z][\w/&+' -]{2,80}?) (?:role|position|opening)\b"),
    re.compile(r"application (?:for|to) (?:the )?(?P<t>[A-Z][\w/&+' -]{2,80}?) (?:role|position|at|with|has|was|is)\b"),
]
NO_TITLE = "Role not named in the email"


def _clean_name(name: str) -> str:
    name = re.sub(r"[\"'<>]", " ", name)
    name = GENERIC_NAME.sub(" ", name)
    name = re.sub(r"\s+[-–|,:]\s*$|^\s*[-–|,:]\s+", " ", name)
    return re.sub(r"\s+", " ", name).strip(" -–|,:.")


def _domain_root(domain: str) -> str:
    parts = domain.lower().split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac"):
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else ""


def company_from_mail(mail: Mail) -> str | None:
    """Best guess at which company a job email is from, or None if it can't tell."""
    domain = mail.sender_domain.lower()
    board = on_domain(domain, JOB_BOARDS)
    platform = _domain_root(domain)
    on_ats = on_domain(domain, ATS_DOMAINS)
    free = on_domain(domain, FREE_MAIL)  # a recruiter's personal address: the name is theirs
    display = _clean_name(mail.sender.split("<")[0]) if "<" in mail.sender else ""
    compact = display.lower().replace(" ", "")
    if on_ats and compact and (platform in compact or compact in platform):
        display = ""  # "Workday" / "Greenhouse" itself, not the company
    if display and not board and not free and len(display) <= 60:
        return display
    text = f"{mail.subject}\n{mail.body[:3000]}"
    for rx in COMPANY_IN_TEXT:
        m = rx.search(text)
        if m:
            name = _clean_name(m.group("c"))
            if 2 <= len(name) <= 60 and name.lower() not in ("the", "our", "your", "a", "an", "us"):
                return name
    if domain and not board and not on_domain(domain, FREE_MAIL + ATS_DOMAINS) and len(platform) >= 3:
        return platform.capitalize()
    return None


def title_from_mail(mail: Mail) -> str:
    text = f"{mail.subject}\n{mail.body[:3000]}"
    for rx in TITLE_IN_TEXT:
        m = rx.search(text)
        if m:
            t = re.sub(r"\s+", " ", m.group("t")).strip(" -–,.")
            if 3 <= len(t) <= 80:
                return t
    return "Internship" if re.search(r"\binternship\b", text, re.I) else NO_TITLE
