"""Normalized job record shared by every source."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Job:
    source: str                      # e.g. "linkedin", "naukri", "ats:greenhouse"
    title: str
    company: str
    url: str                         # direct apply / listing link
    location: str = ""
    description: str = ""            # plain text, may be a snippet
    experience_text: str = ""        # raw experience string if the board gives one ("0-2 Yrs")
    exp_min: float | None = None     # parsed years, filled by filters.parse_experience
    exp_max: float | None = None
    posted_at: datetime | None = None
    external_id: str = ""            # board-specific id, used for canonical URLs
    skills_hint: list[str] = field(default_factory=list)  # tags the board provides (Naukri key skills)
    is_remote: bool = False
    needs_detail: bool = False       # source can fetch a fuller description on demand

    @property
    def source_label(self) -> str:
        labels = {
            "linkedin": "LinkedIn",
            "naukri": "Naukri",
            "indeed": "Indeed India",
            "adzuna": "Adzuna",
            "wellfound": "Wellfound",
            "cutshort": "Cutshort",
            "remoteok": "RemoteOK",
            "glassdoor": "Glassdoor India",
            "instahyre": "Instahyre",
            "bayt": "Bayt",
            "gulftalent": "GulfTalent",
        }
        if self.source.startswith("ats:"):
            return f"{self.company} careers ({self.source.split(':', 1)[1].title()})"
        return labels.get(self.source, self.source.title())


@dataclass
class ScoreResult:
    total: int
    breakdown: dict[str, float]
    matched_skills: list[str]
    rejected: str | None = None      # reason if hard-filtered out

    @property
    def passed_filters(self) -> bool:
        return self.rejected is None
