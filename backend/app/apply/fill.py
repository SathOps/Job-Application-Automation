"""Puts an answer into a form field, and matches wanted answers to a field's options."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.apply.formscan import Field

YES = re.compile(r"^\s*(yes|y|true|i am|i do|i have|i will|i can|i'm|agree|i agree|authori[sz]ed)\b", re.I)
NO = re.compile(r"^\s*(no|n|false|i am not|i do not|i don't|i have not|i have never|i've never|never|i will not|"
                r"i won't|i cannot|not)\b", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9+]+", " ", s.lower()).strip()


# What an option says when it means zero ("None", "No notice period", "Immediate", "Fresher")
ZEROISH = re.compile(r"^\s*(none|no\b|nil|nothing|zero|n\s*/?\s*a\b|not applicable|immediate(ly)?|fresher|"
                     r"not (currently )?serving|0(?![\d.,]))", re.I)
_NUM = r"(\d[\d,]*(?:\.\d+)?)"
RANGE = re.compile(rf"{_NUM}\s*(?:-|–|—|to)\s*{_NUM}")
BELOW = re.compile(rf"(?:less than|under|below|up ?to|within|<=?|≤|max(?:imum)?)\s*(?:₹|rs\.?|inr|\$)?\s*{_NUM}", re.I)
ABOVE = re.compile(rf"(?:more than|over|above|at least|greater than|>=?|≥)\s*(?:₹|rs\.?|inr|\$)?\s*{_NUM}|{_NUM}\s*\+", re.I)


def _f(x: str) -> float:
    return float(x.replace(",", ""))


def by_meaning(options: list[str], want: str) -> str | None:
    """A number (or zero) matched by what the options MEAN, not their words: 0 is "None" / "Immediate" / "0-15 days",
    6 is "5 - 7 LPA", 20 days is "Less than 30 days". Used when no option says the answer word for word."""
    m = re.search(_NUM, want)
    if not m or len(_norm(want).split()) > 4:  # a number, maybe with a unit ("0", "6 LPA", "600000", "0 days")
        return None
    n = _f(m.group(1))
    best, rank = None, (9, 0.0)
    for o in options:
        low = o.lower()
        r = None
        if n == 0 and ZEROISH.search(low):
            r = (0, 0.0)
        elif (g := RANGE.search(low)) and _f(g.group(1)) <= n <= _f(g.group(2)):
            r = (1, _f(g.group(2)) - _f(g.group(1)))           # the narrowest range that holds it
        elif (g := BELOW.search(low)) and n < _f(g.group(1)):
            r = (2, _f(g.group(1)))                               # the smallest "less than" above it
        elif (g := ABOVE.search(low)) and n >= _f(g.group(1) or g.group(2)):
            r = (3, -_f(g.group(1) or g.group(2)))                # the largest "more than" below it
        if r is not None and r < rank:
            best, rank = o, r
    return best


# words that say nothing on their own: "Acme University" isn't "Queen Mary University of London"
FILLER = {"s", "university", "college", "institute", "school", "of", "the", "and", "in", "to", "for", "an", "or", "at"}


# "I am not a protected veteran" shares most of its words with "I identify as a protected veteran" (2026-12-19)
NEGATIVE = re.compile(r"\b(not|no|never|none|don t|doesn t|haven t|isn t|aren t|cannot|can t|won t|without|decline)\b")
# "Other - Africa" isn't your region's "Other" (Datadog, 2026-12-19)
ELSEWHERE = re.compile(r"africa|europe|america|australia|oceania|middle east|\b(uk|us|usa|emea|latam)\b|united|canada|china|france", re.I)


def other_option(options: list[str]) -> str | None:
    """The "Other" entry for something a list doesn't have (your college): never another region's."""
    hits = [o for o in options if re.search(r"\bothers?\b|not listed|unlisted", o, re.I) and not ELSEWHERE.search(o)]
    mine = [o for o in hits if re.search(r"india|asia|apac|international", o, re.I)]
    return min(mine or hits, key=len) if hits else None


def _school_words(s: str) -> str:
    return " ".join(w for w in _norm(s.replace("&", " and ")).split() if w not in ("and", "the"))


def college_option(options: list[str], college: dict) -> str | None:
    """Your college in a list, under any of its names, whole: never one that only sounds like it ("Academy of
    Computing & Engineering" for "Academy of Computing and Management"). Your campus first; another campus only when
    nothing else is there. The extension's collegeOption() does the same."""
    names = [_school_words(n) for n in college.get("names") or []]
    long_name = _school_words(college.get("long") or "")
    home, others = _norm(college.get("home") or ""), [_norm(x) for x in college.get("others") or []]
    best: tuple[tuple, str] | None = None
    for o in options:
        w = _school_words(o)
        mine = any(f" {n} " in f" {w} " for n in names) or bool(long_name) and f"{w} ".startswith(f"{long_name} ")
        if not mine:
            continue
        exact = [*names, long_name]
        rank = (any(x in w for x in others), not (home and home in w), exact.index(w) if w in exact else 9, len(w))
        if best is None or rank < best[0]:
            best = (rank, o)
    return best[1] if best else None


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_SEASONS = (("winter", "spring"), ("winter", "spring"), ("spring",), ("spring",), ("spring",), ("summer",), ("summer",),
            ("summer",), ("fall", "autumn"), ("fall", "autumn"), ("fall", "autumn"), ("fall", "autumn", "winter"))


def _terms(text: str) -> set[str]:
    """The parts of a year a text names, as seasons and months: "May 2027" -> {may, spring}."""
    out = {s for s in ("spring", "summer", "fall", "autumn", "winter") if re.search(rf"\b{s}\b", text)}
    for i, m in enumerate(_MONTHS):
        if re.search(rf"\b({m}|{m[:3]}|{m[:4]})\b", text):
            out |= {m, *_SEASONS[i]}
    return out


def wrong_date(want: str, option: str) -> bool:
    """A date option for another time than `want`: "December 2027" or "May 2028" for May 2027, or for just "2027"
    (a Rubrik form, caught 2026-12-19). Only looked at when the answer is itself a year or a month and year."""
    if not re.fullmatch(r"([a-z]+([ /,-]+[a-z]+)?[ ,]+)?(19|20)\d\d", want.lower().strip()):
        return False
    low = option.lower()
    years, year = [int(y) for y in re.findall(r"(?:19|20)\d\d", low)], int(want.strip()[-4:])
    if years and not min(years) <= year <= max(years):
        return True
    if not years or re.search(r"later|after|earlier|before|beyond", low):
        return False
    named = _terms(low)
    return bool(named) and not named & _terms(want.lower())


LIVES_HERE = re.compile(r"\b(live here|located here|based here|already|currently (live|located|based)|local)\b", re.I)


def choose_option(options: list[str], wanted: str | list[str]) -> str | None:
    """Pick the option that means the same as `wanted` (a value or a list of acceptable values, best first)."""
    wants = [wanted] if isinstance(wanted, str) else list(wanted)
    every = [o for o in options if o and o.strip()]
    if not any(re.search(r"american|alaska|native", w, re.I) for w in wants):  # "Indian" is never "American Indian"
        every = [o for o in every if not re.search(r"american indian|alaska", o, re.I)]
    opts = every
    for want in wants:
        w = _norm(want)
        opts = [o for o in every if not wrong_date(want, o)]
        if not w:  # an answer with no letters ("-"): only the same thing
            same = next((o for o in opts if want.strip() and o.strip() == want.strip()), None)
            if same:
                return same
            continue
        if w in ("yes", "no"):
            # "I have never…" starts like a yes ("I have") but is a no: a NO match always wins.
            hits = [o for o in opts if NO.search(o)] if w == "no" else [o for o in opts if YES.search(o) and not NO.search(o)]
            if hits:  # "Yes, I live here" / "Yes, I plan to relocate": a plain yes to the office is the second one
                move = [o for o in hits if re.search(r"relocat|mov(e|ing)", o, re.I)]
                if move and any(LIVES_HERE.search(o) for o in hits):
                    hits = move
                return min(hits, key=len)
            continue
        for o in opts:                                # exact
            if _norm(o) == w:
                return o
        # a mark like 8.25 is compared as a number: word by word, "8 25" once matched "< 7" (NK Securities, 2026-12-19)
        decimal = bool(re.match(r"\s*\d+\.\d", want))
        for o in [] if decimal else opts:             # option starts with the wanted text, or vice versa
            no = _norm(o)
            if re.match(rf"{re.escape(w)}(?![a-z0-9])", no) or re.match(rf"{re.escape(no)}(?![a-z0-9])", w):
                return o
        hits = [o for o in opts if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", _norm(o))]  # whole words
        if hits:
            return min(hits, key=len)
        if decimal:
            continue
        # most shared words (>= half of the wanted words); the "s" of "Bachelor's" isn't one: it once matched "Master's"
        words = set(w.split())
        best, score = None, 0.0
        for o in opts:
            if bool(NEGATIVE.search(w)) != bool(NEGATIVE.search(_norm(o))):
                continue  # never a "not" for a "yes", or the other way round
            ow = set(_norm(o).split())
            s = len((words - FILLER) & ow) / max(1, len(words))
            if s > score:
                best, score = o, s
        if best and score >= 0.5:
            return best
    for want in wants:  # nothing said it in words: what the options mean (0 = "None", 6 in "5-7 LPA")
        hit = by_meaning([o for o in every if not wrong_date(want, o)], want)
        if hit:
            return hit
    return None


@dataclass
class FillResult:
    ok: bool
    value: str | None = None
    reason: str | None = None
    options: list[str] | None = None  # options seen, when no option matched


def _combobox_options(page, f: Field) -> list:  # noqa: ANN001
    if f.id:
        opts = page.locator(f'[id^="react-select-{f.id}-option"]')
        if opts.count():
            return [opts.nth(i) for i in range(opts.count())]
    opts = page.locator("[role=listbox]:visible [role=option], [role=option]:visible")
    return [opts.nth(i) for i in range(min(opts.count(), 300))]


def _wait_options(page, f: Field, timeout_ms: int = 3000) -> list:  # noqa: ANN001
    waited = 0
    while True:
        opts = _combobox_options(page, f)
        if opts or waited >= timeout_ms:
            return opts
        page.wait_for_timeout(250)
        waited += 250


def fill_combobox(page, f: Field, wanted: str | list[str], typed: str | None = None,  # noqa: ANN001
                  fallback: str | None = None, college: dict | None = None) -> FillResult:
    choose = (lambda texts, wants: college_option(texts, college)) if college else choose_option
    box = page.locator(f.key)
    box.click()
    page.wait_for_timeout(250)
    if typed:
        box.fill("")
        box.type(typed, delay=30)
        page.wait_for_timeout(600)
    opts = _wait_options(page, f, 4000 if typed else 1200)  # async searches (cities, schools) take a moment
    if not opts and not typed:  # the click didn't open the menu: the down arrow opens these dropdowns too
        box.focus()
        page.keyboard.press("ArrowDown")
        opts = _wait_options(page, f, 2000)
    texts = [o.inner_text().strip() for o in opts]
    pick = choose(texts, wanted)
    for term in (college.get("search") or [])[1:] if college and pick is None else []:  # listed under its full name
        box.fill("")
        box.type(term, delay=30)
        page.wait_for_timeout(600)
        opts = _wait_options(page, f, 3000)
        texts = [o.inner_text().strip() for o in opts]
        pick = choose(texts, wanted)
        if pick is not None:
            break
    if pick is None and typed and texts and not fallback:
        pick = texts[0]  # typed a search (e.g. a city): first suggestion is the match
    if pick is None and not typed and not fallback:  # a list you search: look your answer up in it
        first = wanted if isinstance(wanted, str) else (wanted or [""])[0]
        word = re.split(r"[,(/]", first)[0].strip()
        if len(word) >= 3 and word.lower() not in ("yes", "none"):
            box.fill("")
            box.type(word[:40], delay=30)
            page.wait_for_timeout(500)
            found = _wait_options(page, f, 2500)
            names = [o.inner_text().strip() for o in found]
            pick = choose_option(names, wanted)
            if pick is not None:
                opts, texts = found, names
            else:
                box.fill("")
    if pick is None and fallback:
        box.fill("")
        box.type(fallback, delay=30)
        opts = _wait_options(page, f, 3000)
        texts = [o.inner_text().strip() for o in opts]
        pick = other_option(texts) if fallback == "Other" else choose_option(texts, fallback)
    if pick is None:
        page.keyboard.press("Escape")
        return FillResult(False, reason="No matching option", options=texts[:300])  # all of them: "Outside the US" comes after the 50 states
    opts[texts.index(pick)].click()
    page.wait_for_timeout(150)
    return FillResult(True, pick)


def fill_field(page, f: Field, value, *, resume_path: str | None = None) -> FillResult:  # noqa: ANN001, C901
    """`value`: str for text/choice, list[str] for checkbox groups (or a ranked list of acceptable choices),
    bool for a single checkbox, or the literal 'RESUME' for a resume upload."""
    loc = page.locator(f.key).first
    try:
        if f.kind == "file":
            if not resume_path:
                return FillResult(False, reason="Resume file missing")
            loc.set_input_files(resume_path)
            return FillResult(True, resume_path.rsplit("/", 1)[-1])
        if f.kind == "checkbox":
            try:
                ticked = loc.is_checked(timeout=3000)
            except Exception:  # noqa: BLE001
                ticked = None
            if bool(value):
                if ticked is not True:
                    loc.check(force=True)
            elif ticked:
                loc.uncheck(force=True)
            # an unticked box that should stay unticked needs no click (custom boxes timed out on "uncheck")
            return FillResult(True, "Checked" if value else "Unchecked")
        if f.kind == "select":
            pick = choose_option(f.options, value)
            if pick is None:
                return FillResult(False, reason="No matching option", options=f.options)
            loc.select_option(label=pick)
            return FillResult(True, pick)
        if f.kind == "radio":
            pick = choose_option(f.options, value)
            if pick is None:
                return FillResult(False, reason="No matching option", options=f.options)
            page.locator(f.option_keys[f.options.index(pick)]).check(force=True)
            return FillResult(True, pick)
        if f.kind == "checkbox_group":
            wanted = value if isinstance(value, list) else [v.strip() for v in str(value).split(";")]
            picks = list(dict.fromkeys(p for p in (choose_option(f.options, w) for w in wanted) if p))
            if not picks:
                return FillResult(False, reason=f"No option matches '{'; '.join(map(str, wanted))[:80]}'", options=f.options)
            for opt, key in zip(f.options, f.option_keys, strict=False):
                if opt in picks:
                    page.locator(key).check(force=True)
            return FillResult(True, "; ".join(picks))
        if f.kind == "combobox":
            if isinstance(value, dict) and value.get("multi"):  # several answers (languages, skills), where it takes several
                many = loc.evaluate("e => !!e.closest('[class*=\"is-multi\"], [class*=\"multi-select\"]') || e.getAttribute('aria-multiselectable') === 'true'")
                got, last = [], None
                for w in value["want"][: 10 if many else None]:
                    last = fill_combobox(page, f, w)
                    if last.ok:
                        got.append(last.value)
                        if not many:
                            break
                return FillResult(True, "; ".join(dict.fromkeys(got))) if got else last
            if isinstance(value, dict):  # {"type": "Hyderabad", "want": [...], "fallback": "Other"}: searchable dropdowns
                return fill_combobox(page, f, value.get("want") or value["type"], typed=value["type"],
                                     fallback=value.get("fallback"), college=value.get("college"))
            return fill_combobox(page, f, value)
        if isinstance(value, dict):
            value = (value.get("want") or [value.get("type", "")])[0]
        if isinstance(value, list):  # ranked acceptable values: a free-text box gets the first one
            value = value[0] if value else ""
        text = str(value)
        if f.maxlength and len(text) > f.maxlength:
            text = text[: f.maxlength]
        loc.fill(text)
        # Lever / Greenhouse location fields suggest places as you type: take the first suggestion if any.
        if re.search(r"location|city", f.label, re.I) and f.kind == "text":
            page.wait_for_timeout(900)
            sugg = page.locator(".dropdown-results div:visible, .pac-item:visible, [role=option]:visible").first
            if sugg.count():
                sugg.click()
        return FillResult(True, text)
    except Exception as exc:  # noqa: BLE001  (element detached, covered, timed out…)
        return FillResult(False, reason=f"Couldn't fill: {str(exc).splitlines()[0][:160]}")
