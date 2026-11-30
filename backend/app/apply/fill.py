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


def choose_option(options: list[str], wanted: str | list[str]) -> str | None:
    """Pick the option that means the same as `wanted` (a value or a list of acceptable values, best first)."""
    wants = [wanted] if isinstance(wanted, str) else list(wanted)
    opts = [o for o in options if o and o.strip()]
    for want in wants:
        w = _norm(want)
        if not w:
            continue
        if w in ("yes", "no"):
            # "I have never…" starts like a yes ("I have") but is a no: a NO match always wins.
            hits = [o for o in opts if NO.search(o)] if w == "no" else [o for o in opts if YES.search(o) and not NO.search(o)]
            if hits:
                return min(hits, key=len)
            continue
        for o in opts:                                # exact
            if _norm(o) == w:
                return o
        for o in opts:                                # option starts with the wanted text, or vice versa
            no = _norm(o)
            if re.match(rf"{re.escape(w)}(?![a-z0-9])", no) or re.match(rf"{re.escape(no)}(?![a-z0-9])", w):
                return o
        hits = [o for o in opts if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", _norm(o))]  # whole words
        if hits:
            return min(hits, key=len)
        words = set(w.split())                        # most shared words (>= half of the wanted words)
        best, score = None, 0.0
        for o in opts:
            ow = set(_norm(o).split())
            s = len(words & ow) / max(1, len(words))
            if s > score:
                best, score = o, s
        if best and score >= 0.5:
            return best
    for want in wants:  # nothing said it in words: what the options mean (0 = "None", 6 in "5-7 LPA")
        hit = by_meaning(opts, want)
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
                  fallback: str | None = None) -> FillResult:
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
    pick = choose_option(texts, wanted)
    if pick is None and typed and texts and not fallback:
        pick = texts[0]  # typed a search (e.g. a city): first suggestion is the match
    if pick is None and fallback:
        box.fill("")
        box.type(fallback, delay=30)
        opts = _wait_options(page, f, 3000)
        texts = [o.inner_text().strip() for o in opts]
        pick = choose_option(texts, fallback)
    if pick is None:
        page.keyboard.press("Escape")
        return FillResult(False, reason="No matching option", options=texts[:50])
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
            picks = []
            for w in wanted:
                p = choose_option(f.options, w)
                if p is None:
                    return FillResult(False, reason=f"No option matches '{w}'", options=f.options)
                picks.append(p)
            for opt, key in zip(f.options, f.option_keys, strict=False):
                if opt in picks:
                    page.locator(key).check(force=True)
            return FillResult(True, "; ".join(picks))
        if f.kind == "combobox":
            if isinstance(value, dict):  # {"type": "Hyderabad", "want": [...], "fallback": "Other"}: searchable dropdowns
                return fill_combobox(page, f, value.get("want") or value["type"], typed=value["type"],
                                     fallback=value.get("fallback"))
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
