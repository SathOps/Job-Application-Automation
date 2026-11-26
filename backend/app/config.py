"""Paths and runtime settings. Everything lives inside the project folder; nothing is hosted."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    project_root: Path
    data_dir: Path
    profile_path: Path
    resumes_dir: Path
    certificates_dir: Path
    database_url: str
    frontend_dist: Path
    companies_path: Path = PROJECT_ROOT / "data" / "companies.yaml"


def load_env() -> None:
    """Read secrets (GEMINI_API_KEY, …) from the project's .env file, if present."""
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env", override=False)


def get_settings() -> Settings:
    load_env()
    data_dir = Path(os.environ.get("JOBAPP_DATA_DIR", PROJECT_ROOT / "data"))
    db_path = Path(os.environ.get("JOBAPP_DB", data_dir / "tracker.db"))
    return Settings(
        companies_path=Path(os.environ.get("JOBAPP_COMPANIES", data_dir / "companies.yaml")),
        project_root=PROJECT_ROOT,
        data_dir=data_dir,
        profile_path=Path(os.environ.get("JOBAPP_PROFILE", data_dir / "profile.yaml")),
        resumes_dir=Path(os.environ.get("JOBAPP_RESUMES", PROJECT_ROOT / "resumes")),
        certificates_dir=PROJECT_ROOT / "certificates",
        database_url=f"sqlite:///{db_path}",
        frontend_dist=PROJECT_ROOT / "frontend" / "dist",
    )
