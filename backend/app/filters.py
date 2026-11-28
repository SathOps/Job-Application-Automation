"""Rule-based filters that run before any AI call: level, role type, location, pay and visa.

Cheap checks first (title, location) so descriptions are only fetched and AI is only used for
jobs that could plausibly fit an intern / fresher.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import JobType
from app.profile import Profile


def _rx(*words: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(words) + r")\b", re.I)


ENTRY_STRONG = _rx(r"intern(?:ship)?s?", "co-?op", "trainee", "apprentice(?:ship)?", "new grads?", "graduates?",
                   "fresher", "freshers", "campus", "early[- ]career", "entry[- ]level", "university",
                   r"20(?:26|27) (?:grad|graduate|batch)", "class of 20(?:26|27)", r"junior", r"jr\.?")
SENIOR = _rx("senior", r"sr\.?", "lead", "staff", "principal", "manager", "director", "head", "vp",
             "vice president", "chief", "architect", "distinguished", "fellow", "expert", "consultant",
             r"(?:engineer|developer|scientist|analyst|designer|sde|swe|associate)\s*[-–]?\s*(?:ii|iii|iv|2|3|4)",
             r"l[4-9]", r"ic[3-9]", "experienced", "intermediate", "mts", "smts", "ii", "iii", "iv")
TITLE_YEARS = re.compile(r"(\d{1,2})\s*(?:\+|plus|(?:-|–|to)\s*\d{1,2})\s*(?:yrs?|years?)", re.I)
ALWAYS_SENIOR = _rx("director", "head of", "vp", "vice president", "chief", "principal", "distinguished")
ADVANCED_DEGREE = _rx("phd", r"ph\.d", "doctoral", "postdoc(?:toral)?", "mba")
AVOID = {
    "sales": _rx("sales", "account executive", "business development", "bdr", "sdr", "account manager",
                 "inside sales", "pre-?sales", "partnerships", "customer success", "revenue"),
    "bpo": _rx("bpo", r"call cent(?:er|re)", "voice process", r"customer (?:support|service|care)",
               r"tele-?call(?:er|ing)", "chat process", "support (?:associate|executive|specialist)"),
    "testing-only": _rx("qa", "quality assurance", r"test(?:ing)? (?:engineer|analyst|lead|specialist)", "sdet",
                        r"manual test(?:ing|er)?", "automation test(?:ing|er)?", "tester"),
}
UNRELATED = _rx(r"recruit\w*", "talent acquisition", "legal", "counsel", "paralegal", "payroll", r"account(?:ant|ing)",
                "audit", "auditor", "tax", "finance", "financial", "treasury", "procurement", "hr", "human resources",
                "people partner", "people operations", "facilities", "workplace", "nurse", "clinical", r"pharmac\w*",
                "driver", "warehouse", "technician", "electrician", "mechanic", "chef", "cook", "cashier",
                "receptionist", "executive assistant", "office manager", "compliance", "underwriter", "claims",
                "collections", "insurance", r"actuar\w*", "chartered accountant", "company secretary",
                "field service", "site reliability", "network engineer", "hardware", "asic", "rtl",
                "verification engineer", "physical design", "analog", "rf", "firmware", "embedded", "mechanical",
                "civil", "chemical", "manufacturing", "supply chain", "logistics", "operations associate")

INDIA = re.compile(
    r"india|bengaluru|bangalore|hyderabad|secunderabad|pune|mumbai|delhi|gurgaon|gurugram|noida|ncr|chennai|"
    r"kolkata|ahmedabad|kochi|cochin|coimbatore|jaipur|chandigarh|indore|thiruvananthapuram|trivandrum|vizag|"
    r"visakhapatnam|mysore|mysuru|bhubaneswar|nagpur|lucknow|telangana|karnataka|maharashtra|tamil nadu|kerala",
    re.I,
)
GLOBAL_REMOTE = re.compile(r"anywhere|worldwide|global|apac|asia", re.I)
LOCATION_ALIASES = {
    "hyderabad": r"hyderabad|secunderabad|telangana",
    "bangalore": r"bangalore|bengaluru|karnataka",
    "bengaluru": r"bangalore|bengaluru|karnataka",
    "delhi": r"delhi|gurgaon|gurugram|noida|ncr",
    "pune": r"pune",
    "mumbai": r"mumbai|navi mumbai|thane",
    "chennai": r"chennai|madras",
}
# Cities only (no states / "India"), to tell "Chennai, Tamil Nadu, India" from "Chennai | Pune"
INDIAN_CITY = re.compile(
    r"bengaluru|bangalore|hyderabad|secunderabad|pune|mumbai|delhi|gurgaon|gurugram|noida|ncr|chennai|madras|"
    r"kolkata|ahmedabad|kochi|cochin|coimbatore|jaipur|chandigarh|indore|thiruvananthapuram|trivandrum|vizag|"
    r"visakhapatnam|mysore|mysuru|bhubaneswar|nagpur|lucknow|remote|anywhere|work from home|wfh",
    re.I,
)


def avoided_city(location: str, profile: Profile) -> str | None:
    """The city you don't want, if it's the only place this post names ("Chennai" yes; "Chennai / Pune" no)."""
    for city in profile.targeting.avoid_locations:
        pattern = LOCATION_ALIASES.get(city.lower(), re.escape(city))
        if not re.search(pattern, location, re.I):
            continue
        rest = re.sub(pattern, " ", location, flags=re.I)
        for other in profile.targeting.locations:
            if other.lower() != "abroad" and re.search(LOCATION_ALIASES.get(other.lower(), re.escape(other)), rest, re.I):
                return None
        if INDIAN_CITY.search(rest):
            return None
        return city
    return None

# Where a job is, for work-authorization answers (only the countries your profile names separately need this)
US_LOCATION = re.compile(
    r"united states|\busa\b|\bu\.s\.|\bus\b(?!-)|america|new york|san francisco|bay area|seattle|boston|austin|"
    r"los angeles|chicago|denver|atlanta|washington,? d\.?c|silicon valley|palo alto|mountain view|sunnyvale|"
    r", (al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|in|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|"
    r"or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy)\b", re.I)


def country_of(location: str) -> str:
    """"India", "United States" or "other" (what the profile's work_authorization answers are keyed by)."""
    loc = location or ""
    if INDIA.search(loc):
        return "India"
    if US_LOCATION.search(loc):
        return "United States"
    return "other"


def _auth_flag(profile, key: str, country: str, default: bool) -> bool:  # noqa: ANN001
    wa = getattr(profile, "work_authorization", None) or {}
    table = (wa.get(key) if isinstance(wa, dict) else None) or {}
    if country in table:
        return bool(table[country])
    return bool(table.get("other_countries", default)) if country != "India" else False


def needs_sponsorship(profile, country: str) -> bool:  # noqa: ANN001
    return _auth_flag(profile, "needs_sponsorship", country, True)


def needs_visa(profile, country: str) -> bool:  # noqa: ANN001
    return _auth_flag(profile, "needs_visa", country, True)


NO_SPONSOR = re.compile(
    r"(?:not|unable to|cannot|can't|won't|will not|do not|does not)\s+(?:be able to\s+)?(?:provide\s+|offer\s+)?"
    r"(?:visa\s+)?sponsor|no (?:visa )?sponsorship|without (?:the need for )?(?:visa |employer )?sponsorship|"
    r"sponsorship (?:is )?not (?:available|provided|offered)|must (?:be|have) (?:legally |currently )?"
    r"(?:authorized|eligible|permitted) to work in (?:the )?(?:u\.?s\.?|united states|canada|uk|united kingdom|"
    r"european union|eu|australia|singapore|ireland|germany)",
    re.I,
)
FOREIGN_STUDENT = re.compile(
    r"(?:currently enrolled|pursuing|enrolled)[^.]{0,80}?(?:u\.s\.|\bus\b|united states|canad\w*|\buk\b|"
    r"europe\w*|australia\w*)\s*(?:accredited\s+)?(?:university|college|institution|school)", re.I)
YEARS = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*)?\+?\s*(?:years?|yrs?)", re.I)
OPTIONAL_HINT = re.compile(r"prefer|nice to have|bonus|plus\b|ideally|desir", re.I)
MONTHLY = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)\s*(k)?(?:\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*"
                     r"([\d,]+(?:\.\d+)?)\s*(k)?)?\s*(?:/\s*|per\s+)(?:month|mo\b|pm\b)", re.I)
LPA = re.compile(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*)?(?:lpa|lakhs? per annum|l\.p\.a)",
                 re.I)
# "₹1.2L – ₹1.8L" (Wellfound): lakhs per year
LAKHS = re.compile(r"₹\s*(\d+(?:\.\d+)?)\s*l\b(?:\s*(?:-|–|to)\s*₹?\s*(\d+(?:\.\d+)?)\s*l\b)?", re.I)
# "INR 25000 per annum", "₹ 3,60,000 /year"
ANNUAL = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+)(?:\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*([\d,]+))?\s*"
                    r"(?:per\s+annum|p\.?\s?a\.?\b|/\s*(?:year|yr|annum)|annually|a year|per year)", re.I)
# "₹2,000 – ₹5,000" with no period, on an internship (Wellfound): read as per month
BARE_RANGE = re.compile(r"₹\s*([\d,]{3,})\s*(?:-|–|to)\s*₹\s*([\d,]{3,})(?!\s*(?:/|per|l\b|k\b|lpa))", re.I)


@dataclass
class Verdict:
    ok: bool
    reason: str | None = None
    job_type: JobType = JobType.UNKNOWN
    is_india: bool = False
    location_rank: float = 99
    location_score: float = 0.0
    min_years: int | None = None
    entry_signal: bool = False


def job_type_for(title: str, employment_type: str | None) -> JobType:
    text = f"{title} {employment_type or ''}"
    if re.search(r"\bintern(?:ship)?s?\b|co-?op|trainee|apprentice", text, re.I):
        return JobType.INTERNSHIP
    return JobType.FULL_TIME


def check_title(title: str, profile: Profile) -> str | None:
    """Return a skip reason, or None if the title could fit."""
    entry = bool(ENTRY_STRONG.search(title))
    for label, rx in AVOID.items():
        if rx.search(title):
            return f"Role type you never apply to ({label})"
    for word in profile.targeting.avoid_roles:
        if word.lower() not in ("sales", "bpo", "testing-only") and re.search(rf"\b{re.escape(word)}\b", title, re.I):
            return f"Role type you never apply to ({word})"
    if ALWAYS_SENIOR.search(title) or (SENIOR.search(title) and not entry):
        return "Senior / experienced role"
    m = TITLE_YEARS.search(title)
    if m and int(m.group(1)) >= 2:
        return f"Needs {m.group(1)}+ years of experience"
    if ADVANCED_DEGREE.search(title):
        return "Needs a PhD / master's / MBA"
    if re.search(r"\bhigh[- ]school\b", title, re.I):
        return "For high-school students"
    if UNRELATED.search(title):
        return "Not one of your role families"
    if TEACHING.search(title):
        return "Teaching / training role, not engineering"
    return None


TEACHING = re.compile(r"\b(trainer|tutor|teacher|faculty|instructor|mentor|educator|teaching assistant)\b", re.I)


def mass_listing(location: str, source: str) -> str | None:
    """Job-board posts listing many cities at once are usually high-volume programs, not a team hiring."""
    if source not in ("internshala", "unstop"):
        return None
    cities = [c for c in re.split(r"[,/|;]", location or "") if c.strip()]
    return "Mass listing across many cities" if len(cities) >= 5 else None


def check_location(location: str, remote: bool, profile: Profile) -> Verdict:
    prefs = [p.lower() for p in profile.targeting.locations]
    n = len(prefs)
    loc = location or ""
    is_india = bool(INDIA.search(loc))
    remote = remote or "remote" in loc.lower()
    city = avoided_city(loc, profile)
    if city and not remote:
        return Verdict(False, f"In {city}, a city you don't want", is_india=is_india)
    # Unlisted Indian cities and work-from-anywhere roles rank after your listed cities but before Abroad.
    other = prefs.index("abroad") - 0.5 if "abroad" in prefs else float(n)
    rank: float | None = None
    for i, pref in enumerate(prefs):
        if pref == "abroad":
            continue
        pattern = LOCATION_ALIASES.get(pref, re.escape(pref))
        if re.search(pattern, loc, re.I):
            rank = i
            break
    if rank is None:
        if is_india:
            rank = other  # another Indian city: fine (willing to relocate), lower priority
        elif remote and (not loc.strip() or GLOBAL_REMOTE.search(loc) or re.fullmatch(r"\s*remote\s*", loc, re.I)):
            if not profile.targeting.remote_ok:
                return Verdict(False, "Remote role, and remote is off", is_india=False)
            rank = other
        elif not loc.strip():
            rank = n + 1  # unknown location: keep, lowest priority
        elif "abroad" in prefs:
            rank = prefs.index("abroad")
        else:
            return Verdict(False, f"Outside your locations ({loc[:60]})")
    score = round(1 - rank / (n + 2), 3)
    return Verdict(True, is_india=is_india, location_rank=rank, location_score=score)


def min_years_required(description: str) -> int | None:
    """Smallest required years of experience mentioned in a sentence about experience (not 'preferred')."""
    found: list[int] = []
    for sentence in re.split(r"(?<=[.;\n•])", description):
        if "experience" not in sentence.lower() or OPTIONAL_HINT.search(sentence):
            continue
        for m in YEARS.finditer(sentence):
            n = int(m.group(1))
            if n <= 20:
                found.append(n)
    return min(found) if found else None


def pay_too_low(text: str, job_type: JobType, profile: Profile) -> str | None:
    t = profile.targeting
    if job_type == JobType.INTERNSHIP and t.min_stipend_inr_per_month:
        amounts = []
        for m in MONTHLY.finditer(text):
            low = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
            high = float(m.group(3).replace(",", "")) * (1000 if m.group(4) else 1) if m.group(3) else low
            v = max(low, high)  # a range counts at its top end
            if v >= 500:
                amounts.append(v)
        if not amounts:
            for m in BARE_RANGE.finditer(text):
                v = max(float(m.group(1).replace(",", "")), float(m.group(2).replace(",", "")))
                if 500 <= v < 100000:
                    amounts.append(v)
        if amounts and max(amounts) < t.min_stipend_inr_per_month:
            return f"Stipend ₹{int(max(amounts)):,}/month is below your ₹{t.min_stipend_inr_per_month:,} minimum"
    if job_type == JobType.FULL_TIME and t.min_ctc_lpa:
        lpas = [float(m.group(2) or m.group(1)) for m in LPA.finditer(text)]
        lpas += [float(m.group(2) or m.group(1)) for m in LAKHS.finditer(text)]
        lpas += [float((m.group(2) or m.group(1)).replace(",", "")) / 100000 for m in ANNUAL.finditer(text)]
        lpas = [x for x in lpas if 0.1 <= x <= 200]
        if lpas and max(lpas) < t.min_ctc_lpa:
            return f"Pay {max(lpas):g} LPA is below your {t.min_ctc_lpa:g} LPA minimum"
    return None


def check_full(title: str, location: str, remote: bool, description: str, compensation: str | None,
               employment_type: str | None, profile: Profile) -> Verdict:
    reason = check_title(title, profile)
    if reason:
        return Verdict(False, reason)
    v = check_location(location, remote, profile)
    if not v.ok:
        return v
    v.job_type = job_type_for(title, employment_type)
    desc = description or ""
    v.entry_signal = bool(ENTRY_STRONG.search(title)) or bool(re.search(r"\b0\s*(?:-|–|to)\s*[12]\s*years?", desc, re.I))
    v.min_years = min_years_required(desc)
    if v.job_type == JobType.FULL_TIME and v.min_years is not None and v.min_years >= 2 and not v.entry_signal:
        return Verdict(False, f"Needs {v.min_years}+ years of experience", job_type=v.job_type)
    if not v.is_india:
        # Abroad, a fresher only realistically gets in through graduate / entry-level programs, which also
        # tend to be the ones that sponsor visas. Plain "Software Engineer" abroad is almost never that.
        if v.job_type == JobType.FULL_TIME and not v.entry_signal:
            return Verdict(False, "Abroad and not a graduate / entry-level program", job_type=v.job_type)
        if NO_SPONSOR.search(desc) and needs_sponsorship(profile, country_of(location)):
            return Verdict(False, "Abroad and the posting can't sponsor a visa", job_type=v.job_type)
        if v.job_type == JobType.INTERNSHIP and FOREIGN_STUDENT.search(desc):
            return Verdict(False, "Only for students enrolled at universities in that country", job_type=v.job_type)
    low = pay_too_low(f"{compensation or ''}\n{desc}", v.job_type, profile)
    if low:
        return Verdict(False, low, job_type=v.job_type)
    return v
