"""The list of company career sites the job finder checks (data/companies.yaml)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class CompanyBoard:
    name: str
    ats: str            # greenhouse | lever | ashby | smartrecruiters | workday | keka
    token: str = ""     # board id for greenhouse / lever / ashby / smartrecruiters / keka
    host: str = ""      # workday only, e.g. nvidia.wd5.myworkdayjobs.com
    site: str = ""      # workday only, e.g. NVIDIAExternalCareerSite
    enabled: bool = True

    @property
    def key(self) -> str:
        return f"{self.ats}:{self.token or self.host}"


def load_companies(path: Path) -> list[CompanyBoard]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    boards = []
    for ats, entries in (data.get("boards") or {}).items():
        for e in entries or []:
            if isinstance(e, str):
                e = {"token": e}
            boards.append(CompanyBoard(
                name=e.get("name") or (e.get("token") or e.get("host", "")).replace("-", " ").title(),
                ats=ats,
                token=str(e.get("token", "")),
                host=e.get("host", ""),
                site=e.get("site", ""),
                enabled=e.get("enabled", True),
            ))
    return boards
