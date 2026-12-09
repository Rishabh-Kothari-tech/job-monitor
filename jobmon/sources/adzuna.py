"""Adzuna official API (India). Free key: https://developer.adzuna.com"""

from __future__ import annotations

from datetime import datetime

from ..models import Job
from ..text import html_to_text
from .base import Source, SourceNotConfigured, register

API = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"


def parse_adzuna(data: dict) -> list[Job]:
    jobs = []
    for j in data.get("results", []):
        loc = (j.get("location") or {})
        area = loc.get("area") or []
        location = loc.get("display_name") or ", ".join(reversed(area))
        if area and "India" not in location:
            location = f"{location}, India"
        posted = None
        if j.get("created"):
            try:
                posted = datetime.fromisoformat(j["created"].replace("Z", "+00:00"))
            except ValueError:
                pass
        jobs.append(Job(
            source="adzuna",
            title=html_to_text(j.get("title")),
            company=(j.get("company") or {}).get("display_name", "Unknown"),
            url=j.get("redirect_url", ""),
            location=location,
            description=html_to_text(j.get("description")),
            posted_at=posted,
            external_id=str(j.get("id", "")),
        ))
    return jobs


@register
class AdzunaSource(Source):
    name = "adzuna"

    def fetch(self) -> list[Job]:
        s = self.cfg.secrets
        if not (s.adzuna_app_id and s.adzuna_app_key):
            raise SourceNotConfigured("ADZUNA_APP_ID / ADZUNA_APP_KEY not set - skipping Adzuna")
        jobs: dict[str, Job] = {}
        for query in self.opts.get("queries", []):
            params = {
                "app_id": s.adzuna_app_id,
                "app_key": s.adzuna_app_key,
                "results_per_page": self.opts.get("results_per_page", 50),
                "what": query,
                "max_days_old": self.opts.get("max_days_old", 3),
                "sort_by": "date",
                "content-type": "application/json",
            }
            if self.opts.get("category"):
                params["category"] = self.opts["category"]
            url = API.format(country=self.opts.get("country", "in"), page=1)
            data = self.http.get(url, params=params, delay=1.0).json()
            for job in parse_adzuna(data):
                jobs.setdefault(job.url, job)
        return list(jobs.values())
