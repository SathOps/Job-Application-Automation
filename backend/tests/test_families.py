"""The job title picks the resume when it clearly names the role (Agentic AI only for agent roles)."""

import pytest

from app.families import family_from_title, refine

ALL = ["agentic_ai_engineer", "ai_engineer", "ai_ml_engineer", "software_engineer", "ml_engineer", "data_scientist",
       "full_stack_developer", "graphic_designer", "ui_ux_designer", "product_executive"]


@pytest.mark.parametrize(("title", "family"), [
    ("AI/ML Research Intern", "ai_ml_engineer"),
    ("Artificial Intelligence (AI) Intern", "ai_ml_engineer"),
    ("Junior Artificial Intelligence (AI) Executive", "ai_ml_engineer"),
    ("Machine Learning Engineer", "ml_engineer"),
    ("Machine Learning Intern", "ml_engineer"),
    ("AI/ML Engineer Internship", "ai_ml_engineer"),
    ("AI & ML Intern", "ai_ml_engineer"),
    ("ML Engineer, Computer Vision", "ml_engineer"),
    ("AI Engineer Intern", "ai_engineer"),
    ("AI Prompt Engineering Intern", "ai_engineer"),
    ("AI Agent Engineer, Intern", "agentic_ai_engineer"),
    ("Forward Deployed Engineer - AI Agents", "agentic_ai_engineer"),
    ("Software Engineer, Agent (New Grad 2027)", "agentic_ai_engineer"),
    ("Software Engineering Intern", "software_engineer"),
    ("Security Engineer Intern", "software_engineer"),
    ("Software Intern, Autonomous Lab", "software_engineer"),
    ("Full Stack Developer Internship", "full_stack_developer"),
    ("Data Science Intern", "data_scientist"),
    ("UI/UX Design Intern", "ui_ux_designer"),
    ("Graphic Design Intern", "graphic_designer"),
    ("Associate Product Manager", "product_executive"),
])
def test_title_names_the_family(title, family):
    assert family_from_title(title, ALL) == family


def test_vague_titles_keep_the_matchers_choice():
    assert refine("Member of Technical Staff, Intern", "agentic_ai_engineer", ALL) == "agentic_ai_engineer"
    assert refine("AI/ML Research Intern", "agentic_ai_engineer", ALL) == "ai_ml_engineer"
    assert refine("Software Engineering Intern", None, ALL) is None          # "not a fit" stays not a fit
    assert family_from_title("ML Engineer", ["ai_ml_engineer"]) == "ai_ml_engineer"  # only families you have
