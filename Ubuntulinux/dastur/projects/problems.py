"""Faults of the site, shown under a project (TZ FR-E14): from its last check and its runs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from projects.models import Project
from projects.services import project_dir
from yoriqnoma_core.explorer.problems import LEVEL_UZ, ORDER, Problem, read_problems

NAME = "problems.json"


@dataclass
class ProblemGroup:
    """One kind of fault and the places it was seen at."""

    level: str
    title: str
    advice: str
    places: list[Problem]

    @property
    def level_name(self) -> str:
        return LEVEL_UZ[self.level]

    @property
    def total(self) -> int:
        return len(self.places)


def sources(project: Project) -> list[Path]:
    """The last check (each role has a file) and the newest run of every role."""
    found: list[Path] = []
    checks = project_dir(project) / "checks"
    if checks.is_dir():
        for folder in sorted((p for p in checks.iterdir() if p.is_dir()), reverse=True):
            files = [folder / NAME, *sorted(folder.glob(f"*/{NAME}"))]
            files = [f for f in files if f.is_file()]
            if files:
                found += files
                break
    roles: set[str] = set()
    for run in project.runs.order_by("-pk"):
        path = Path(run.run_dir) / NAME
        if run.role not in roles and path.is_file():
            roles.add(run.role)
            found.append(path)
    return found


def site_problems(project: Project) -> list[ProblemGroup]:
    """The same fault seen twice is shown once; the serious ones come first."""
    seen: dict[tuple[str, str, str], Problem] = {}
    for path in sources(project):
        for p in read_problems(path):
            key = (p.kind, p.title, p.where)
            if key in seen:
                seen[key].count = max(seen[key].count, p.count)
            else:
                seen[key] = p
    groups: dict[tuple[str, str], ProblemGroup] = {}
    for p in seen.values():
        group = groups.setdefault((p.kind, p.title), ProblemGroup(p.level, p.title, p.advice, []))
        group.places.append(p)
    for group in groups.values():
        group.places.sort(key=lambda p: p.where)
    return sorted(groups.values(), key=lambda g: (ORDER[g.level], -g.total, g.title))
