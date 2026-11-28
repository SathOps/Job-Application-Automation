"""Which of your role families (and so which resume) a job belongs to, from what the job title says it IS.

The matcher (Gemini or keywords) picks a family too, but it leaned on your ranking and put the Agentic AI resume
on plain AI/ML, software and security internships. A title that clearly names the role wins over that guess;
a vague title ("Intern", "Member of Technical Staff") keeps the matcher's choice.
"""

from __future__ import annotations

import re

# First match wins: the most specific roles come first.
TITLE_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("agentic_ai_engineer", re.compile(r"\bagents?\b|\bagentic\b|multi-agent", re.I)),
    ("ui_ux_designer", re.compile(r"\bui\s*/?\s*ux\b|\bux\b|user experience|product design(er)?\b|interaction design", re.I)),
    ("graphic_designer", re.compile(r"graphic|visual design|motion design|brand design|illustrat", re.I)),
    ("product_executive", re.compile(r"\bproduct (manager|management|executive|analyst|owner|intern|associate)|"
                                     r"associate product|\bapm\b", re.I)),
    ("data_scientist", re.compile(r"data scien|data analy|analytics|business analyst|\bbi\b|business intelligence", re.I)),
    ("ai_ml_engineer", re.compile(r"\bai\s*(/|&|and)\s*ml\b|\bml\s*(/|&|and)\s*ai\b", re.I)),  # "AI/ML Engineer"
    ("ml_engineer", re.compile(r"machine learning|\bml\b|\bmlops\b|computer vision|deep learning", re.I)),
    ("ai_engineer", re.compile(r"\bai engineer|applied ai|gen ?ai|generative ai|\bllm|\bai developer|ai application|"
                               r"ai product engineer|prompt engineer", re.I)),
    ("ai_ml_engineer", re.compile(r"\bai\b|artificial intelligence|machine learning|\bml\b|deep learning|\bnlp\b|"
                                  r"ai\s*/\s*ml|research (intern|engineer|scientist)", re.I)),
    ("full_stack_developer", re.compile(r"full[- ]?stack|front[- ]?end|web develop|\breact\b|\bmern\b", re.I)),
    ("software_engineer", re.compile(r"software|\bsde\b|\bswe\b|back[- ]?end|developer|programmer|security engineer|"
                                     r"engineering intern|new grad|platform engineer|forward deployed", re.I)),
]


def family_from_title(title: str, families: list[str]) -> str | None:
    """The family the title clearly names, among the ones you have; None when the title doesn't say."""
    for key, rx in TITLE_RULES:
        if key in families and rx.search(title or ""):
            return key
    return None


def refine(title: str, guessed: str | None, families: list[str]) -> str | None:
    """The matcher's family, unless the title clearly names another one you have. "none" stays none."""
    if guessed is None:
        return None
    return family_from_title(title, families) or guessed
