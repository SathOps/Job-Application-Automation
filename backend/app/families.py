"""Which of your role families (and so which resume) a job belongs to.

Three steps, most reliable first:
1. The title, when it clearly names the role. The job's function wins over a word in its product: "Product Design
   Intern for AI Agents Platform" is a design role, not an agentic-AI one.
2. The job description, for vague titles ("Member of Technical Staff", "Consultant Intern", "Engineer, DDEG"):
   the family whose skills it asks for most.
3. The matcher's (Gemini's) guess, except Agentic AI: Gemini leaned on your ranking and gave the Agentic AI resume
   to plain ML, software and design jobs (2026-11-30). It's only used when the title or description is about agents.
"""

from __future__ import annotations

import re

from app.profile import Profile

AGENTIC = "agentic_ai_engineer"

# First match wins: the job's function first (design, product, data), then agents, then the AI / software roles.
TITLE_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("ui_ux_designer", re.compile(r"\bui\s*/?\s*ux\b|\bux\b|user experience|product design(er)?\b|interaction design|"
                                  r"\bui designer|web design(er)?\b", re.I)),
    ("graphic_designer", re.compile(r"graphic|visual design|motion design|brand design|illustrat|video edit", re.I)),
    ("product_executive", re.compile(r"\bproduct (manager|management|executive|analyst|owner|intern|associate)|"
                                     r"associate product|\bapm\b", re.I)),
    (AGENTIC, re.compile(r"\bagents?\b|\bagentic\b|multi-agent", re.I)),
    ("data_scientist", re.compile(r"data scien|data analy|analytics|business analyst|\bbi\b|business intelligence", re.I)),
    ("ai_ml_engineer", re.compile(r"\bai\s*(/|&|and)\s*ml\b|\bml\s*(/|&|and)\s*ai\b", re.I)),  # "AI/ML Engineer"
    ("ml_engineer", re.compile(r"machine learning|\bml\b|\bmlops\b|computer vision|deep learning", re.I)),
    ("ai_engineer", re.compile(r"\bai engineer|applied ai|gen ?ai|generative ai|\bllm|\bai developer|ai application|"
                               r"ai product engineer|prompt engineer", re.I)),
    ("ai_ml_engineer", re.compile(r"\bai\b|artificial intelligence|machine learning|\bml\b|deep learning|\bnlp\b|"
                                  r"research (intern|engineer|scientist)|"
                                  r"applied scien|perception|robotics", re.I)),
    ("full_stack_developer", re.compile(r"full[- ]?stack|front[- ]?end|web develop|\breact\b|\bmern\b", re.I)),
    ("software_engineer", re.compile(r"software|(python|java|c\+\+|golang|backend|application|app) develop|\bsde\b|\bswe\b|back[- ]?end|developer|programmer|security engineer|"
                                     r"engineering intern|new grad|platform engineer|forward deployed", re.I)),
]

# What each family's job descriptions ask for (counted in the description; a few hits decide a vague title)
TEXT_SIGNALS: dict[str, re.Pattern[str]] = {
    AGENTIC: re.compile(r"\bai agents?\b|\bagentic\b|multi-agent|langgraph|crewai|autogen|tool[- ]calling|"
                        r"function[- ]calling|\bmcp\b|autonomous agents?|agent (framework|workflow)s?", re.I),
    "ai_engineer": re.compile(r"\bllms?\b|large language model|gen(erative)? ?ai|\brag\b|retrieval[- ]augmented|prompt|"
                              r"\bgpt|openai|anthropic|embeddings?|vector (db|database|search)|langchain|hugging ?face", re.I),
    "ml_engineer": re.compile(r"machine learning|deep learning|pytorch|tensorflow|keras|model training|computer vision|"
                              r"\bmlops\b|neural network|scikit|\bcnn\b|transformer models?", re.I),
    "ai_ml_engineer": re.compile(r"artificial intelligence|\bai/ml\b|\bml/ai\b|\bnlp\b|natural language", re.I),
    "data_scientist": re.compile(r"data analy|analytics|statistic|tableau|power ?bi|dashboards?|\bsql\b|excel|"
                                 r"a/b test|data visuali[sz]ation|pandas", re.I),
    "software_engineer": re.compile(r"software engineer|back[- ]?end|\bjava\b|\bc\+\+|golang|\bgo\b|distributed systems|"
                                    r"microservices|\bapis?\b|data structures|algorithms|system design|kubernetes|"
                                    r"\bcloud\b|devops|linux", re.I),
    "full_stack_developer": re.compile(r"full[- ]?stack|front[- ]?end|\breact\b|next\.?js|node\.?js|javascript|"
                                       r"typescript|\bhtml\b|\bcss\b|web (app|application|development)", re.I),
    "ui_ux_designer": re.compile(r"\bfigma\b|\bux\b|user experience|wireframe|prototyp|user research|"
                                 r"interaction design|design systems?", re.I),
    "graphic_designer": re.compile(r"photoshop|illustrator|graphic design|branding|after effects|visual design|"
                                   r"social media (creatives|posts)|canva", re.I),
    "product_executive": re.compile(r"product manag|roadmap|\bprd\b|go-to-market|product strategy|user stories", re.I),
}
# when two families tie on the description: the more general resume (never Agentic AI by default)
TIE_ORDER = ["ai_ml_engineer", "software_engineer", "ml_engineer", "ai_engineer", "data_scientist",
             "full_stack_developer", AGENTIC, "ui_ux_designer", "graphic_designer", "product_executive"]
MIN_HITS = 3


def family_from_title(title: str, families: list[str]) -> str | None:
    """The family the title clearly names, among the ones you have; None when the title doesn't say."""
    for key, rx in TITLE_RULES:
        if key in families and rx.search(title or ""):
            return key
    return None


def family_from_text(text: str, families: list[str]) -> str | None:
    """The family a job description asks for most (at least MIN_HITS mentions); None when it doesn't say."""
    if not text:
        return None
    scores = {k: min(len(rx.findall(text)), 15) for k, rx in TEXT_SIGNALS.items() if k in families}
    if "ai_ml_engineer" in scores:  # AI/ML covers both: it collects the ML and LLM signals too, at a discount
        scores["ai_ml_engineer"] += (scores.get("ml_engineer", 0) + scores.get("ai_engineer", 0)) // 2
    best = max(scores.values(), default=0)
    if best < MIN_HITS:
        return None
    tops = [k for k, v in scores.items() if v == best]
    return min(tops, key=lambda k: TIE_ORDER.index(k) if k in TIE_ORDER else 99)


def weak_fit(title: str, family: str | None, score: float, company: str, profile: Profile,
             offline: bool = False) -> str | None:
    """Why a match isn't good enough to apply to (None when it is). A job whose title isn't one of your roles needs a
    stronger match, and so do the role families you set a higher bar for. Dream companies keep the ordinary bar; so do
    keyword scores (AI matching off), which run lower."""
    s = profile.settings
    need = min(s.min_match_score, 0.35) if offline else s.min_match_score
    named = family_from_title(title, [f.key for f in profile.targeting.role_families])
    if not offline and not profile.is_dream_company(company):
        if not named:
            need = max(need, s.min_match_score_unnamed)
        else:
            need = max(need, s.min_match_score_by_family.get(family or "", 0))
    if score >= need:
        return None
    percent = f"{round(score * 100)}%"
    return f"Weak match ({percent})" if named or score < s.min_match_score else f"Not one of your roles ({percent} match)"


def about_agents(title: str, description: str) -> bool:
    return bool(re.search(r"\bagents?\b|\bagentic\b", title or "", re.I)) or \
        len(TEXT_SIGNALS[AGENTIC].findall(description or "")) >= 2


def refine(title: str, guessed: str | None, families: list[str], description: str = "") -> str | None:
    """Title first, then the description, then the matcher's guess (Agentic AI only when it's about agents).
    The matcher's "none" (not a role for you) stays none."""
    if guessed is None:
        return None
    by_title = family_from_title(title, families)
    if by_title:
        return by_title
    by_text = family_from_text(f"{title}\n{description or ''}", families)
    if by_text:
        return by_text
    if guessed == AGENTIC and not about_agents(title, description):
        for fallback in ("ai_ml_engineer", "software_engineer"):
            if fallback in families:
                return fallback
    return guessed
