"""Remotive public API (global remote roles). Off by default: most aren't open to India."""

from __future__ import annotations

from datetime import datetime, timezone

from ..models import Job
from ..text import html_to_text
from .base import Source, register

API = "https://remotive.com/api/remote-jobs"


def parse_remotive(data: dict) -> list[Job]:
    jobs = []
    for j in data.get("jobs", []):
        posted = None
        if j.get("publication_date"):
            try:
                posted = datetime.fromisoformat(j["publication_date"]).replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        jobs.append(Job(
            source="remotive",
            title=j.get("title", ""),
            company=j.get("company_name", ""),
            url=j.get("url", ""),
            location=f"Remote ({j.get('candidate_required_location') or 'Worldwide'})",
            description=html_to_text(j.get("description")),
            posted_at=posted,
            external_id=str(j.get("id", "")),
            skills_hint=list(j.get("tags") or []),
            is_remote=True,
        ))
    return jobs


@register
class RemotiveSource(Source):
    name = "remotive"

    def fetch(self) -> list[Job]:
        params = {"category": self.opts.get("category", "software-dev"), "limit": 100}
        jobs = parse_remotive(self.http.get(API, params=params, delay=2).json())
        # Keep only roles open worldwide or to India/Asia.
        return [j for j in jobs if any(k in j.location.lower() for k in ("worldwide", "india", "asia", "anywhere"))]
