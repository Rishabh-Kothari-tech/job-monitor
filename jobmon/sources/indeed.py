"""Indeed India via python-jobspy (wraps Indeed's mobile API)."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Any

from ..models import Job
from ..text import html_to_text
from .base import Source, SourceError, register


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _location(v: Any) -> str:
    v = _clean(v)
    if isinstance(v, dict):
        country = v.get("country")
        country = getattr(country, "name", country)
        return ", ".join(str(x) for x in (v.get("city"), v.get("state"), country) if x)
    return str(v or "")


def rows_to_jobs(rows: list[dict]) -> list[Job]:
    jobs = []
    for r in rows:
        url = _clean(r.get("job_url_direct")) or _clean(r.get("job_url")) or ""
        posted = _clean(r.get("date_posted"))
        if isinstance(posted, date) and not isinstance(posted, datetime):
            posted = datetime(posted.year, posted.month, posted.day, tzinfo=timezone.utc)
        loc = _location(r.get("location"))
        if "india" not in loc.lower():
            loc = f"{loc}, India" if loc else "India"
        jobs.append(Job(
            source="indeed",
            title=str(_clean(r.get("title")) or ""),
            company=str(_clean(r.get("company")) or "Unknown"),
            url=str(_clean(r.get("job_url")) or url),
            location=loc,
            description=html_to_text(str(_clean(r.get("description")) or "")),
            experience_text=str(_clean(r.get("experience_range")) or ""),
            posted_at=posted if isinstance(posted, datetime) else None,
            external_id=str(_clean(r.get("id")) or ""),
            is_remote=bool(_clean(r.get("is_remote"))),
        ))
    return jobs


@register
class IndeedSource(Source):
    name = "indeed"

    def fetch(self) -> list[Job]:
        try:
            from jobspy import scrape_jobs
        except ImportError as e:
            raise SourceError("python-jobspy not installed") from e

        jobs: dict[str, Job] = {}
        errors: list[str] = []
        queries = self.opts.get("queries", [])
        for q in queries:
            try:
                df = scrape_jobs(
                    site_name=["indeed"],
                    search_term=q,
                    location=self.opts.get("location", "India"),
                    country_indeed=self.opts.get("country", "India"),
                    hours_old=int(self.opts.get("hours_old", 48)),
                    results_wanted=int(self.opts.get("results_wanted", 30)),
                    description_format="markdown",
                    verbose=0,
                )
            except Exception as e:  # noqa: BLE001
                errors.append(f"{q}: {e}")
                continue
            # JobSpy reports per-site failures in attrs instead of raising.
            site_errors = (getattr(df, "attrs", {}) or {}).get("errors") or {}
            if site_errors and df.empty:
                errors.append(f"{q}: {site_errors}")
                continue
            for job in rows_to_jobs(df.to_dict("records")):
                jobs.setdefault(job.url, job)
        if queries and len(errors) == len(queries):
            raise SourceError("; ".join(errors[:2]))
        for e in errors:
            self.log.warning("indeed query failed: %s", e)
        return list(jobs.values())
