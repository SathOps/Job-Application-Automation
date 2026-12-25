"""The job title picks the resume when it clearly names the role (Agentic AI only for agent roles)."""

import pytest

from app import families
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
    assert refine("Member of Technical Staff, Intern", "ml_engineer", ALL) == "ml_engineer"
    # except Agentic AI with nothing about agents in the title or description (2026-11-30)
    assert refine("Member of Technical Staff, Intern", "agentic_ai_engineer", ALL) == "ai_ml_engineer"
    assert refine("Member of Technical Staff, Intern", "agentic_ai_engineer", ALL,
                  "You'll build AI agents with tool calling for our agentic platform.") == "agentic_ai_engineer"
    assert refine("AI/ML Research Intern", "agentic_ai_engineer", ALL) == "ai_ml_engineer"
    assert refine("Software Engineering Intern", None, ALL) is None          # "not a fit" stays not a fit
    assert family_from_title("ML Engineer", ["ai_ml_engineer"]) == "ai_ml_engineer"  # only families you have


KEYS = ["agentic_ai_engineer", "ai_engineer", "ai_ml_engineer", "software_engineer", "ml_engineer", "data_scientist",
        "full_stack_developer", "graphic_designer", "ui_ux_designer", "product_executive"]


@pytest.mark.parametrize(("title", "description", "want"), [
    # the job's function beats a word in its product
    ("Product Design Intern for AI and Human Agents Platform", "", "ui_ux_designer"),
    ("AI Film Maker/Video Editor- Full Time Intern", "", "graphic_designer"),
    ("Software Engineer - Platforms & Productivity", "", "software_engineer"),
    ("Machine Learning Internship", "", "ml_engineer"),
    ("AI Engineer", "", "ai_engineer"),
    ("Python Development Intern", "", "software_engineer"),
    ("Applied Scientist Intern", "", "ai_ml_engineer"),
    ("AI Agent Development Intern", "", "agentic_ai_engineer"),
    # vague titles: the description decides
    ("Member of Technical Staff, Intern", "We build LLM products: RAG pipelines, prompt design, embeddings, GPT-4 "
     "evaluation and generative AI features.", "ai_engineer"),
    ("Consultant Intern", "Build dashboards in Power BI and Tableau, SQL queries, statistics and analytics reports.",
     "data_scientist"),
    ("Engineer", "Design AI agents with LangGraph, tool calling and multi-agent workflows; MCP servers.", "agentic_ai_engineer"),
    # vague title, nothing in the description: Gemini's Agentic guess isn't trusted without agents
    ("Join our Internship Community", "", "ai_ml_engineer"),
])
def test_resume_family_from_title_then_description(title, description, want):
    assert families.refine(title, "agentic_ai_engineer", KEYS, description) == want


def test_not_a_role_for_you_stays_none():
    assert families.refine("Sales Executive", None, KEYS, "cold calling") is None


def test_a_loose_match_is_not_enough(profile):
    from app.families import weak_fit

    profile = profile.model_copy(deep=True)
    st = profile.settings
    st.min_match_score, st.min_match_score_unnamed = 0.55, 0.75
    st.min_match_score_by_family = {"software_engineer": 0.7}
    assert weak_fit("AI Intern", "ai_ml_engineer", 0.6, "Acme", profile) is None
    assert weak_fit("Software Engineer Intern", "software_engineer", 0.6, "Acme", profile) == "Weak match (60%)"
    assert weak_fit("Software Engineer Intern", "software_engineer", 0.6, "Google", profile) is None  # dream company
    assert weak_fit("Traffic Simulation Lead", "ai_ml_engineer", 0.7, "Acme", profile) == \
        "Not one of your roles (70% match)"
    assert weak_fit("Summer Intern", "ai_ml_engineer", 0.8, "Acme", profile) is None
    assert weak_fit("Summer Intern", "ai_ml_engineer", 0.4, "Acme", profile, offline=True) is None


def test_jobs_found_earlier_are_checked_again_before_queueing(session, profile):
    from app.discovery import off_role
    from app.models import Job

    profile = profile.model_copy(deep=True)
    profile.targeting.avoid_roles = ["Operations"]
    job = Job(source="keka", external_id="acme:1", url="https://x.test/1", company="Acme", title="Operations Intern",
              role_family="ai_ml_engineer", match_score=0.9, match_reason="x")
    assert off_role(job, profile) == "Role type you never apply to (Operations)"
    job.title = "AI Intern"
    assert off_role(job, profile) is None
