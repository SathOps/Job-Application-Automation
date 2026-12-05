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
# Boxes the AI writer must never fill: site warnings and search boxes always; place boxes ("Primary location")
# unless the label is a real question. Wellfound's "Your primary location is too broad" sits right above its
# location box and was read as the question.
NO_AI = re.compile(r"too broad|more specific|^search\b|type to search", re.I)
# Sponsorship / visa: the answer depends on the job's country (profile work_authorization), never a saved answer
WORK_AUTH = re.compile(r"sponsor|\bvisa\b", re.I)
# "How did you hear about us?": always "Other" (your choice, 2026-11-30), never a saved answer
HEAR_ABOUT = re.compile(r"how did you (first )?(hear|find|learn|come)|where did you (hear|find|see)|"
                        r"source of (application|referral)|^source$|referral source", re.I)
HEAR_ANSWER = ["Other", "Others", "Other (please specify)", "Other:", "Other source",
               # forms with no "Other" (Agoda, Samsung: the dropdown failed): the closest honest source
               "Company Website", "Company careers page", "Careers Page", "Career Site", "Company Career Site",
               "Website", "Job Board", "Online job board", "Internet"]
# Written for one company ("What interests you about working for this company?"): never saved and reused elsewhere
COMPANY_SPECIFIC = re.compile(r"this company|our company|about us\b|join us|work(ing)? (for|at|with) (us|this)|"
                              r"interests? you about|piques|your interest in|why (do you want|are you interested|would you like)|why .{0,40}\?\s*$|"
                              r"excites you|drawn to|cover letter|our (mission|product|team)", re.I)


# Your contact details: always from your profile, never a saved answer (a "Phone" once got saved with the WhatsApp
# consent text next to it, 2026-11-30)
CONTACT = re.compile(r"^\W*((mobile|cell|contact|whatsapp)\s*)?(phone|mobile)(\s*(number|no\.?))?\W*$|"
                     r"^\W*(e-?mail|email address)\W*$", re.I)


# Your standing answers that depend on the job (its country, its city) or that you set once for every job: salary
# expectation, notice period, relocation, work authorization. Always from the rules, never one saved answer.
STANDING = re.compile(r"expected (annual |yearly )?(ctc|salary|compensation|pay|package)|salary expectation|"
                      r"(desired|expected) (salary|pay|compensation)|compensation expectation|notice period|relocat|"
                      r"authori[sz]ed to work|work authori[sz]ation|right to work|eligible to work|legally (allowed|permitted)",
                      re.I)


def never_banked(label: str) -> bool:
    """Per-company essays, per-country visa questions and "how did you hear": never answered from (or saved to)
    the answer bank, since one saved answer would be wrong elsewhere or override your standing choice."""
    return bool(COMPANY_SPECIFIC.search(label) or WORK_AUTH.search(label) or HEAR_ABOUT.search(label)
                or CONTACT.search(label) or STANDING.search(label))
NO_AI_PLACE = re.compile(r"\b(location|city|town|address|pin ?code|zip|search)\b", re.I)
QUESTIONISH = re.compile(r"\b(why|how|describe|tell|explain|what|share|walk us)\b|\?", re.I)
# "GPA (out of 4.0)", "GPA on a 4-point scale", "GPA/4": US-style forms want your CGPA converted to a 4.0 scale
FOUR_SCALE = re.compile(r"(out of|on an?|scale of|/|max(imum)?( of)?)\s*4(\.0+)?\b|\b4(\.0+)?[- ]?(point|pt)?[- ]?scale", re.I)
SCALE = re.compile(r"c?gpa.{0,12}(out of|scale|max(imum)?)|(out of|scale|max(imum)?).{0,12}c?gpa|^out of\b", re.I)
# school blocks (10th / 12th), told apart from your degree by their label or the heading of their block
LEVEL_12 = re.compile(r"\b12(th)?\b|class ?(xii|12)\b|\bhsc\b|intermediate|senior secondary|higher secondary|\bpuc\b|"
                      r"diploma|\+ ?2\b", re.I)
LEVEL_10 = re.compile(r"\b10(th)?\b|class ?(x|10)\b|\bssc\b|matric|secondary school", re.I)
SCHOOL_WORDS = re.compile(r"percent|marks|score|aggregate|cgpa|gpa|grade|board|year|passing|school|education|"
                          r"qualification|stream|result|institute", re.I)
PREVIOUS_EDU = re.compile(r"previous education|other education|additional education|past education|school(ing)? "
                          r"(education|details)|secondary education|education [2-9]", re.I)
# Numbered blocks you add one at a time (Workday "Work Experience 1", "Education 1", "Language 1"): the Nth job,
# your degree (then 12th, 10th), the Nth language you speak. Told apart by their heading, since the labels repeat.
BLOCK = re.compile(r"^(work experience|experience|employment(?: history)?|work history|education|languages?|websites?)\s*(\d+)$",
                   re.I)
DATE_PART = re.compile(r"^(from|start(?: date)?|to|end(?: date)?)\b.*?\b(month|year)$", re.I)
# one box for the whole date: "From (MM/YYYY)", "To", "Start date"
DATE_WHOLE = re.compile(r"^(from|start(?: date)?|to|end(?: date)?)\b[^()]*(?:\([^)]*\)\s*)*$", re.I)
DATE_FMT = re.compile(r"\(((?:mm|dd|yyyy|yy)(?:[/.\-](?:mm|dd|yyyy|yy))*)\)\s*$", re.I)
SANCTIONED = re.compile(r"(cuba|iran|north korea|syria).{0,250}(citizen|national|passport)|"
                        r"(citizen|national|passport).{0,150}(cuba|iran|north korea|syria)", re.I)
# "When are you available?" in any wording: immediately (your standing answer, 2026-12-05)
AVAILABILITY = re.compile(r"when (are|would|will|could) you (be )?(available|able to (start|join))|when can you (start|join)|"
                          r"earliest (possible )?(start|joining|date|you can)|how soon|date available|available (from|date)|"
                          r"(joining|start(ing)?) (date|availability)|date of joining|availability( to (join|start))?|"
                          r"when (do|could) you (want to )?(start|join)|available to (start|join)( from| on| by)?\s*\??$", re.I)
YES_NO_START = re.compile(r"^\s*(are|can|will|would|could|do|is) (you|it)\b", re.I)
# being considered for other / future roles (yes) vs marketing messages (no)
FUTURE_ROLES = re.compile(r"future (recruit\w*|job |hiring )?(opportunit|openings?|roles?|positions?|recruit|processes)|"
                          r"consider(ed)? (me )?for (other|future)|talent (community|pool|network)|"
                          r"keep my (profile|resume|cv|application|details) on file|other (job )?openings", re.I)
MARKETING = re.compile(r"newsletter|marketing|promotion|text messages?|\bsms\b|whatsapp|product (news|updates)", re.I)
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


def _norm_org(name: str) -> str:
    """"VISWAM.AI (Swecha)" -> "viswam ai": the name without its bracketed part, for comparing organisations."""
    return re.sub(r"[^a-z0-9]+", " ", str(name).split("(")[0].lower()).strip()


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
        self.has_scale_box = False
        self.section_level: dict[str, str] = {}
        self.blocks: dict[str, tuple[str, int]] = {}

    CORE_SKILLS = ["Python", "Machine Learning", "Deep Learning", "Artificial Intelligence", "Generative AI", "LLM",
                   "Data Science", "Data Structures", "Algorithms"]  # true for you, though not listed as tools

    def _skills_for_job(self) -> list[str]:
        """Your real skills (profile), the ones this job's description asks for first, then your strongest."""
        sk = self.raw.get("skills") or {}
        langs = sk.get("languages") or {}
        design = (self.job.role_family or "") in ("graphic_designer", "ui_ux_designer")
        groups = (["design"] if design else []) + ["ai_ml", "backend_data", "frontend", "tools", "fundamentals"]
        pool = [*langs.get("strong", []), *self.CORE_SKILLS, *langs.get("comfortable", [])]
        for g in groups:
            pool += [x for x in (sk.get(g) or []) if isinstance(x, str)]
        if design:
            pool = [x for x in (sk.get("design") or []) if isinstance(x, str)] + pool
        names: list[str] = []
        for x in pool:  # "TensorFlow/Keras" -> both; "Data Structures & Algorithms (200+ …)" -> plain names
            x = re.sub(r"\s*\(.*?\)", "", x).strip()
            parts = re.split(r"\s*/\s*", x) if x == "TensorFlow/Keras" else re.split(r"\s+&\s+", x)
            names += [p for p in parts if p]
        seen, uniq = set(), []
        for n in names:
            if n.lower() not in seen:
                seen.add(n.lower())
                uniq.append(n)
        text = f"{self.job.title} {self.job.description}".lower()
        asked = [n for n in uniq if len(n) > 1 and  # "R" / "C" alone would match "R&D", "C-suite"
                 re.search(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9+#&-])", text)]
        return list(dict.fromkeys(asked + uniq))[:20]

    def _college(self) -> tuple[str, str, str]:
        """Your college from the profile: ("X University", "X", the full name), e.g. from "X University, City (…)"."""
        full = str(self.edu.get("institution") or "").strip()
        short = full.split(",")[0].split("(")[0].strip()
        return short, (short.split()[0] if short else ""), full

    def ai_choose(self, f: Field) -> Answer | None:
        """No saved answer or profile rule fits this list's real options: let the AI pick what's true for you."""
        label = f.clean_label
        if not self.writer or not f.options or SENSITIVE.search(label) or NO_AI.search(label):
            return None
        picks = self.writer.choose(label, f.options, self.job, multi=f.kind == "checkbox_group")
        self.ai_calls = self.writer.calls
        if not picks:
            return None
        return Answer(picks if f.kind == "checkbox_group" else picks[0], "ai", "Chosen by AI from your profile: check it")

    @staticmethod
    def _no_ai(label: str) -> bool:
        """Site warnings, search boxes and place boxes ("Primary location") never get AI-written text."""
        return bool(NO_AI.search(label) or (NO_AI_PLACE.search(label) and not QUESTIONISH.search(label)))

    def see(self, fields: list[Field]) -> None:
        """Look at the whole form first: a Middle name field changes what goes in First name."""
        self.has_middle = self.has_middle or any(MIDDLE.search(f.clean_label) for f in fields)
        self.has_scale_box = self.has_scale_box or any(SCALE.search(f.clean_label) and not FOUR_SCALE.search(f.clean_label)
                                                        for f in fields)
        # which school level each repeated block is: its heading, else what its Education Type shows, else order
        prev: list[str] = []
        for f in fields:
            sec = (f.section or "").strip()
            if not sec:
                continue
            b = BLOCK.match(sec)
            if b:
                word = b.group(1).lower()
                kind = "edu" if word == "education" else "lang" if word.startswith("language") else \
                    "web" if word.startswith("website") else "work"
                self.blocks[sec] = (kind, int(b.group(2)))
                if kind == "edu" and int(b.group(2)) >= 2:  # Education 2, 3: your 12th, then 10th
                    self.section_level.setdefault(sec, "12" if int(b.group(2)) == 2 else "10")
                if kind != "edu" or int(b.group(2)) == 1:
                    continue
            lvl = "12" if LEVEL_12.search(sec) else "10" if LEVEL_10.search(sec) else None
            if not lvl and re.search(r"education (type|level)|qualification", f.clean_label, re.I) and f.value:
                lvl = "12" if LEVEL_12.search(f.value) else "10" if LEVEL_10.search(f.value) else None
            if lvl:
                self.section_level.setdefault(sec, lvl)
            elif PREVIOUS_EDU.search(sec) and sec not in prev:
                prev.append(sec)
        free = [lv for lv in ("10", "12") if lv not in self.section_level.values()]
        for sec, lvl in zip([s for s in prev if s not in self.section_level], free):
            self.section_level[sec] = lvl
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
        block = self._block(f, label)
        if block is not None:
            return block
        level = self._school_level(f, label)
        if level:  # a 10th / 12th block: only your school records answer it, never your degree's answers
            return self._school(f, label, level)
        if NAME_FIELD.search(label):  # your name comes from the profile, never from older typed answers
            rule = self._rules(f, label)
            if rule is not None:
                return rule
        if f.kind == "checkbox" and NOT_EMPLOYED.search(label):
            return Answer(True, "profile", "You're a student, not currently employed")
        if self.not_employed_box and f.kind != "checkbox" and CURRENT_JOB.search(label):
            return Answer("SKIP", "profile", "Left blank: you ticked 'not currently employed'")
        # per-company essays and per-country visa questions are never answered from one saved answer
        banked = None if never_banked(label) else tracker.known_answer(self.session, label)
        if banked is not None:
            return Answer(banked, "answer_bank")
        rule = self._rules(f, label)
        if rule is not None:
            return rule
        if self.writer and f.kind in ("text", "textarea") and len(label) > 12 and not self._no_ai(label):
            text = self.writer.write(label, self.job, f.maxlength, long=f.kind == "textarea")
            self.ai_calls = self.writer.calls
            if text:
                return Answer(text, "ai")
        return None

    # ------------------------------------------------------------------ helpers

    def _study_progress(self) -> tuple[int, int]:
        """(year of study 1-4, semester 1-8) today, from when your degree started."""
        y, _, m = str(self.edu.get("start")).partition("-")
        today = date.today()
        months = (today.year - int(y)) * 12 + today.month - int(m or 8)
        return max(1, min(months // 12 + 1, 4)), max(1, min(months // 6 + 1, 8))

    def _skill_rating(self, f: Field, L: str) -> Answer | None:
        """"Rate your Python skills (1-5)": strong / comfortable / familiar in your profile, scaled to the options."""
        if not re.search(r"\brate (your|yourself)|rating (in|for|of)|proficiency (in|level|with)|"
                         r"how (good|proficient|comfortable|strong) are you (in|with|at)|skill level", L):
            return None
        sk = self.raw.get("skills") or {}
        langs = sk.get("languages") or {}
        level = None
        for name, lv in [*((n, "strong") for n in langs.get("strong", [])),
                         *((n, "comfortable") for n in langs.get("comfortable", [])),
                         *((n, "familiar") for n in langs.get("familiar", []))]:
            if re.search(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z0-9+#])", L):
                level = lv
                break
        if level is None:
            others = [x for k, v in sk.items() if k not in ("languages", "soft", "never_claim") and isinstance(v, list)
                      for x in v]
            if any(re.search(rf"(?<![a-z0-9]){re.escape(str(x).lower())}(?![a-z0-9+#])", L) for x in others):
                level = "comfortable"
        if level is None:
            return None
        share = {"strong": 0.8, "comfortable": 0.6, "familiar": 0.4}[level]
        nums = sorted({int(o) for o in f.options if str(o).strip().isdigit()})
        if nums:
            return Answer(str(min(nums, key=lambda n: abs(n - round(share * nums[-1])))), "profile",
                          f"Self-rating from your profile ({level})")
        words = {"strong": ["Advanced", "Proficient", "Expert"], "comfortable": ["Intermediate", "Good"],
                 "familiar": ["Beginner", "Basic", "Elementary"]}[level]
        m = re.search(r"\((\d+)\s*-\s*(\d+)\)|out of (\d+)", L)
        if m and f.kind in ("text", "number"):
            top = int(m.group(2) or m.group(3))
            return Answer(str(round(share * top)), "profile", f"Self-rating from your profile ({level})")
        return Answer(words, "profile", f"Self-rating from your profile ({level})") if f.kind != "text" else None

    def _block(self, f: Field, label: str) -> Answer | None:
        """A field inside a numbered block (Workday's "Work Experience 2", "Education 1", "Language 3")."""
        kind_n = self.blocks.get((f.section or "").strip())
        if not kind_n:
            return None
        kind, n = kind_n
        L = label.lower().strip(" *:")
        P = lambda v, note=None: Answer(v, "profile", note)  # noqa: E731
        date = DATE_PART.match(L)
        part_of = (lambda m: m.group(2)) if date else (lambda m: (DATE_FMT.search(L) or [None, None])[1])
        if not date and f.kind in ("text", "date") and (whole := DATE_WHOLE.match(L)):
            date = whole  # from / to; the whole date in one box, in the format the box shows (MM/YYYY by default)

        def when(ym: Any, part: str | None) -> Answer | None:
            y, _, m = str(ym or "").partition("-")
            if not y:
                return None
            if part is None or part.lower() not in ("month", "year"):  # the whole date in one box
                mm = f"{int(m):02d}" if m.isdigit() else "01"
                fmt = (part or "mm/yyyy").lower()
                if f.kind == "date":
                    return P(f"{y}-{mm}-01")
                if fmt.startswith("yyyy") and "mm" not in fmt:
                    return P(y)
                return P(fmt.replace("yyyy", y).replace("mm", mm).replace("dd", "01"))
            if part == "year":
                return P(y)
            return P(f"{int(m):02d}") if m.isdigit() and f.kind in ("text", "number") else \
                (P(MONTHS[int(m) - 1]) if m.isdigit() else None)

        if kind == "work":
            jobs = self.raw.get("experience") or []
            if n > len(jobs):
                return None
            e = jobs[n - 1]
            if f.kind == "checkbox" and re.search(r"current(ly)?|present|still", L):
                return P(e.get("end") is None)
            if date:
                start = date.group(1).startswith(("from", "start"))
                if not start and e.get("end") is None:
                    return Answer("SKIP", "profile", "You still work here")
                return when(e.get("start" if start else "end"), part_of(date))
            if re.search(r"description|responsibilit|duties|summary|achievements", L):
                return P("\n".join(f"- {b}" for b in e.get("bullets") or []))
            if re.search(r"^(job )?title$|^position|^role$|designation", L):
                return P(str(e.get("title", "")).split(" (")[0])
            if re.search(r"^company|employer|organi[sz]ation", L):
                return P(e.get("organization", ""))
            if re.search(r"^location|^city", L):
                return P(f"{e['location']}, India") if e.get("location") else None
            return None
        if kind == "edu":
            if n != 1:
                return None  # Education 2 / 3: your 12th / 10th, answered from your school records
            if re.search(r"school|university|college|institut", L):
                short, core, full = self._college()
                if f.kind in ("combobox", "select"):
                    return P({"type": core, "want": [short, core, full], "fallback": "Other"})
                return P(short)
            if re.search(r"^degree|qualification", L):
                return P(["Bachelor of Technology", "B.Tech", "BTech", "Bachelor's Degree", "Bachelors",
                          "Bachelor of Engineering", "Bachelor's", "Bachelor"])
            if re.search(r"field of study|major|discipline|speciali[sz]ation|branch|stream", L):
                # your pick on Workday (2026-12-05): Computer Engineering, then the closest other names
                want = ["Computer Engineering", "Computer Science and Engineering", "Computer Science", "Data Science"]
                return P({"type": "Computer", "want": want}) if f.kind == "combobox" else \
                    P(want if f.kind == "select" else "Computer Science and Engineering (Data Science)")
            if re.search(r"gpa|grade|result|cgpa|score", L):
                cg = self.edu.get("cgpa")
                if cg is None:
                    return None
                return P(f"{float(cg) / float(self.edu.get('cgpa_scale') or 10) * 4:.2f}" if FOUR_SCALE.search(L)
                         else str(cg))
            if date:
                return when(self.edu.get("start" if date.group(1).startswith(("from", "start")) else "end"), part_of(date))
            return None
        if kind == "web":  # Workday's "Websites": your portfolio first, then GitHub, LinkedIn
            links = [u for u in (self.ident.links.portfolio, self.ident.links.github, self.ident.links.linkedin) if u]
            return P(links[n - 1]) if n <= len(links) and re.search(r"url|website|link|address", L) else None
        # languages you speak
        langs = self.raw.get("spoken_languages") or []
        if n > len(langs):
            return None
        lg = langs[n - 1]
        level = str(lg.get("level") or "").lower()
        if f.kind == "checkbox" and re.search(r"fluent|native", L):
            return P(level in ("fluent", "native"))
        if re.search(r"^language$|^language name|which language", L):
            return P([lg["language"]])
        if re.search(r"comprehension|reading|speaking|writing|overall|proficiency|level|fluency", L):
            top = ["Native", "Native or bilingual", "Fluent", "Advanced", "Expert", "Proficient"]
            wants = top if level == "native" else top[2:] if level == "fluent" else ["Intermediate", "Conversational"]
            chosen = str(lg.get("proficiency") or "").strip()
            if chosen.lower() in ("max", "highest", "top"):  # the highest level the list offers (English)
                wants = ["Native or bilingual", "Native", "Expert", "Fluent", "Advanced", "Proficient"]
            elif chosen:  # the level you chose for this language (Advanced for Hindi and Telugu)
                wants = [chosen, *wants]
            return P(wants)
        return None

    def _school_level(self, f: Field, label: str) -> str | None:
        if SCHOOL_WORDS.search(label) and not re.search(
                r"experience|work|salary|ctc|stipend|notice|days|weeks|months|hours|\bage\b|employ|lpa|\+", label, re.I):
            if re.search(r"diploma", label, re.I) and not re.search(r"12|xii|hsc|intermediate|secondary|puc", label, re.I):
                return "diploma"
            if LEVEL_12.search(label):
                return "12"
            if LEVEL_10.search(label):
                return "10"
        return self.section_level.get((f.section or "").strip())

    def _school(self, f: Field, label: str, level: str) -> Answer | None:
        if level == "diploma":  # you didn't do a diploma (12th instead)
            return Answer("N/A", "profile", "No diploma: you did 12th") if f.required and f.kind in ("text", "textarea") \
                else (Answer("No", "profile") if f.kind in ("radio", "select") and re.search(r"^(do|have|did) you", label, re.I)
                      else None)
        s = (self.raw.get("school") or {}).get(f"class_{level}") or {}
        if not s:
            return None
        L = label.lower()
        P = lambda v, note=None: Answer(v, "profile", note)  # noqa: E731
        if re.search(r"education (type|level)|qualification|^level|course", L):
            return P(["10th", "SSC", "Class X", "Class 10", "Secondary", "Matriculation"] if level == "10" else
                     ["12th/Diploma", "12th", "HSC", "Intermediate", "Class XII", "Class 12", "Senior Secondary",
                      "Higher Secondary"])
        if re.search(r"percentage ?/ ?c?gpa|c?gpa ?/ ?percentage|(grading|marking|score|marks|result) (system|type)", L):
            return P(["Percentage", "Marks", "Percent"])
        if re.search(r"year|passing|completion|graduat", L):
            year = str(s.get("year") or "")[-4:]
            return P([year]) if f.kind in ("select", "combobox", "radio") else P(year) if year else None
        if re.search(r"percent|marks|score|aggregate|result", L) and s.get("percentage") is not None:
            pct = s["percentage"]
            return P(str(int(pct)) if float(pct).is_integer() else str(pct))
        if re.search(r"board", L) and s.get("board"):
            full = {"CBSE": "Central Board of Secondary Education",
                    "ISC": "Council for the Indian School Certificate Examinations",
                    "ICSE": "Council for the Indian School Certificate Examinations"}.get(s["board"])
            return P([s["board"]] + ([full, "CISCE"] if full and s["board"] in ("ISC", "ICSE") else [full] if full else []))
        if re.search(r"school|institut|college", L) and s.get("school"):
            return P(s["school"])
        return None  # e.g. a CGPA box for a school you have a percentage for: left to you

    def _country_in(self, label: str) -> str | None:
        low = label.lower()
        for name, code in COUNTRIES.items():
            key = name.strip()
            if key in ("us", "uk", "eu"):  # "in the US?" yes; "contact us" / "join us" no
                if re.search(rf"\b(the|in|to|within) {key}\b", low):
                    return code
            elif re.search(rf"(?<![a-z]){re.escape(key)}(?![a-z])", low):
                return code
        return None

    def _job_country(self, label: str) -> str:
        """The country the question (or else the job) is about: "India", "United States" or "other"."""
        from app.filters import country_of

        c = self._country_in(label)
        if c:
            return {"india": "India", "us": "United States"}.get(c, "other")
        return country_of(self.job.location) if self.job.location else ("India" if self.job.is_india else "other")

    def _needs_auth(self, label: str) -> bool:
        """Sponsorship questions use needs_sponsorship; plain visa questions use needs_visa (profile, by country).
        US (your answer, 2026-11-28): no company sponsorship needed, but a visa is."""
        from app.filters import needs_sponsorship, needs_visa

        country = self._job_country(label)
        if re.search(r"sponsor", label, re.I):
            return needs_sponsorship(self.p, country)
        return needs_visa(self.p, country)

    def _auth_note(self, label: str, needs: bool) -> str:
        country = self._job_country(label)
        kind = "sponsorship" if re.search(r"sponsor", label, re.I) else "a visa"
        return f"{'Needs' if needs else 'No'} {kind} for {country if country != 'other' else 'this country'} (your profile)"

    def _authorized(self, label: str) -> bool:
        c = self._country_in(label)
        return c == "india" if c else self.job.is_india

    def _pay(self, f: Field, label: str) -> str:
        t = self.p.targeting
        lpa_label = bool(re.search(r"lpa|lakh|lac", label, re.I))
        numeric = f.kind == "number"
        annual = bool(re.search(r"annual|yearly|per annum|\bctc\b|lpa|lakh", label, re.I))
        if re.search(r"stipend|per month|monthly", label, re.I):
            amount = t.min_stipend_inr_per_month or 15000
            return str(amount) if numeric else f"₹{amount:,} per month (negotiable)"
        # your expected salary for every job (2026-11-30: "6 LPA for all, negotiable"); 600000 where only digits fit
        lpa = float(self.forms.get("expected_salary_lpa") or t.min_ctc_lpa or 3)
        if lpa_label:
            return f"{lpa:g}"
        if numeric or re.search(r"\b(in )?(numbers?|numeric|digits|figures)\b|amount|in (inr|rupees)|\(inr\)|₹", label, re.I):
            return str(int(lpa * 100000))
        return f"₹{lpa:g} LPA (negotiable)"

    # ------------------------------------------------------------------ rules

    # ------------------------------------------------------------------ generic questions (2026-11-28 sweep)
    YES = ["Yes", "Yes, I am", "I am", "I confirm", "Confirmed", "I understand", "I agree", "I acknowledge", "True"]
    NO = ["No", "No, I am not", "I am not", "False"]

    def _yn(self, f: Field, flag: bool | None, note: str | None = None) -> Answer | None:
        """A yes/no fact, in whatever shape the field takes (tick box, Yes/No list, text)."""
        if flag is None:
            return None
        if f.kind == "checkbox":
            return Answer(bool(flag), "profile", note)
        plain = not f.options or any(re.match(r"\s*(yes|no)\b", o, re.I) for o in f.options)
        if plain:  # a Yes/No question (or options not seen yet): plain Yes / No
            return Answer("Yes" if flag else "No", "profile", note)
        return Answer(self.YES if flag else self.NO, "profile", note)  # "Confirmed", "I understand"…

    def _grad_term(self) -> tuple[str, int] | None:
        month, year = _month_year(self.edu.get("end"))
        if not year:
            return None
        m = MONTHS.index(month) + 1 if month in MONTHS else 5
        season = "spring" if m <= 5 else "summer" if m <= 8 else "fall"
        return season, int(year)

    @staticmethod
    def _range_option(options: list[str], value: float) -> str | None:
        """The option whose range ("2.8 - 3.0", "3.4 or above", "2.4 or below") holds value."""
        for o in options:
            nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", o.replace("4.0", "").replace("out of", ""))]
            low = o.lower()
            if len(nums) >= 2 and nums[0] <= value <= nums[1] + 0.099:
                return o
            if len(nums) == 1 and (("below" in low or "less" in low) and value <= nums[0] or
                                   ("above" in low or "more" in low or "+" in low) and value >= nums[0]):
                return o
        return None

    def _all_skill_names(self) -> list[str]:
        out: list[str] = []
        def add(x: Any) -> None:
            if isinstance(x, dict):
                for k, v in x.items():
                    if k not in ("never_claim", "soft"):
                        add(v)
            elif isinstance(x, list):
                for v in x:
                    add(v)
            elif isinstance(x, str) and 1 < len(x) <= 40:
                out.extend(p.strip() for p in re.split(r"[/(),]", x) if len(p.strip()) > 1)
        add(self.raw.get("skills") or {})
        return out

    def _family_works_here(self) -> bool:
        co = _norm_org(self.job.company or "")
        return bool(co) and any(_norm_org(x) and (_norm_org(x) in co or co in _norm_org(x))
                                for x in self.forms.get("family_employers") or [])

    def _past_orgs(self) -> list[str]:
        return [str(e.get("organization") or "") for e in (self.raw.get("experience") or []) if isinstance(e, dict)]

    def _generic(self, f: Field, label: str) -> Answer | None:  # noqa: C901, PLR0911, PLR0912
        """Common screening questions answered from your profile, for tick boxes, lists and text alike."""
        low = label.lower().strip()
        q, opt = (low.rsplit(" — ", 1) + [""])[:2] if " — " in low else (low, "")
        opt = opt.strip(" ?")
        box_option = f.kind == "checkbox" and opt not in ("", "on")
        P = lambda v, note=None: Answer(v, "profile", note)  # noqa: E731
        i, links = self.ident, self.ident.links
        opts_text = " ".join(f.options).lower()

        # "Have you worked for any of the following companies? (multi select)": only your real past organizations
        if f.kind == "checkbox_group" and f.options and re.search(
                r"(worked|employed|been employed)( previously)? (for|at|with) any of the following|previously (worked|employed)", q):
            mine = [o for o in f.options if any(_norm_org(o) and _norm_org(o) in _norm_org(org) or _norm_org(org) in _norm_org(o)
                                                 for org in self._past_orgs() if _norm_org(org))]
            return P(mine) if mine else Answer("SKIP", "profile", "None of these are past employers: left unticked")
        # when you can start: immediately ("Are you available to start immediately?" stays a plain Yes)
        # (not the start / end date of a degree or a past job: "Start date year", Greenhouse's start-year--0 boxes)
        if AVAILABILITY.search(q) and not re.search(r"notice period|shift|weekend|travel|overtime|interview|hours|"
                                                    r"\b(month|year|day)\W*$", q) \
                and not (f.id and re.search(r"(start|end)[-_](date|year|month)|--\d+$|-\d+$", f.id)) \
                and not (f.section or "").strip():
            if YES_NO_START.search(q) and not re.search(r"^\s*(when|how|what)", q):
                return self._yn(f, True, "Available immediately")
            if f.kind == "date":
                return P(date.today().isoformat(), "Available immediately")
            if f.kind == "number" or re.search(r"\bin (days|weeks)\b|\(days\)|number of days", q):
                return P("0", "Available immediately")
            if f.kind in ("text", "textarea"):
                return P("Immediately", "Available immediately")
            return P(["Immediately", "Immediate", "Immediate joiner", "As soon as possible", "0"], "Available immediately")
        # recruitment agencies: you apply yourself, never through one
        if re.search(r"\bagency\b", q) and re.search(r"your (full )?name", q) and f.kind in ("text", "textarea"):
            return P(f"{i.full_name}; agency: N/A", "You're applying directly, not through an agency")
        if f.options and any(re.search(r"agenc|recruit(er|ment) (firm|company)|third[- ]party", o, re.I) for o in f.options):
            direct = [o for o in f.options if re.search(r"direct|myself|on my own|no agency|not .{0,25}agency|individual candidate", o, re.I)
                      and not re.search(r"through an? (recruit|agenc)|via an? ", o, re.I)]
            if direct:
                return P(direct[0], "You're applying directly, not through an agency")
        # export control (citizen of Cuba, Iran, North Korea, Syria?): you're an Indian citizen only
        if SANCTIONED.search(q) and f.kind != "text":
            return P("No", "You're an Indian citizen")
        if re.search(r"board of directors", q) and re.search(r"(are|do|have|will) you|serving|plans? to", q):
            return P("No")
        if re.search(r"(been )?(terminated|fired|dismissed|discharged)|asked to resign", q) and \
                re.search(r"have you|were you|ever", q):
            return P("No")

        # one tick box per option: "What pronouns do you use? — He/him", "Degree Type — Master's"
        if box_option:
            if "pronoun" in q:
                return P(opt.replace(" ", "") == (i.pronouns or "he/him").replace(" ", "").lower())
            if re.search(r"degree (type|level)|program type|degree.{0,20}pursuing|level of (study|education)", q):
                return P(bool(re.search(r"bachelor|undergrad|b\.?\s?tech|\bbe\b|\bbs\b", opt)))
            if re.search(r"which terms?|term\(s\)", q):
                return P(True, "Available for any term")
            if re.search(r"locations?.{0,60}(relocat|interested)|relocat.{0,60}locations?", q):
                return P(True, "Willing to relocate")
            if re.search(r"still (a )?student", opt + " " + q):
                return P(True)
            return None
        if re.search(r"still (a )?student", q):
            return self._yn(f, True)
        if re.search(r"sponsor|\bvisa\b", q):
            return None  # the country rule handles these

        # work authorization: true only where you're authorized (India); the country is the question's or the job's
        if re.search(r"(authori[sz]ed|authori[sz]ation|eligible|legally (allowed|permitted|able)|right|permitted) to work|"
                     r"work authori[sz]ation|lawfully", q):
            return self._yn(f, self._authorized(q), "Authorized to work in India only")
        # SMS / text-message updates: optional, declined ("Phone: Yes/No I consent to SMS" too)
        if re.search(r"\bsms\b|text messages?|text/sms", q + " " + opts_text) and re.search(
                r"consent|allow|receive|updates|opt|agree|phone", q + " " + opts_text):
            return self._yn(f, False, "Optional SMS updates: declined")
        if re.search(r"at least 18|over (the age of )?18|18 years (of age|or older)|of legal (working )?age", q):
            try:
                dob = date.fromisoformat(str(self.ident.date_of_birth)) if self.ident.date_of_birth else None
            except ValueError:
                dob = None
            return self._yn(f, None if dob is None else (date.today() - dob).days >= 18 * 365 + 4)
        # follow-ups to the questions below ("If yes, what is your relationship with this individual? Enter N/A if not
        # applicable"): they're all No for you, so N/A
        if re.search(r"^if (yes|so)\b", q) and re.search(r"relationship|relative|individual|official|institution name|"
                                                        r"family member|position (they|he|she) hold", q) \
                and f.kind in ("text", "textarea"):
            return P("N/A", "You have no such relative")
        # your family and officials / senior executives (you told the app: none, 2026-11-30)
        if re.search(r"relative|family member|immediate family|related to|close personal relationship|spouse|parent", q) and \
                re.search(r"(government|public|state|foreign) official|politic|state-(owned|controlled)|senior (level|commercial) "
                          r"person|c-?level|c-?suite|chief .{0,20}officer|senior (leader|executive|investment officer)|"
                          r"board of directors|such (a )?position|holding such", q):
            return self._yn(f, False)
        if re.search(r"(are|were) you (a |an )?(current |former )?(government|public) official|employed by the u\.?s\.? "
                     r"federal government|government official in the last|political appointee", q):
            return self._yn(f, False)
        # skills you've used ("Have you previously worked with Python?"): yes for anything in your profile's skills
        if re.search(r"(have|did|do) you (ever |previously |already )?(worked|work|used|use|built|coded|programmed) "
                     r"(with|on|using|in)\b|(have|do) you (any )?(prior |previous )?experience (with|in|using)", q) \
                and f.kind not in ("text", "textarea"):
            skills = self._all_skill_names()
            if any(re.search(rf"(?<![a-z0-9]){re.escape(k.lower())}(?![a-z0-9+#])", q) for k in skills):
                return self._yn(f, True, "It's in your skills")
        # where you live, from your profile ("Are you located in US?" -> No when you live in India)
        m = re.search(r"(are you|do you) (currently )?(located|based|living|live|residing|reside|staying) (in|within) "
                      r"(the )?(?P<place>[a-z .,/&-]{2,40}?)\s*\??$", q)
        if m and f.kind not in ("text", "textarea"):
            place = m.group("place")
            home = f"{i.city or ''} {i.state or ''} {i.country or ''}".lower()
            here = any(w and w in place for w in home.split()) or ("india" in place and "india" in home)
            if not here and any(re.search(r"relocat", o, re.I) for o in f.options):
                return P(["No, but I am willing to relocate", "No, but willing to relocate", "Willing to relocate", "No"],
                         "You don't live there, but you're open to relocating")
            return self._yn(f, here, f"You live in {i.city}, {i.country}")
        # --- you're a fresher (2026-12-05: "obviously i havent worked for any company yet")
        family_here = self._family_works_here()
        # your relatives work only at the companies listed in form_fields.family_employers (private profile)
        if re.search(r"relative|family member|immediate family|spouse|related to|household", q) and \
                re.search(r"employ|work(s|ing)?\b|staff|position at|job at", q) and \
                not re.search(r"official|government|politic|public body|state-owned|conflicts? of interest", q):
            if re.search(r"competitor|customer|supplier|vendor|business partner|client", q):
                return self._yn(f, False, "Your family doesn't work at its competitors, customers or suppliers")
            named = [x for x in self.forms.get("family_employers") or [] if _norm_org(x) and _norm_org(x) in _norm_org(q)]
            about_here = family_here and re.search(r"this company|our company|\bus\b|\bhere\b|our (organi[sz]ation|firm)|"
                                                   + re.escape(_norm_org(self.job.company or "x")), _norm_org(q))
            if named or about_here:
                return self._yn(f, True, "A family member works there (your profile: family_employers)")
            return self._yn(f, False, "No relatives work there")
        # government / public bodies: you've never worked for or served in one
        if re.search(r"(employed|worked|served|serving|serve|held|hold|position|appointed) .{0,80}(government|public "
                     r"(body|institution|sector|office|agency|entity)|regulatory|state-owned|state or local|federal)", q):
            return self._yn(f, False, "You've never worked for or served in a government or public body")
        # conflicts of interest: outside work, financial interests, business ties (none, unless your family works there)
        if re.search(r"conflicts? of interest|engaging in any of the above|outside (employment|business|work)|"
                     r"financial interest|business (relationship|interest)s? with|ownership interest|"
                     r"(own|hold) (any )?(shares|stock|equity) in", q) and f.kind not in ("text", "textarea"):
            if family_here and re.search(r"family|relative|personal relationship", q):
                return None  # your family works at this company: you answer this one
            return self._yn(f, False, "No conflicts of interest")
        # employee / former employee of this company or its group
        if not re.search(r"\bworked (with|on|using|in)\b|\bused\b|experience (with|in)", q) and \
                re.search(r"(are you|is she|is he) (an? )?(existing|current|former|ex-?|past) .{0,40}(employee|staff|"
                          r"worker|intern|contractor)|(currently|presently) (an? )?employ(ee|ed)|are you a current .{0,40}employee|employee of (a|an|any) |"
                     r"(have you|ever) (ever )?worked (at|for) .{0,40}(past|before|previously)|worked at .{0,40} in the past|"
                     r"(have you|were you) (ever )?(been )?(employed|engaged|associated) (by|with|at)|"
                     r"(currently|formerly|previously) (or (formerly|previously) )?(have been |been )?(associated|employed|worked)|"
                     r"(former|ex-?) ?(employee|intern|contractor) (of|at)", q):
            orgs = [o.lower() for o in self._past_orgs() if o]
            hit = any(re.search(rf"\b{re.escape(w)}\b", q) for o in orgs for w in o.replace("(", " ").split() if len(w) > 3)
            return self._yn(f, hit)
        if re.search(r"(personal )?relationship with (a |an |any )?(current )?.{0,40}employee", q):
            return self._yn(f, False)

        # where you'll work: you're willing to relocate and work from any office
        lives_there = None
        if re.search(r"currently (based|located|living|reside) in the (united states|us|usa)|reside in the (us|united states)", q):
            lives_there = False
        elif re.search(r"(reside|live) (in|within|near).{0,60}(commut|location|distance)|within commut", q) and \
                not re.search(r"willing|relocat", q):
            here = (i.city or "").lower()
            lives_there = bool(here) and here in (self.job.location or "").lower()
        if lives_there is not None:
            if lives_there or f.kind == "checkbox":
                return self._yn(f, lives_there)
            # you don't live there, but you'll move (2026-11-29: "say im open to relocation")
            if f.kind in ("text", "textarea"):
                return P("No, but I'm open to relocating", "Open to relocation")
            return P(["No, but I am willing to relocate", "Willing to relocate", "No, but willing to relocate",
                      "Open to relocation", "No"], "Open to relocation")
        # relocation to a job in your own city: nothing to move (2026-11-30: "open for all other locations than
        # Hyderabad because I live in Hyderabad")
        here = (i.city or "").lower()
        if re.search(r"relocat", q) and here and here in (self.job.location or "").lower():
            if f.kind in ("text", "textarea"):
                return P(f"Not needed: I already live in {i.city}", "You live in the job's city")
            if f.kind == "checkbox":
                return P(True)
            return P(["Not applicable", "N/A", "NA", "I already live", "Already located", "Already based", "Local", "Yes"],
                     "You live in the job's city")
        if re.search(r"which .{0,30}office.{0,30}prefer|ideal work location|preferred office", q) and f.options:
            return P(["No preference", "Either", "Any", "Open to any", "Flexible"])
        if re.search(r"in[- ]office|in-person|on-?site|work (from|in|at) (our|the) .{0,60}(office|hq|headquarters)|"
                     r"(\d|three|four|five) (days|times) (per|a) week|anchor days|relocat|open to .{0,30}location|"
                     r"proximity to our|work from office|office attendance", q):
            return self._yn(f, True, "Willing to relocate and work from the office")

        # availability (you can start immediately, any duration)
        if re.search(r"(can you|able to|could you) join (us )?immediately|join immediately", q):
            return self._yn(f, True)
        terms = re.findall(r"(spring|summer|fall|autumn|winter) (\d{4})", q)
        if terms and re.search(r"graduat|complete (my|your|the) degree|degree completion|finish (my|your) degree", q):
            gt = self._grad_term()
            return self._yn(f, bool(gt) and any((s.replace("autumn", "fall"), int(y)) == gt for s, y in terms))
        if re.search(r"commit to (this|the) internship|how long .{0,40}(commit|available)", q):
            return P("Flexible: available for any duration, starting immediately") if f.kind in ("text", "textarea") \
                else P(["6 months", "Flexible", "Any", "3-6 months", "3 months"])
        if re.search(r"(are you|i am|confirm (my|your)) avail(able|ability)|able to work (an average of )?\d+ hours|"
                     r"available to (begin|start|participate|work)", q):
            return self._yn(f, True, "Available any time, any duration")

        # education
        if re.search(r"(currently )?pursuing (a |an )?(bachelor|master|ph\.?d|degree)|degree are you pursuing|"
                     r"current program type", q):
            if f.options:
                return P(["Bachelor's Degree", "Bachelor's", "Bachelor", "Undergraduate", "B.Tech", "Bachelors"])
            return self._yn(f, True)
        if re.search(r"^(college|university|school)( or (college|university))?$|college or university|"
                     r"(university|college) (do )?you (currently )?attend|which (college|university|school)", q):
            short, core, full = self._college()
            if not short:
                return None
            return P({"type": core, "want": [short, core, full], "fallback": "Other"}) if f.kind == "combobox" else P(short)
        if re.search(r"gpa|grade point", q) and re.search(r"4\.0|/ ?4\b|out of 4", opts_text):
            cg, scale = self.edu.get("cgpa"), self.edu.get("cgpa_scale", 10)
            if cg is None:
                return None
            pick = self._range_option(f.options, float(cg) / float(scale) * 4)
            return P([pick]) if pick else None
        if re.search(r"(fluent|speak).{0,40}other than english|languages?.{0,30}fluent", q):
            langs = [x["language"] for x in (self.raw.get("spoken_languages") or []) if x.get("language") != "English"]
            return P(langs if f.kind in ("checkbox_group", "combobox", "select") else ", ".join(langs)) if langs else None

        # you and your work
        if re.search(r"^(preferred )?first (and|&) last name$|^(your )?(full )?name \(first (and|&) last\)$", q):
            return P(i.full_name)
        if re.search(r"last working day|last day (at|in|with) (your )?(previous|current|last)", q):
            return P("Not applicable (student, no previous job)") if f.kind in ("text", "textarea") else P(["N/A", "Not applicable"])
        if re.search(r"where have you (most )?recently worked|most recent (employer|company|job)", q):
            exp = (self.raw.get("experience") or [{}])[0]
            title = re.sub(r"\s*\(.*?\)", "", str(exp.get("title") or "")).strip()
            return P(f"{exp.get('organization')}, {title}" if title else str(exp.get("organization"))) \
                if exp.get("organization") else None
        if re.search(r"(total|overall|relevant|work) (work )?experience (in|as) (a )?similar", q):
            return P("0 years (fresher; internship experience only)") if f.kind in ("text", "textarea") else \
                P(["Fresher", "0", "0-1", "Less than 1 year", "None", "0 years"])
        if re.search(r"desired (total )?compensation|compensation expectations?|expected (total )?compensation", q):
            return P(self._pay(f, label))
        if re.search(r"have you (added|included|attached) (the |a |your )?portfolio", q):
            return self._yn(f, bool(links.portfolio))
        if re.search(r"link on your resume to (samples|projects)|demonstrated experience in the specified discipline", q):
            return self._yn(f, True)
        m = re.search(r"(experience (with|in|using)|built .{0,40}(using|with)) (an? )?([a-z0-9.+#/ ’'-]{2,40})", q)
        if m and f.kind in ("checkbox", "radio", "select", "combobox"):
            thing = re.sub(r"[’']s?\b|\?.*$", "", m.group(5)).strip().lower()
            skills = [s.lower() for s in self._skills_for_job()]
            if thing and any(thing == s or thing.rstrip("s") == s.lower() or thing in s for s in skills):
                return self._yn(f, True)
        # confirmations and notices you have to accept to apply
        if re.search(r"i confirm (that )?all (the )?(answers|information)|true and correct|accurate and complete|"
                     r"(true|accurate|correct|complete),? (and )?(true|accurate|correct|complete)|"
                     r"i (certify|confirm) that (all )?(the )?information|"
                     r"i understand that .{0,60}(ai|artificial intelligence)|agree to comply with", q):
            return self._yn(f, True)
        if re.search(r"^privacy( disclosure| notice| policy| acknowledgement)?$", q):
            return P(["Yes", "I acknowledge", "Acknowledged", "I agree", "Agree", "Confirmed", "I have read"])
        if re.search(r"(use of )?(your )?personal data .{0,80}(improve|enhance) (our |the )?recruit", q):
            return self._yn(f, False, "Optional data use: declined")
        return None

    def _rules(self, f: Field, label: str) -> Answer | None:  # noqa: C901, PLR0911, PLR0912
        L = re.sub(r"^(what('s| is) your|please (select|enter|provide|specify|mention|share) (your )?|"
                   r"(select|enter|provide|specify|mention) your|your)\s+", "", label.lower()).strip()
        i, links = self.ident, self.ident.links
        P = lambda v, note=None: Answer(v, "profile", note)  # noqa: E731
        generic = self._generic(f, label)
        if generic is not None:
            return generic

        # --- consent / single checkboxes
        if f.kind == "checkbox":
            # "Will you require company sponsorship…? — on": a tick box is a yes/no. Before the consent rule, which
            # read "authorization" as "authorize" and always left it unticked. Truthful: no for India, yes abroad.
            if re.search(r"sponsor|visa", L):
                needs = self._needs_auth(L)
                return P(needs, self._auth_note(L, needs))
            if re.search(r"(are you|i am) (legally )?(authori[sz]ed|eligible|permitted) to work", L):
                return P(bool(self._authorized(L)))
            if FUTURE_ROLES.search(L) and not MARKETING.search(L):
                return P(True, "Consider you for future roles (your choice)")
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
                short, core, full = self._college()
                return P({"type": core, "want": [short, core, full], "fallback": "Other"}) if short else None
            if base == "degree":
                return P(["Bachelor's Degree", "Bachelor of Technology", "B.Tech", "Bachelor", "Bachelor of Engineering"])
            if base == "discipline":
                return P(["Computer Science", "Computer Engineering", "Data Science", "Computer Science & Engineering",
                          "Engineering"])
            month, year = _month_year(self.edu.get("start" if base.startswith("start") else "end"))
            return P(month if base.endswith("month") else year)

        # --- being considered for future roles: yes, in your country first (your pick on HP's form, 2026-12-05)
        if FUTURE_ROLES.search(L) and not MARKETING.search(L):
            if f.options:
                ok = [o for o in f.options if FUTURE_ROLES.search(o) and not re.search(r"\bonly\b|do not|don't|not want|no,", o, re.I)]
                if ok:
                    return P(sorted(ok, key=lambda o: (not re.search(r"my country|my region", o, re.I), len(o))),
                             "Consider you for future roles")
            if f.kind in ("radio", "select", "combobox"):
                return P(["Contact and consider me for future recruitment processes in my country", "Option 2",
                          "Yes, consider me for future opportunities", "Yes"], "Consider you for future roles")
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
        yes_no = f.kind in ("radio", "select", "combobox", "checkbox")
        # --- student / campus questions (from the 2026-11-28 sweep of common forms)
        if re.search(r"(college|university|institute|institution|student|official|academic|edu) e-?mail", L):
            return None  # your college email isn't in the profile: asked once, then remembered
        if re.search(r"programming languages?|coding languages?|languages? (you )?(code|program)|tech(nical)? languages?", L):
            sk = (self.raw.get("skills") or {}).get("languages") or {}
            langs = [*sk.get("strong", []), *sk.get("comfortable", [])]
            if not langs:
                return None
            return P(langs) if f.kind in ("checkbox_group", "select", "combobox") else P(", ".join(langs))
        if re.search(r"(registration|enrol?ment|roll|university|student|admission|hall ticket) (no|number|id)\b|"
                     r"^roll no|^reg(istration)?\.? no", L):
            reg = self.edu.get("registration_no")
            return P(str(reg)) if reg else None
        if re.search(r"^(your |current )?age\b|^age \(|how old are you", L) and i.date_of_birth:
            try:
                dob, today = date.fromisoformat(str(i.date_of_birth)), date.today()
                return P(str(today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))))
            except ValueError:
                return None
        if re.search(r"gaps? (in|during|between) (your )?(education|studies|academics|study)|education(al)? gaps?|"
                     r"any (academic |education(al)? |study )?gaps?\b|year gap|gap years?|break in (your )?(education|studies)", L):
            if f.kind in ("number", "text") and re.search(r"years?|how (many|long)|duration|number", L):
                return P("0")
            return P(["No", "None", "0", "No gap"])
        if re.search(r"(currently|presently) (pursuing|studying|enrolled)|are you (a )?(current |currently )?(a )?student\b|"
                     r"still studying", L) and yes_no:
            return P("Yes")
        if re.search(r"final[- ]year student|in (your )?final year|(are you|currently) in (the )?final year", L) and yes_no:
            return P("Yes")
        if re.search(r"(current )?year of (study|studying)|which year (are you|of)|current year of (your )?(degree|course|study)|"
                     r"^current year$|^year$", L) and "passing" not in L and self.edu.get("start"):
            yr, _ = self._study_progress()
            words = {1: "First", 2: "Second", 3: "Third", 4: "Fourth"}
            sfx = {1: "st", 2: "nd", 3: "rd"}.get(yr, "th")
            return P([f"{yr}{sfx}", f"{yr}{sfx} Year", "Final Year", str(yr), ["I", "II", "III", "IV"][yr - 1],
                      words[yr], f"{words[yr]} Year"] if yr == 4 else [f"{yr}{sfx}", f"{yr}{sfx} Year", str(yr)])
        if re.search(r"(current |present )?semester", L) and "start" not in L and self.edu.get("start"):
            _, sem = self._study_progress()
            sfx = {1: "st", 2: "nd", 3: "rd"}.get(sem, "th")
            return P([f"{sem}{sfx}", str(sem), f"Semester {sem}", f"{sem}{sfx} Semester", f"Sem {sem}"])
        if re.search(r"fresher or experienced|experienced or (a )?fresher|(candidate|applicant|profile) type|"
                     r"are you (a )?fresher", L):
            return P(["Fresher", "Yes"] if "are you" in L and "or" not in L else ["Fresher", "Student", "Entry Level"])
        if re.search(r"(total|overall|work|relevant|professional) experience.{0,25}(years|yrs|in years|months)", L):
            if f.kind in ("number", "text"):
                return P("0")
            return P(["Fresher", "0", "0-1", "0 - 1", "Less than 1 year", "< 1", "None", "0 years"])
        if re.search(r"related to (any|an) (of our )?(current |existing )?employees?|relatives? (working|employed|who work|in)|"
                     r"family members? (working|employed|who work)|(friends?|relatives?) (working|employed) (at|with|in)", L):
            return P("No")
        if re.search(r"(join|start) immediately|immediate (joiner|joining)|available to (join|start) (immediately|now|asap)", L) \
                and yes_no:
            return P("Yes")
        if re.search(r"internship duration|duration of (the |your )?internship|how long (can|would|will) you (intern|work)|"
                     r"internship period|preferred (internship )?duration|available for how (long|many months)", L):
            if f.kind in ("text", "textarea"):
                return P("Flexible: available for any duration, starting immediately")
            return P(["6 months", "6 Months", "Flexible", "Any", "6+ months", "3-6 months", "6", "3 months"])
        if re.search(r"available for (a |the )?(full[- ]time )?(\d+|six|three)[- ]?months?|(\d+|six|three)[- ]months? "
                     r"(full[- ]time )?internship|full[- ]time internship", L) and yes_no:
            return P("Yes")  # you said: any duration, available immediately
        if re.search(r"(employment|job|opportunity|position|engagement) type|type of (employment|job|role|opportunity)|"
                     r"looking for (an? )?(internship|full[- ]time|job)", L) and f.kind in ("select", "combobox", "radio"):
            intern = (self.job.job_type or "") == "internship" or "intern" in (self.job.title or "").lower()
            return P(["Internship", "Intern", "Full-time", "Full Time"] if intern else ["Full-time", "Full Time", "Internship"])
        if re.search(r"(preferred |desired )?(work|working) (mode|model|arrangement|setup|preference|style)|mode of work|"
                     r"remote or (on-?site|office|hybrid)|(on-?site|hybrid),? (or )?remote", L) and "current" not in L:
            pref = (self.p.targeting.work_mode or "any").lower() if hasattr(self.p.targeting, "work_mode") else "any"
            order = {"remote": ["Remote"], "hybrid": ["Hybrid"], "onsite": ["On-site", "Onsite", "Office"]}.get(pref, [])
            return P(order + ["Any", "Flexible", "Open to all", "Hybrid", "On-site", "Onsite", "In-office", "Office", "Remote"])
        if re.search(r"(participated|taken part) in (any )?hackathons?|hackathon experience|attended (any )?hackathons?", L):
            hacks = [c for c in ((self.raw.get("achievements") or {}).get("competitions") or []) if "hackathon" in c.lower()]
            if yes_no:
                return P("Yes" if hacks else "No")
            return P("; ".join(hacks)) if hacks else None
        if re.search(r"(any|your) certifications?|certifications? (you have|completed|done)|^certifications?$|"
                     r"courses? (completed|certifications?)", L):
            certs = (self.raw.get("achievements") or {}).get("certifications") or []
            if yes_no:
                return P("Yes" if certs else "No")
            return P("; ".join(f"{c['name']} ({c['issuer']}{', ' + str(c['year']) if c.get('year') else ''})"
                               for c in certs)) if certs else None
        rating = self._skill_rating(f, L)
        if rating is not None:
            return rating
        # --- identity
        if not short:
            pass
        elif MIDDLE.search(L):
            return P(i.middle_name) if i.middle_name else None
        elif re.search(r"^(legal |local )?first name|^(legal |local )?given names?(\(s\))?", L):
            return P(i.first_name_alone if self.has_middle and i.first_name_alone else i.first_name)
        if short and re.search(r"^(legal |local )?last name|^surname|^(legal |local )?family name", L):
            return P(i.last_name)
        if re.search(r"preferred (first )?name|nick ?name", L):
            return P(i.preferred_name or i.first_name)
        if re.search(r"^(full |legal |your )?name$|^full (legal )?name|^name \(", L):
            return P(i.full_name)
        if re.search(r"e-?mail", L):
            return P(i.email)
        # phone details (your choices, 2026-12-05): no extension; device type "Main"; the country code goes in its
        # own box (India +91) and the number box gets the number alone, never with +91
        if short and re.search(r"(phone|mobile).{0,15}ext(ension|\.)?\b|^ext(ension)?\.?$", L):
            return Answer("SKIP", "profile", "You have no phone extension")
        if short and re.search(r"phone (device )?type|type of (phone|number)|phone device|number type", L):
            return P(["Main", "Mobile", "Cell", "Personal"])
        if short and re.search(r"(country|region).{0,25}(phone |calling |dial(l)?ing )?code|(phone|calling|dial(l)?ing) code|"
                               r"country code|isd code", L):
            return P(["India (+91)", "India +91", "India", "+91"]) if f.kind in ("select", "combobox", "radio") else P("+91")
        # a phone-number box, not a question that mentions a phone ("…images captured on a phone camera…")
        if short and re.search(r"phone|mobile|contact number|whatsapp", L) and not QUESTIONISH.search(L) and \
                not re.search(r"camera|app\b|device|os\b|android|ios", L):
            if f.kind in ("select", "combobox"):
                return P(["India (+91)", "India +91", "India", "+91"])
            return P(re.sub(r"\D", "", re.sub(r"^\s*\+?\s*91[\s-]*", "", i.phone or "")) or i.phone)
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
            needs = self._needs_auth(L)
            note = self._auth_note(L, needs)
            if f.options and not any(re.match(r"\s*(yes|no)\b", o, re.I) for o in f.options):
                # "OPT / H1B / TN / None / Other", "Citizen / … / Require Sponsorship"
                return P(["Require Sponsorship", "Requires sponsorship", "Will require sponsorship", "Yes", "Visa Holder"]
                         if needs else ["None", "Not required", "No sponsorship required", "Do not require", "No"], note)
            return P("Yes" if needs else "No", note)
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
        if (short and re.search(r"^(current )?(city|location)|where are you (currently )?(based|located|living)|"
                                r"current location|city of residence|^location", L)) or \
                re.search(r"(primary|home|base|your|residential) (location|city)|more specific location|"
                          r"location is too broad|city you live in", L):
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
            short, core, full = self._college()
            if not short:
                return None
            return P({"type": core, "want": [core, short, full]}) if f.kind == "combobox" else P(short)
        if re.search(r"education (type|category)|type of (education|qualification|degree)|qualification (type|level)|"
                     r"course (type|level)|^level of (study|education)", L):
            return P(["Under Graduate", "Undergraduate", "UG", "Graduation", "Bachelor's Degree", "Bachelor's", "Bachelor"])
        if re.search(r"highest (level of )?(education|qualification|degree)|education (status|level)|"
                     r"highest education", L):
            return P(["Bachelor's degree (pursuing)", "Pursuing Bachelor", "Currently pursuing", "Bachelor's Degree",
                      "Bachelor's", "Bachelor", "Undergraduate", "Under Graduate", "B.Tech", "B.E/B.Tech", "Graduate"])
        if short and re.search(r"^degree|degree (type|name)|qualification|^course( name)?$|^program(me)?( name)?$|"
                               r"^(current )?course of study", L):
            return P(["Bachelor's Degree", "Bachelor of Technology", "B.Tech", "BTech", "Bachelor", "B.E/B.Tech", "B.E",
                      "Bachelor of Engineering", "Undergraduate", "Under Graduate", "UG/PG", "UG"])
        if short and re.search(r"discipline|major|field of study|branch|speciali[sz]ation|stream", L):
            return P(["Computer Science and Engineering (Data Science)", "Computer Science", "Computer Engineering",
                      "Data Science", "Computer Science & Engineering"])
        # --- campus-style extras
        if re.search(r"offers? in hand|hold(ing)? (any )?(other |existing |current )?(job )?offers?|"
                     r"(other|existing|pending|current) (job )?offers?\b", L):
            return P("No")
        if re.search(r"backlogs?|arrears?|\bkts?\b", L):
            history = re.search(r"history|ever|previous|past|any time|cleared", L)
            had = bool(self.edu.get("backlog_history")) if history else bool(self.edu.get("active_backlogs"))
            if had:
                return None  # yours to answer
            if f.kind in ("number", "text") and not re.search(r"do you|have you|any\b", L):
                return P("0")
            return P(["0", "No", "None", "Nil", "No backlogs"])
        if re.search(r"(full[- ]time|part[- ]time|regular|distance).{0,30}(mode|graduation|degree|course|programme|program)|"
                     r"mode of (study|education|graduation|course|degree)|(graduation|degree|course) mode", L):
            return P(["Full-Time", "Full Time", "Full-time", "Regular", "Full time (regular)"])
        if short and re.search(r"^(primary |key |top |technical |core |your )?skills?( set)?$|skills you have|"
                               r"technical skills|key skills|primary skills|add (your )?skills", L):
            skills = self._skills_for_job()
            if f.kind in ("text", "textarea"):
                return P(", ".join(skills[:12]))
            if f.kind == "checkbox_group":
                return P(skills)
            return P({"type": None, "want": skills, "multi": True})
        # "Percentage / CGPA": which kind of score you'll give (yours is a CGPA)
        if f.kind in ("radio", "select", "combobox") and re.search(r"percentage ?/ ?c?gpa|c?gpa ?/ ?percentage|"
                r"(grading|marking|score|marks|result) (system|type|format)|percentage or c?gpa|c?gpa or percentage", L):
            return P(["CGPA", "GPA", "CGPA (out of 10)", "Grade points"])
        if re.search(r"gpa|grade point", L) and FOUR_SCALE.search(L) and "class" not in L:
            cg, scale = self.edu.get("cgpa"), self.edu.get("cgpa_scale", 10)
            if cg is None:
                return None
            return P(f"{float(cg) / float(scale) * 4:.2f}", "your CGPA converted to a 4.0 scale")
        if re.search(r"c?gpa.{0,12}(out of|scale|max(imum)?)|(out of|scale|max(imum)?).{0,12}c?gpa|^out of$", L):
            return P(str(self.edu.get("cgpa_scale", 10)))
        if re.search(r"percent", L) and "class" not in L:
            pct = self.edu.get("percentage")  # a CGPA is never passed off as a percentage
            return P(str(pct)) if pct is not None else None
        if re.search(r"gpa|cgpa|grade|percentage|aggregate", L) and "class" not in L:
            cg = self.edu.get("cgpa")
            if cg is None:
                return None
            plain = f.kind == "number" or "10" in L or self.has_scale_box  # the scale has its own box
            return P(f"{cg}" if plain else f"{cg}/{self.edu.get('cgpa_scale', 10)}")
        if re.search(r"graduat|passing (out )?year|year of (passing|completion)|pass ?out|passing out|batch|class of|"
                     r"expected completion", L):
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
            short = self._college()[0]
            return P(f"Student, {short} (final year)" if short else "Student (final year)")
        if re.search(r"(primary|desired|preferred|target|ideal|interested) (job )?(roles?|positions?|job titles?)|"
                     r"roles? (you('re| are) )?interested|interested in (which|what) roles?|"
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
            days = str(self.forms.get("notice_period_days", 0))
            # "0" also matches "None", "Immediate", "No notice period", "0-15 days" (choose_option knows zero)
            return P(days) if f.kind in ("text", "textarea", "number") else P([days, "Immediate", "Immediately"])
        if re.search(r"earliest|start date|when can you (start|join)|available to (start|join)|availability|"
                     r"how soon|joining date|date of joining", L) and \
                not re.search(r"shift|weekend|travel|overtime|interview|hours|night", L):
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
        if HEAR_ABOUT.search(L):
            return P(HEAR_ANSWER)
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
                      "teamwork", "failure", "leadership", "cover_letter", "career_goals", "additional_info", "knowledge",
                      "novel"]
    answer: str


WRITER_SYSTEM = """You fill in ONE job application question for the candidate below, in their voice (first person,
formal and warm, specific to this company and role). Use ONLY facts from the candidate profile and stored answers;
never invent experience, numbers, skills, dates or opinions they haven't stated.

First classify the question:
- why_company, why_role, about_you, strengths, weakness, technical_challenge, teamwork, failure, leadership,
  cover_letter, career_goals: answer from the matching stored answers, tailored to the company/role.
- additional_info ("anything else?"): one or two sentences pointing to the most relevant project.
- knowledge: a technical or conceptual question testing what the candidate knows ("How would you filter out blurry
  images?", "How do language and vision transformers differ?"). Answer it correctly and concretely, as a strong
  final-year ML student would: the approach, the key idea, a trade-off. You may mention a profile project only where
  it genuinely relates. Never claim experience, results or tools the profile doesn't show.
- novel: anything asking for a fact the profile doesn't state (specific tool experience, years with a skill,
  availability for shifts or travel, a yes/no not covered, salary history, personal circumstances…). For novel,
  return an empty answer: the candidate will answer it themselves.

Keep within the length limit. No placeholders like [Company]. No markdown.

CANDIDATE PROFILE AND STORED ANSWERS:
{profile}"""


CHOOSER_SYSTEM = """You answer ONE multiple-choice question on a job application for the candidate below.
Pick the option(s) that are TRUE for the candidate, using only the profile and stored answers. Prefer the honest
option over the flattering one. If the question asks for a fact the profile doesn't settle (personal circumstances,
a specific tool or number not listed, a preference never stated), return no choice: the candidate answers it.
Return options exactly as written in the list.

CANDIDATE PROFILE AND STORED ANSWERS:
{profile}"""


class _Chosen(BaseModel):
    choice: list[str]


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
        self.chooser_system = CHOOSER_SYSTEM.format(profile=json.dumps(keep, ensure_ascii=False, default=str))

    def choose(self, question: str, options: list[str], job: JobContext, *, multi: bool) -> list[str] | None:
        """Pick from a dropdown / radio / checkbox list. None when the profile doesn't settle it or AI is used up."""
        from google.genai import errors, types

        from app.matcher import usage_today

        usage = usage_today(self.session)
        if usage.exhausted or usage.requests >= self.daily_limit:
            return None
        prompt = json.dumps({"question": question, "options": options[:60], "pick": "one or more" if multi else "exactly one",
                             "company": job.company, "role": job.title}, ensure_ascii=False)
        try:
            resp = self.client.models.generate_content(
                model=self.model, contents=prompt,
                config=types.GenerateContentConfig(system_instruction=self.chooser_system, temperature=0,
                                                   response_mime_type="application/json", response_schema=_Chosen))
        except errors.ClientError as exc:
            usage.requests += 1
            if exc.code == 429:
                usage.exhausted = "day" in str(exc).lower()
            self.session.flush()
            return None
        usage.requests += 1
        self.calls += 1
        self.session.flush()
        out = resp.parsed or _Chosen.model_validate_json(resp.text or '{"choice":[]}')
        picks = [o for o in options if o in out.choice]
        return (picks if multi else picks[:1]) or None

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
