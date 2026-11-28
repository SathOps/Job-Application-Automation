"""Keyword vocabulary for the ATS keyword check.

Each term has a canonical name and the ways job descriptions write it. Plain aliases match
case-insensitively on word boundaries; aliases starting with "re:" are regular expressions run on the
original text (case-sensitive unless they start with (?i)), for words that are also ordinary English
("React", "Express", "REST", "Go", "C", "R"...).

Your own skills from profile.yaml are added automatically, so this list mainly needs the terms you
*don't* have yet, so the checker can tell you when jobs keep asking for them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

# canonical: [aliases]   (the canonical name itself is always an alias unless it starts with "re:")
TERMS: dict[str, list[str]] = {
    # languages
    "Python": [], "Java": [], "SQL": [], "JavaScript": ["re:\\bJS\\b"], "TypeScript": [],
    "C++": ["cpp"], "C#": [], "Go": ["golang", "re:\\bGo\\b(?=\\s*(,|/|\\)|and\\b|or\\b|programming|language))"],
    "Rust": ["re:\\bRust\\b"], "Kotlin": [], "Swift": ["re:\\bSwift\\b"], "Scala": [], "Ruby": [], "PHP": [],
    "R": ["re:(?<![\\w&./-])R(?=\\s*(,|/|\\)|and\\b|or\\b|programming|language|studio))"],
    "C": ["re:(?<![\\w&./+#-])C(?=\\s*(,|/|\\)|and\\b|or\\b|programming|language))(?![+#])"],
    "HTML": ["html5"], "CSS": ["css3"], "Bash": ["shell scripting", "shell script"],
    # web
    "React": ["re:\\bReact(\\.js|JS)?\\b", "reactjs", "react.js"], "Next.js": ["nextjs", "next js"],
    "Node.js": ["nodejs", "node js", "re:\\bNode\\b"], "Express": ["re:\\bExpress(\\.js|JS)?\\b", "expressjs"],
    "Angular": [], "Vue": ["vue.js", "vuejs"], "Svelte": [], "Redux": [], "Tailwind CSS": ["tailwind"],
    "Astro": [], "Vite": [], "Webpack": [], "Storybook": [], "Framer Motion": [], "TanStack Query": ["react query"],
    "FastAPI": [], "Django": [], "Flask": [], "Spring Boot": ["re:\\bSpring (Boot|Framework|MVC)\\b"], ".NET": ["dotnet", "asp.net"],
    "REST APIs": ["re:\\bREST(ful)?\\b", "restful"], "GraphQL": [], "gRPC": [], "WebSockets": ["websocket"],
    "Microservices": ["microservice"], "PWA": ["progressive web app"], "JWT": ["json web token"],
    "Responsive Design": ["responsive web", "mobile-responsive", "responsive layouts"], "Accessibility": ["wcag", "a11y"],
    "Internationalization": ["i18n", "i18next", "localization"],
    # data / backend
    "PostgreSQL": ["postgres"], "MySQL": [], "MongoDB": [], "SQLite": [], "Redis": [], "NoSQL": [],
    "SQLAlchemy": [], "Kafka": [], "Elasticsearch": [], "Spark": ["re:\\b(Apache )?Spark\\b", "pyspark"],
    "Airflow": [], "Hadoop": [], "Snowflake": [], "dbt": [], "ETL": ["data pipeline", "data pipelines"],
    "Pandas": [], "NumPy": [], "Data Analysis": ["data analytics", "data analyst"], "Statistics": ["statistical"],
    "Data Visualization": ["dashboards", "dashboard"], "Tableau": [], "Power BI": ["powerbi"],
    "Excel": ["re:\\b(MS |Microsoft )?Excel\\b"], "A/B Testing": ["a/b test", "ab testing", "experimentation"],
    # cloud / devops
    "AWS": ["amazon web services"], "GCP": ["google cloud"], "Azure": [], "Docker": ["containers", "containerization"],
    "Kubernetes": ["k8s"], "Terraform": [], "Linux": ["unix"], "CI/CD": ["ci / cd", "continuous integration",
                                                                      "continuous delivery", "continuous deployment"],
    "GitHub Actions": [], "GitLab CI": [], "Jenkins": [], "Git": [], "Vercel": [], "Serverless": [],
    # engineering practice
    "Data Structures": [], "Algorithms": ["algorithm"], "OOP": ["object-oriented", "object oriented"],
    "System Design": [], "Distributed Systems": ["distributed system"], "Unit Testing": ["unit test", "unit tests"],
    "pytest": [], "Jest": [], "Cypress": [], "Playwright": [], "Selenium": [], "Debugging": ["debug"],
    "Code Review": ["code reviews"], "Agile": [], "Scrum": [], "Jira": [], "Confluence": [], "Notion": ["re:\\bNotion\\b"],
    "Documentation": ["technical writing"], "Performance Optimization": ["performance tuning", "performance optimisation"],
    "Cybersecurity": ["application security", "security engineering", "infosec", "secure coding"],
    # AI / ML
    "Machine Learning": ["re:\\bML\\b"], "Deep Learning": [], "Artificial Intelligence": ["re:\\bAI\\b"],
    "Generative AI": ["genai", "gen ai", "generative"], "LLMs": ["llm", "large language model", "large language models"],
    "RAG": ["re:\\bRAG\\b", "retrieval-augmented generation", "retrieval augmented generation"],
    "Agentic AI": ["agentic", "ai agents", "ai agent", "llm agents", "autonomous agents", "agent frameworks"], "Multi-Agent Systems": ["multi-agent", "multi agent"],
    "LangChain": [], "LangGraph": [], "LlamaIndex": ["llama index", "llama-index"], "CrewAI": [], "AutoGen": [],
    "Prompt Engineering": ["prompting", "prompt design", "prompts"], "Fine-tuning": ["fine tuning", "finetuning",
                                                                                     "lora", "peft", "rlhf"],
    "Vector Databases": ["vector database", "vector db", "vector store", "pinecone", "weaviate", "qdrant", "milvus",
                         "pgvector", "chromadb", "faiss"],
    "Embeddings": ["embedding"], "Semantic Search": ["vector search", "hybrid search", "hybrid retrieval"],
    "Function Calling": ["tool calling", "tool use"], "MCP": ["model context protocol"],
    "Structured Outputs": ["structured output", "json schema"], "Pydantic": [],
    "LLM Evaluation": ["re:(?i)\\bevals?\\b", "evaluation framework", "llm evaluation"],
    "OpenAI": ["gpt-4", "gpt-4o", "chatgpt", "re:\\bGPT\\b"], "Anthropic": ["claude"], "Gemini": [], "Ollama": [],
    "Hugging Face": ["huggingface"], "Transformers": ["transformer"], "PyTorch": [], "TensorFlow": [], "Keras": [],
    "scikit-learn": ["sklearn", "scikit learn"], "XGBoost": [], "OpenCV": [], "NLP": ["natural language processing"],
    "Computer Vision": ["image classification", "object detection"], "CNN": ["cnns", "convolutional neural network"],
    "RNN": ["rnns", "lstm", "gru", "recurrent neural network"], "Neural Networks": ["neural network"],
    "Reinforcement Learning": [], "Feature Engineering": ["feature selection"], "Model Deployment": [
        "model serving", "deploy models", "deploying models", "inference"], "MLOps": [], "MLflow": [],
    "Weights & Biases": ["wandb", "weights and biases"], "Explainable AI": ["xai", "interpretability", "shap"],
    "Recommendation Systems": ["recommender", "recommendation system", "recommendation engine"],
    "Time Series": ["forecasting"], "GPU": ["cuda"], "Streamlit": [], "Gradio": [], "Jupyter": ["notebooks"],
    "Model Evaluation": ["precision", "recall", "f1"],
    # design
    "Figma": [], "Sketch": ["re:\\bSketch\\b"], "Adobe XD": ["re:\\bXD\\b"], "Photoshop": [], "Illustrator": [],
    "After Effects": [], "InDesign": [], "Premiere Pro": ["premiere"], "Lightroom": [], "Blender": [],
    "Cinema 4D": ["c4d"], "Canva": [], "Adobe Creative Suite": ["creative cloud", "adobe creative"],
    "Typography": [], "Branding": ["brand identity", "brand guidelines", "brand design"],
    "Visual Identity": ["visual design"], "Layout": ["layouts"], "Motion Graphics": ["motion design", "animation",
                                                                                  "animations"],
    "Video Editing": ["video editor", "video production"], "Illustration": ["illustrations"], "Print Design": [
        "print"], "Social Media": [], "Packaging": [], "Storyboarding": ["storyboard", "storyboards"],
    "Color Theory": [], "Presentation Design": ["presentations", "pitch decks"],
    "UI Design": ["user interface", "ui designer", "ui/ux", "ui / ux"],
    "UX Design": ["user experience", "ux designer", "ui/ux", "ui / ux", "re:\\bUX\\b"], "User Research": ["ux research",
                                                                                      "user interviews"],
    "Usability Testing": ["usability"], "Wireframing": ["wireframe", "wireframes"], "Prototyping": [
        "prototype", "prototypes"], "Design Systems": ["design system", "component library"],
    "Information Architecture": [], "User Flows": ["user flow", "user journey", "journey maps", "journey mapping"],
    "Interaction Design": [], "Personas": ["persona"], "Design Thinking": [],
    # product / business
    "Product Management": ["product manager", "product owner"], "Roadmap": ["roadmaps", "roadmapping"],
    "PRD": ["product requirements", "requirements documents"], "User Stories": ["user story"],
    "Requirements Gathering": ["requirements gathering", "gather requirements", "requirements analysis"], "Stakeholder Management": ["stakeholder", "stakeholders"],
    "KPIs": ["kpi", "okrs", "success metrics"], "Market Research": ["competitive analysis", "competitor analysis"],
    "Go-to-Market": ["go to market", "re:\\bGTM\\b"], "Product Analytics": ["mixpanel", "amplitude",
                                                                            "google analytics"],
    "Prioritization": ["prioritize", "prioritise"], "Customer Research": ["customer feedback", "customer interviews"],
    # soft skills (counted, but weighted less)
    "Communication": ["communicate", "communication skills"], "Leadership": [], "Teamwork": [
        "re:(?i)\\bcollaborat\\w*", "cross-functional"], "Problem Solving": ["problem-solving"],
    "Ownership": [], "Mentoring": ["mentor", "mentored", "mentors", "mentorship"], "Client Management": ["client handling", "client-facing", "client communication"],
}

# Ordinary English words too: matched only through their "re:" aliases, never as plain lowercase text.
NO_PLAIN = {"Go", "R", "C", "Rust", "Swift", "Spark", "Express", "React", "Excel", "Sketch", "Notion", "REST APIs",
            "Machine Learning", "Artificial Intelligence", "RAG", "Node.js", "Adobe XD"}
# Generic words that show up in profile skill lists but mean nothing as ATS keywords.
IGNORE_FROM_PROFILE = {"operations", "problem solving", "documentation", "leadership", "team coordination",
                       "tight deadlines", "working style", "fundamentals", "problem-solving"}

SOFT = {"Communication", "Leadership", "Teamwork", "Problem Solving", "Ownership", "Mentoring", "Client Management"}

# Used when there aren't enough saved job descriptions for a family yet.
FAMILY_CORE: dict[str, list[str]] = {
    "agentic_ai_engineer": ["Python", "LLMs", "RAG", "Agentic AI", "Multi-Agent Systems", "LangChain", "LangGraph",
                            "Prompt Engineering", "Vector Databases", "Embeddings", "Function Calling",
                            "LLM Evaluation", "Structured Outputs", "OpenAI", "Hugging Face", "FastAPI",
                            "REST APIs", "Docker", "Git", "Machine Learning", "PyTorch", "Fine-tuning", "AWS",
                            "Generative AI", "Semantic Search"],
    "ai_engineer": ["Python", "LLMs", "Generative AI", "RAG", "Prompt Engineering", "LLM Evaluation", "Embeddings",
                    "Vector Databases", "Semantic Search", "Structured Outputs", "Function Calling", "OpenAI",
                    "Hugging Face", "LangChain", "Fine-tuning", "FastAPI", "REST APIs", "Docker", "AWS", "SQL",
                    "Machine Learning", "PyTorch", "Transformers", "Git", "Agentic AI"],
    "ai_ml_engineer": ["Python", "Machine Learning", "Deep Learning", "PyTorch", "TensorFlow", "scikit-learn",
                       "NLP", "LLMs", "RAG", "Transformers", "Hugging Face", "Computer Vision", "Pandas", "NumPy",
                       "SQL", "Model Deployment", "MLOps", "Docker", "AWS", "Statistics", "Feature Engineering",
                       "Generative AI", "Model Evaluation", "Git"],
    "ml_engineer": ["Python", "Machine Learning", "Deep Learning", "PyTorch", "TensorFlow", "scikit-learn", "XGBoost",
                    "Computer Vision", "OpenCV", "CNN", "Feature Engineering", "Model Deployment", "MLOps", "MLflow",
                    "Docker", "SQL", "Pandas", "NumPy", "Statistics", "Model Evaluation", "AWS", "Spark", "GPU",
                    "Time Series", "Git"],
    "data_scientist": ["Python", "SQL", "Statistics", "Pandas", "NumPy", "Data Analysis", "Data Visualization",
                       "Machine Learning", "scikit-learn", "Excel", "Power BI", "Tableau", "A/B Testing",
                       "Feature Engineering", "Model Evaluation", "Deep Learning", "XGBoost", "R", "Spark",
                       "Data Cleaning", "Communication", "Git"],
    "software_engineer": ["Java", "Python", "C++", "JavaScript", "SQL", "Data Structures", "Algorithms", "OOP",
                          "System Design", "Distributed Systems", "REST APIs", "Microservices", "Git", "Linux",
                          "Docker", "AWS", "Unit Testing", "CI/CD", "Agile", "PostgreSQL", "Debugging",
                          "Code Review", "Kubernetes"],
    "full_stack_developer": ["JavaScript", "TypeScript", "React", "Next.js", "Node.js", "Express", "HTML", "CSS",
                             "Tailwind CSS", "REST APIs", "GraphQL", "PostgreSQL", "MongoDB", "SQL", "FastAPI",
                             "Python", "Git", "Docker", "AWS", "CI/CD", "Responsive Design", "Unit Testing",
                             "Accessibility", "JWT", "Redux"],
    "graphic_designer": ["Photoshop", "Illustrator", "InDesign", "After Effects", "Premiere Pro", "Figma", "Canva",
                         "Adobe Creative Suite", "Typography", "Branding", "Visual Identity", "Layout",
                         "Motion Graphics", "Video Editing", "Illustration", "Print Design", "Social Media",
                         "Color Theory", "Presentation Design", "Packaging", "Communication"],
    "ui_ux_designer": ["Figma", "UI Design", "UX Design", "User Research", "Usability Testing", "Wireframing",
                       "Prototyping", "Design Systems", "Information Architecture", "User Flows",
                       "Interaction Design", "Accessibility", "Responsive Design", "Personas", "Design Thinking",
                       "Typography", "Adobe XD", "HTML", "CSS", "Communication", "Teamwork"],
    "product_executive": ["Product Management", "Roadmap", "PRD", "User Stories", "Requirements Gathering",
                          "Stakeholder Management", "KPIs", "Market Research", "SQL", "Data Analysis",
                          "Product Analytics", "A/B Testing", "Agile", "Scrum", "Jira", "Prioritization",
                          "User Research", "Wireframing", "Figma", "Go-to-Market", "Excel", "Communication"],
}


@dataclass(frozen=True)
class Term:
    name: str
    patterns: tuple[tuple[re.Pattern[str], bool], ...]  # (pattern, run_on_original_case)

    def found_in(self, text: str, lower: str) -> bool:
        return any(p.search(text if orig else lower) for p, orig in self.patterns)


def _plain(alias: str) -> re.Pattern[str]:
    a = re.escape(alias.lower()).replace("\\ ", r"[\s\-]+")
    return re.compile(rf"(?<![a-z0-9]){a}(?![a-z0-9])")


def make_term(name: str, aliases: Iterable[str]) -> Term:
    pats: list[tuple[re.Pattern[str], bool]] = []
    raw_aliases = list(aliases)
    if name not in NO_PLAIN:
        raw_aliases.insert(0, name)
    for a in raw_aliases:
        if a.startswith("re:"):
            pats.append((re.compile(a[3:]), True))
        else:
            pats.append((_plain(a), False))
    return Term(name, tuple(pats))


_SPLIT_OK = re.compile(r"^[A-Za-z][\w.+#-]*$")


def profile_skill_names(raw: dict[str, Any]) -> list[str]:
    """Every skill / tool named anywhere in the profile's skills, experience stacks and project stacks."""
    names: list[str] = []

    def add(x: Any) -> None:
        if isinstance(x, list):
            for i in x:
                add(i)
        elif isinstance(x, dict):
            for v in x.values():
                add(v)
        elif isinstance(x, str):
            item = re.sub(r"\s*\(.*?\)", "", x).strip()
            if not item:
                return
            names.append(item)
            if "/" in item and item not in ("CI/CD", "A/B Testing", "UI/UX"):
                names.extend(p.strip() for p in item.split("/") if len(p.strip()) > 2 and _SPLIT_OK.match(p.strip()))

    skills = dict(raw.get("skills") or {})
    skills.pop("never_claim", None)
    skills.pop("soft", None)
    add(skills)
    for e in raw.get("experience") or []:
        add(e.get("stack") or [])
    for p in raw.get("projects") or []:
        add(p.get("stack") or [])
    for fam in ((raw.get("resume") or {}).get("families") or {}).values():
        add((fam or {}).get("skills") or {})
    return list(dict.fromkeys(names))


@lru_cache(maxsize=4)
def _base_terms() -> tuple[Term, ...]:
    return tuple(make_term(n, a) for n, a in TERMS.items())


def vocabulary(raw: dict[str, Any] | None = None) -> list[Term]:
    terms = list(_base_terms())
    if raw:
        known_lower = {t.name.lower() for t in terms}
        for name in profile_skill_names(raw):
            low = name.lower()
            if low in known_lower or len(low) < 2 or low in IGNORE_FROM_PROFILE:
                continue
            # skip profile entries an existing term already recognises (e.g. "TensorFlow/Keras")
            if any(t.found_in(name, low) for t in terms):
                continue
            terms.append(make_term(name, []))
            known_lower.add(low)
    return terms


def terms_in(text: str, terms: list[Term]) -> set[str]:
    low = text.lower()
    return {t.name for t in terms if t.found_in(text, low)}
