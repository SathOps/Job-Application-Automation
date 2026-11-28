"""Decides what to put in each application form field.

Order, for every field:
  1. your answer bank (answers you typed on the Questions page always win)
  2. rules built from your profile (name, contact, education, work authorization, pay, EEO, …)
  3. Gemini, only for open-ended questions that match your stored answers (why us, strengths, stories…)
  4. otherwise: no answer, so a required field pauses the application and asks you
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import tracker
from app.apply.formscan import Field
from app.profile import Profile, ai_safe_view

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
COUNTRIES = {
    "india": "india", "united states": "us", "usa": "us", "u.s.": "us", " us ": "us", "america": "us",
    "united kingdom": "uk", " uk ": "uk", "britain": "uk", "canada": "canada", "germany": "germany",
    "ireland": "ireland", "singapore": "singapore", "australia": "australia", "netherlands": "netherlands",
    "france": "france", "japan": "japan", "european union": "eu", " eu ": "eu", "switzerland": "switzerland",
    "israel": "israel", "uae": "uae", "united arab emirates": "uae", "spain": "spain", "poland": "poland",
    "denmark": "denmark", "austria": "austria", "sweden": "sweden", "korea": "korea", "brazil": "brazil",
}


# government IDs, bank details, secrets: never saved from forms, never filled
SENSITIVE = re.compile(r"\bpan\b|pan card|permanent account number|aadha?ar|passport (no|number)|\bssn\b|social security|"
                       r"national (id|insurance)|voter id|driving licen[cs]e (no|number)|bank account|account number|\bifsc\b|"
                       r"routing number|credit card|debit card|\bcvv\b|password|\botp\b|one[- ]time (code|password)|"
                       r"\buan\b|\bpf (no|number)", re.I)


# "I'm not currently employed" boxes: you're a full-time student (decided 2026-11-28)
NOT_EMPLOYED = re.compile(r"\bnot (currently )?(employed|working)\b|\bcurrently (unemployed|not (employed|working))\b|"
                          r"^unemployed\b|no current (employer|company|job)", re.I)
# the job title / company boxes that sit next to such a checkbox: left empty
CURRENT_JOB = re.compile(r"^(current |your )?(job )?(title|role|position|designation)$|"
                         r"^(current |your )?(company|employer|organi[sz]ation)( name)?$", re.I)
MIDDLE = re.compile(r"\bmiddle (name|initial)", re.I)
NAME_FIELD = re.compile(r"^(legal |your )?(first|middle|last|given|family|full|sur) ?name\b|^surname", re.I)


@dataclass
class JobContext:
    company: str
    title: str
    location: str
    description: str
    job_type: str        # internship | full_time | unknown
    is_india: bool
    role_family: str | None = None   # decides which resume (and resume summary) goes with this job


@dataclass
class Answer:
    value: Any            # str | list[str] | bool | dict(type=, want=) | "RESUME"
    source: str           # answer_bank | profile | tracker | ai | resume
    note: str | None = None


def _month_year(ym: str | None) -> tuple[str, str]:
    if not ym:
        return "", ""
    y, _, m = str(ym).partition("-")
    return (MONTHS[int(m) - 1] if m.isdigit() else ""), y


class AnswerEngine:
    def __init__(self, profile: Profile, raw: dict[str, Any], session: Session, job: JobContext,
                 writer: AnswerWriter | None = None):
        self.p = profile
        self.raw = raw
        self.session = session
        self.job = job
        self.writer = writer
        ident = profile.identity
        self.ident = ident
        self.edu = (raw.get("education") or [{}])[0]
        self.exp = (raw.get("experience") or [{}])[0]
        self.forms = raw.get("form_fields") or {}
        self.answers = raw.get("answers") or {}
        self.ai_calls = 0
        self.has_middle = False
        self.not_employed_box = False

    def see(self, fields: list[Field]) -> None:
        """Look at the whole form first: a Middle name field changes what goes in First name."""
        self.has_middle = self.has_middle or any(MIDDLE.search(f.clean_label) for f in fields)
        self.not_employed_box = self.not_employed_box or any(
            f.kind == "checkbox" and NOT_EMPLOYED.search(f.clean_label) for f in fields)

    # ------------------------------------------------------------------ public

    def answer(self, f: Field) -> Answer | None:
        label = f.clean_label
        if f.kind == "file":
            if re.search(r"cover", label, re.I):
                return None  # cover letters only when asked; a required one pauses
            return Answer("RESUME", "resume")
        if SENSITIVE.search(label):
            return None  # you type these yourself; the app never stores or fills them
        if NAME_FIELD.search(label):  # your name comes from the profile, never from older typed answers
            rule = self._rules(f, label)
            if rule is not None:
                return rule
        if f.kind == "checkbox" and NOT_EMPLOYED.search(label):
            return Answer(True, "profile", "You're a student, not currently employed")
        if self.not_employed_box and f.kind != "checkbox" and CURRENT_JOB.search(label):
            return Answer("SKIP", "profile", "Left blank: you ticked 'not currently employed'")
        banked = tracker.known_answer(self.session, label)
        if banked is not None:
            return Answer(banked, "answer_bank")
        rule = self._rules(f, label)
        if rule is not None:
            return rule
        if self.writer and f.kind in ("text", "textarea") and len(label) > 12:
            text = self.writer.write(label, self.job, f.maxlength, long=f.kind == "textarea")
            self.ai_calls = self.writer.calls
            if text:
                return Answer(text, "ai")
        return None

    # ------------------------------------------------------------------ helpers

    def _country_in(self, label: str) -> str | None:
        padded = f" {label.lower()} "
        for name, code in COUNTRIES.items():
            if name in padded:
                return code
        return None

    def _authorized(self, label: str) -> bool:
        c = self._country_in(label)
        return c == "india" if c else self.job.is_india

    def _pay(self, f: Field, label: str) -> str:
        t = self.p.targeting
        lpa_label = bool(re.search(r"lpa|lakh|lac", label, re.I))
        numeric = f.kind == "number"
        annual = bool(re.search(r"annual|yearly|per annum|\bctc\b|lpa|lakh", label, re.I))
        if (self.job.job_type == "internship" and not annual) or re.search(r"stipend|per month|monthly", label, re.I):
            amount = t.min_stipend_inr_per_month or 15000
            return str(amount) if numeric else f"₹{amount:,} per month (negotiable)"
        lpa = t.min_ctc_lpa or 3
        if lpa_label:
            return f"{lpa:g}"
        if numeric:
            return str(int(lpa * 100000))
        return f"₹{lpa:g} LPA (negotiable)"

    # ------------------------------------------------------------------ rules

    def _rules(self, f: Field, label: str) -> Answer | None:  # noqa: C901, PLR0911, PLR0912
        L = re.sub(r"^(what('s| is) your|please (select|enter|provide|specify|mention|share) (your )?|"
                   r"(select|enter|provide|specify|mention) your|your)\s+", "", label.lower()).strip()
        i, links = self.ident, self.ident.links
        P = lambda v, note=None: Answer(v, "profile", note)  # noqa: E731

        # --- consent / single checkboxes
        if f.kind == "checkbox":
            if re.search(r"future|newsletter|marketing|talent (community|pool)|text message|sms|whatsapp updates", L):
                return P(False, "Optional marketing opt-in: left unticked")
            if re.search(r"agree|consent|acknowledge|privacy|terms|policy|certify|confirm|accurate|gdpr|authori[sz]e", L):
                return P(True, "Required consent") if f.required else P(False, "Optional: left unticked")
            if re.search(r"current(ly)? (role|work|position)|i currently work", L):
                return P(False)
            return None

        # --- education sections (Greenhouse ids: school--0, degree--0, discipline--0, start-year--0, end-month--0…)
        if f.id and re.search(r"^(school|degree|discipline|start-(year|month)|end-(year|month))--\d+$", f.id):
            base = f.id.split("--")[0]
            if base == "school":
                return P({"type": "Example", "want": ["Example University", "Example", "Example University"], "fallback": "Other"})
            if base == "degree":
                return P(["Bachelor's Degree", "Bachelor of Technology", "B.Tech", "Bachelor", "Bachelor of Engineering"])
            if base == "discipline":
                return P(["Computer Science", "Computer Engineering", "Data Science", "Computer Science & Engineering",
                          "Engineering"])
            month, year = _month_year(self.edu.get("start" if base.startswith("start") else "end"))
            return P(month if base.endswith("month") else year)

        # --- marketing / message opt-ins (asked as yes/no dropdowns too)
        if re.search(r"opt[- ]?in|receive (whatsapp|sms|text|marketing|promotional)|subscribe|newsletter|"
                     r"future (job )?(opportunities|openings|roles)|talent (community|pool|network)", L):
            if f.kind in ("radio", "select", "combobox"):
                return P(["No", "No, thanks", "I do not wish"], "Optional opt-in: declined")
            if f.kind not in ("text", "textarea"):
                return None

        # --- privacy-notice acknowledgements asked as dropdowns/radios (agreements you must type into pause)
        if f.kind in ("radio", "select", "combobox") and re.search(
                r"acknowledge|read and (agree|understood)|privacy (notice|policy)|i agree|consent to (the )?processing", L) \
                and not re.search(r"nda|non-disclosure|typing", L):
            return P(["Yes", "I acknowledge", "I agree", "Acknowledge", "Agree", "I have read"], "Privacy notice acknowledged")

        # --- employment history sections (Greenhouse "Company name / Title / Start date month…")
        if re.search(r"^(company( name)?|employer( name)?)$", L):
            return P(self.exp.get("organization", ""))
        if re.search(r"^(job )?title$", L) and f.id and re.search(r"title-\d", f.id or ""):
            return P(self.exp.get("title", "").split(" (")[0])
        m = re.search(r"^(start|end) date (month|year)$", L)
        if m and f.id and re.search(r"(start|end)-date", f.id):
            src = self.exp.get("start" if m.group(1) == "start" else "end")
            month, year = _month_year(src)
            return P(month if m.group(2) == "month" else year) if src else None

        short = len(L) <= 70
        # --- identity
        if not short:
            pass
        elif MIDDLE.search(L):
            return P(i.middle_name) if i.middle_name else None
        elif re.search(r"^(legal )?first name|^given name", L):
            return P(i.first_name_alone if self.has_middle and i.first_name_alone else i.first_name)
        if short and re.search(r"^(legal )?last name|^surname|^family name", L):
            return P(i.last_name)
        if re.search(r"preferred (first )?name|nick ?name", L):
            return P(i.preferred_name or i.first_name)
        if re.search(r"^(full |legal |your )?name$|^full (legal )?name|^name \(", L):
            return P(i.full_name)
        if re.search(r"e-?mail", L):
            return P(i.email)
        if re.search(r"phone|mobile|contact number|whatsapp", L):
            if f.kind in ("select", "combobox"):
                return P(["India +91", "India", "+91"])
            return P(i.phone)
        if re.search(r"date of birth|^dob|birth ?date", L):
            if f.kind == "date":
                return P(i.date_of_birth)
            y, m, d = (i.date_of_birth or "--").split("-")
            return P(f"{d}/{m}/{y}")
        if re.search(r"^gender|gender identity|^sex$", L):
            return P([i.gender or "Male", "Man", "Male"])
        if re.search(r"pronoun", L):
            return P([i.pronouns or "he/him", "He/Him", "He / Him", "he/him/his"])

        # --- links
        if "linkedin" in L:
            return P(links.linkedin) if links.linkedin else None
        if re.search(r"github", L):
            return P(links.github) if links.github else None
        if "leetcode" in L:
            return P(links.leetcode) if links.leetcode else None
        if short and re.search(r"portfolio|personal (web)?site|^website|website url|^url$|blog", L):
            return P(links.portfolio) if links.portfolio else None
        if re.search(r"other (web)?site|other (link|url)|twitter|^x\b", L):
            return None

        # --- work authorization, visa, relocation, office
        if re.search(r"sponsor|visa", L):
            needs = not self._authorized(L) if self._country_in(L) else not self.job.is_india
            return P("Yes" if needs else "No", "Needs a visa outside India" if needs else None)
        if re.search(r"authori[sz]ed to work|work authori[sz]ation|eligible to work|legally (permitted|allowed|able)|"
                     r"right to work|permit(ted)? to work", L):
            ok = self._authorized(L)
            return P("Yes" if ok else "No")
        # --- location
        if re.search(r"^country( of residence)?$|current country|country (where |that )?you (currently )?(live|reside)|"
                     r"country of (current )?residence|which country|select (the|your) country", L):
            return P(["India"]) if f.kind in ("select", "combobox", "radio") else P("India")
        if re.search(r"citizenship|nationality", L):
            return P(["India", "Indian"])
        if re.search(r"^state|province|region", L):
            return P(i.state or "Telangana")
        if re.search(r"postal|zip|pin ?code", L):
            return P(i.postal_code) if i.postal_code else None
        if re.search(r"(street )?address", L) and "email" not in L:
            return P(i.address) if i.address else None
        if re.search(r"preferred (work |job )?(location|city)|location preference|preferred place of (work|posting)", L):
            prefs = [c for c in (self.p.targeting.focus_locations or []) + (self.p.targeting.locations or [])
                     if c.lower() != "abroad"]
            prefs = list(dict.fromkeys(prefs + (["Bengaluru"] if "Bangalore" in prefs else []))) or [i.city]
            return P({"type": prefs[0], "want": prefs}) if f.kind == "combobox" else P(prefs if f.kind in (
                "select", "radio") else ", ".join(prefs))
        if short and re.search(r"^(current )?(city|location)|where are you (currently )?(based|located|living)|"
                               r"current location|city of residence|^location", L):
            city = f"{i.city}, {i.state}, {i.country}" if i.state else f"{i.city}, {i.country}"
            if f.kind == "combobox":
                return P({"type": i.city, "want": [city, f"{i.city}, {i.state}", i.city]})
            return P(city)

        if re.search(r"relocat", L):
            return P("Yes")
        if re.search(r"(work|working) (from|in|at) (our|the) .*(office|location)|on-?site|in-?office|commute|"
                     r"hybrid|office for the duration", L):
            return P("Yes")
        if re.search(r"are you (at least )?18|over (the age of )?18|of legal age", L):
            return P("Yes")
        if re.search(r"laptop|internet connection", L):
            return P("Yes")

        # --- education
        if re.search(r"^(school|university|college|institution|institute)( name)?$|name of (your )?(school|university|college)", L):
            name = "Example University"
            return P({"type": "Example", "want": ["Example", name]}) if f.kind == "combobox" else P(name)
        if re.search(r"highest (level of )?(education|qualification|degree)|education (status|level)|"
                     r"highest education", L):
            return P(["Bachelor's degree (pursuing)", "Pursuing Bachelor", "Currently pursuing", "Bachelor's Degree",
                      "Bachelor's", "Bachelor", "Undergraduate", "B.Tech", "B.E/B.Tech", "Graduate"])
        if short and re.search(r"^degree|degree (type|name)|qualification", L):
            return P(["Bachelor's Degree", "Bachelor of Technology", "B.Tech", "BTech", "Bachelor", "B.E",
                      "Bachelor of Engineering", "Undergraduate"])
        if short and re.search(r"discipline|major|field of study|branch|speciali[sz]ation|stream", L):
            return P(["Computer Science and Engineering (Data Science)", "Computer Science", "Computer Engineering",
                      "Data Science", "Computer Science & Engineering"])
        if re.search(r"gpa|cgpa|grade|percentage|aggregate", L) and "class" not in L:
            cg = self.edu.get("cgpa")
            if cg is None:
                return None
            return P(f"{cg}" if f.kind == "number" or "10" in L else f"{cg}/{self.edu.get('cgpa_scale', 10)}")
        if re.search(r"graduat|passing (out )?year|year of (passing|completion)|batch|class of|expected completion", L):
            month, year = _month_year(self.edu.get("end"))
            if "month" in L:
                return P(month)
            if f.kind == "date":
                return P(f"{year}-{MONTHS.index(month) + 1:02d}-01" if month else None)
            if "year" in L or f.kind in ("select", "combobox", "radio", "number"):
                return P([year, f"{month} {year}"])
            return P(f"{month} {year}".strip())
        if re.search(r"^(education )?start (year|date)|year (you )?started", L) and "work" not in L:
            month, year = _month_year(self.edu.get("start"))
            return P(year if "year" in L else f"{month} {year}")

        # --- most recent role (internships count)
        if re.search(r"(current or (previous|past|most recent)|previous|most recent|last) (employer|company|organi[sz]ation)", L):
            return P(self.exp.get("organization", ""))
        if re.search(r"(current or (previous|past|most recent)|previous|most recent|last) (job )?(title|designation|role|position)", L):
            return P(self.exp.get("title", "").split(" (")[0])
        if re.search(r"(past|previous|prior) internships?|internship experience", L) and f.kind in ("text", "textarea"):
            interns = [e for e in self.raw.get("experience") or [] if "intern" in (e.get("title") or "").lower()]
            if interns:
                parts = []
                for e in interns:
                    m1, y1 = _month_year(e.get("start"))
                    m2, y2 = _month_year(e.get("end"))
                    parts.append(f"{e['title'].split(' (')[0]} at {e['organization']} ({m1[:3]} {y1} – {m2[:3]} {y2})")
                return P("; ".join(parts))
        m = re.search(r"(currently|presently) (living|located|based|residing) in ([a-z .]+?)\??$", L)
        if m:
            here = m.group(3).strip()
            return P("Yes" if here in (i.city or "").lower() or here in (i.state or "").lower() or here == "india" else "No")

        # --- current role / experience level
        if re.search(r"current (company|employer|organi[sz]ation)|^org$|^current workplace", L):
            return P("Student, Example University (final year)")
        if re.search(r"(primary|desired|preferred|target|ideal) (job )?(role|position|job title)|"
                     r"(what|which) (kind of |type of )?(roles?|positions?) (are you|do you want)", L):
            fams = {fm.key: fm.label for fm in self.p.targeting.role_families}
            mine = [fams[k] for k in self.p.targeting.focus_families if k in fams]
            want = mine + ["Machine Learning Engineer", "AI Engineer", "Artificial Intelligence Engineer",
                           "Data Scientist", "Software Engineer"]
            return P(", ".join(mine) if f.kind in ("text", "textarea") else list(dict.fromkeys(want)))
        if re.search(r"current (job )?(title|designation|role|position)", L) and not re.search(r"years|how long|experience", L):
            return P(["Student (B.Tech CSE, final year)", "Student", "College Intern", "Fresher", "Intern"])
        if re.search(r"career (stage|level)|experience level|seniority", L):
            return P(["Student", "Fresher", "Entry Level", "Entry-level", "Intern", "Early Career", "Graduate", "0-1"])
        if re.search(r"(total|overall|relevant|professional|work|full[- ]time).{0,20}(years|yrs).{0,10}experience|"
                     r"years of (professional |work |relevant |total )?experience|how many years", L):
            if re.search(r"\b(in|with|using|of) (?!professional|work|relevant|total|experience|your |this |the |a |an |industry|current)[a-z+#.]{2,}", L.split("experience", 1)[-1]):
                return None  # years with a specific skill: ask you once
            return P(["0", "0-1", "0 - 1", "Fresher", "Less than 1", "< 1", "None"])
        if re.search(r"^(total |overall |relevant )?(work |professional )?experience\??$", L) and f.kind in (
                "select", "combobox", "radio", "number"):
            return P(["Fresher", "0", "0-1", "0 - 1", "Less than 1 year", "< 1", "None", "0 years"])
        if re.search(r"current (annual |yearly |monthly )?(ctc|salary|compensation|pay|package)", L):
            return P("0" if f.kind == "number" else "0 (student, no current salary)")
        if re.search(r"expected (annual |yearly |monthly )?(ctc|salary|compensation|pay|stipend|package)|salary expectation|desired (salary|pay|"
                     r"compensation)|compensation expectation|stipend expectation|what are you looking for in (terms of )?"
                     r"(salary|compensation)", L):
            return P(self._pay(f, L))
        if re.search(r"notice period|serving notice", L):
            return P(["Immediate", "Immediately", "0 days", "0", "Less than 15 days", "15 days or less",
                      "Immediate (0 days)"])
        if re.search(r"earliest|start date|when can you (start|join)|available to (start|join)|availability|"
                     r"how soon|joining date|date of joining", L):
            if f.kind == "date":
                return P(date.today().isoformat())
            return P(["Immediately", "Immediate", "As soon as possible", "Within 1 month", "Less than 1 month",
                      "Within 2 weeks"])

        # --- EEO / diversity
        if re.search(r"hispanic|latin[oa]", L):
            return P("No")
        if re.search(r"race|ethnic", L):
            # Indian / South Asian / Asian, in that order of preference ("Indian" last: on US forms it would
            # otherwise pull in "American Indian or Alaska Native")
            if f.options:  # pick strictly in that order, so "East Asian" never wins over "South Asian"
                n = {o: re.sub(r"[^a-z]+", " ", o.lower()).strip() for o in f.options}
                for ok in (lambda s: s in ("indian", "asian indian", "asian indian", "indian south asian")
                           or s.startswith("asian indian") or s.startswith("indian"),
                           lambda s: "south asian" in s,
                           lambda s: s == "asian" or (s.startswith("asian") and "pacific" not in s)):
                    hit = next((o for o, s in n.items() if ok(s)), None)
                    if hit:
                        return P(hit)
            return P(["South Asian", "Asian Indian", self.forms.get("ethnicity", "Asian (Indian)"), "Asian",
                      "Asian (Not Hispanic or Latino)", "Indian"])
        if re.search(r"veteran|military", L):
            return P(["I am not a protected veteran", "I am not a veteran", "Not a protected veteran", "No"])
        if re.search(r"disabilit", L):
            return P(["No, I do not have a disability", "No, I don't have a disability", "I don't have a disability", "No"])
        if re.search(r"caste|category|reservation|community", L):
            return P([self.forms.get("caste_category", "General"), "General", "Open"])
        if re.search(r"transgender|\btrans\b|lgbt|queer", L):
            return P("No")
        if re.search(r"sexual orientation|sexuality", L):
            return P([self.forms.get("sexual_orientation", "Straight"), "Straight", "Heterosexual",
                      "Straight / Heterosexual", "Heterosexual or straight"])

        # --- application meta
        if re.search(r"how did you (hear|find|learn|come)|where did you (hear|find|see)|source of (application|referral)|"
                     r"^source$|referral source", L):
            hear = self.forms.get("how_did_you_hear") or {}
            return P([hear.get("default", "Company careers page"), "Company Website", "Company careers page",
                      "Careers Page", "Career Site", "Company Career Site", "Website", "Job Board", "Other"])
        if re.search(r"(previously|ever|before) (applied|interviewed)|applied (here|to .{0,30}) before|"
                     r"have you applied", L):
            return Answer("Yes" if tracker.applied_before(self.session, self.job.company) else "No", "tracker")
        if re.search(r"(been )?associated with .{0,40}(earlier|before|previously|in the past)|"
                     r"(previously|ever|currently) (been )?(employed|worked)|former employee|worked (here|for|at) "
                     r".{0,30}before|current or former", L):
            return P("No")
        if re.search(r"\breferr|referred by|employee referral|know anyone", L):
            return P("No") if f.kind in ("radio", "select", "combobox") else (P("N/A") if f.required else None)
        if re.search(r"languages? (you )?(speak|known)|spoken languages", L):
            langs = self.raw.get("spoken_languages") or []
            if f.kind in ("checkbox_group",):
                return P([x["language"] for x in langs])
            return P(", ".join(f"{x['language']} ({x['level']})" for x in langs))
        if re.search(r"tell (us|me) about yourself|introduce yourself|^about (you|yourself)$|^summary$|professional summary",
                     L) and self.writer is None:
            # the Summary paragraph of the resume uploaded with this application, so both say the same thing
            fams = (self.raw.get("resume") or {}).get("families") or {}
            summary = (fams.get(self.job.role_family or "") or {}).get("summary")
            if summary:
                return P(" ".join(str(summary).split()))
            prof = (self.answers.get("tell_me_about_yourself") or {}).get("fallback_profiles") or {}
            text = prof.get(self.job.role_family or "") or next(iter(prof.values()), None)
            return P(text) if text else None
        return None


# ----------------------------------------------------------------------------- Gemini writer

class _Written(BaseModel):
    category: Literal["why_company", "why_role", "about_you", "strengths", "weakness", "technical_challenge",
                      "teamwork", "failure", "leadership", "cover_letter", "career_goals", "additional_info", "novel"]
    answer: str


WRITER_SYSTEM = """You fill in ONE job application question for the candidate below, in their voice (first person,
formal and warm, specific to this company and role). Use ONLY facts from the candidate profile and stored answers;
never invent experience, numbers, skills, dates or opinions they haven't stated.

First classify the question:
- why_company, why_role, about_you, strengths, weakness, technical_challenge, teamwork, failure, leadership,
  cover_letter, career_goals: answer from the matching stored answers, tailored to the company/role.
- additional_info ("anything else?"): one or two sentences pointing to the most relevant project.
- novel: anything asking for a fact the profile doesn't state (specific tool experience, years with a skill,
  availability for shifts or travel, a yes/no not covered, salary history, personal circumstances…). For novel,
  return an empty answer: the candidate will answer it themselves.

Keep within the length limit. No placeholders like [Company]. No markdown.

CANDIDATE PROFILE AND STORED ANSWERS:
{profile}"""


class AnswerWriter:
    """Writes open-ended answers with Gemini, sharing the same free-tier daily budget as the job matcher."""

    def __init__(self, raw_profile: dict[str, Any], session: Session, *, api_key: str, model: str | None,
                 daily_limit: int):
        from google import genai

        from app.matcher import pick_model

        self.client = genai.Client(api_key=api_key)
        self.model = model or pick_model(self.client)
        self.session = session
        self.daily_limit = daily_limit
        self.calls = 0
        safe = ai_safe_view(raw_profile)
        keep = {k: safe.get(k) for k in ("education", "experience", "projects", "skills", "achievements", "answers",
                                         "spoken_languages")}
        self.system = WRITER_SYSTEM.format(profile=json.dumps(keep, ensure_ascii=False, default=str))

    def write(self, question: str, job: JobContext, maxlength: int | None, *, long: bool) -> str | None:
        from google.genai import errors, types

        from app.matcher import usage_today

        usage = usage_today(self.session)
        if usage.exhausted or usage.requests >= self.daily_limit:
            return None
        limit = min(maxlength or (1500 if long else 250), 3000)
        prompt = json.dumps({
            "question": question,
            "length_limit_characters": limit,
            "company": job.company, "role": job.title, "location": job.location,
            "job_description_excerpt": (job.description or "")[:3000],
        }, ensure_ascii=False)
        try:
            resp = self.client.models.generate_content(
                model=self.model, contents=prompt,
                config=types.GenerateContentConfig(system_instruction=self.system, temperature=0.4,
                                                   response_mime_type="application/json", response_schema=_Written))
        except errors.ClientError as exc:
            usage.requests += 1
            if exc.code == 429:
                usage.exhausted = "day" in str(exc).lower()
            self.session.flush()
            return None
        usage.requests += 1
        self.calls += 1
        self.session.flush()
        out = resp.parsed or _Written.model_validate_json(resp.text or '{"category":"novel","answer":""}')
        if out.category == "novel" or not out.answer.strip():
            return None
        return out.answer.strip()[:limit]
