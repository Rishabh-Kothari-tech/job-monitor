"""LinkedIn public (logged-out) job search via the jobs-guest endpoints. No login, no cookies.

Kept deliberately small and slow: a handful of searches per run with a delay between requests,
and full descriptions fetched only for jobs whose titles pass the prefilter.
"""

from __future__ import annotations

from datetime import datetime, timezone

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..http import HttpStatusError
from ..models import Job
from ..text import html_to_text
from .base import Source, SourceError, register

SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"


def _text(node) -> str:
    return node.text(strip=True) if node is not None else ""


def parse_search(html: str) -> list[Job]:
    tree = HTMLParser(html)
    jobs = []
    seen: set[str] = set()
    for card in tree.css("div.base-card, div.job-search-card"):
        urn = card.attributes.get("data-entity-urn") or ""
        job_id = urn.rsplit(":", 1)[-1] if urn else ""
        link = card.css_first("a.base-card__full-link") or card.css_first("a")
        href = (link.attributes.get("href") if link else "") or ""
        if not job_id and "/jobs/view/" in href:
            job_id = href.split("?")[0].rstrip("/").rsplit("-", 1)[-1]
        if not job_id or job_id in seen:
            continue
        seen.add(job_id)
        posted = None
        t = card.css_first("time")
        if t is not None and t.attributes.get("datetime"):
            try:
                posted = datetime.fromisoformat(t.attributes["datetime"]).replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        jobs.append(Job(
            source="linkedin",
            title=_text(card.css_first("h3.base-search-card__title")),
            company=_text(card.css_first("h4.base-search-card__subtitle")),
            url=f"https://www.linkedin.com/jobs/view/{job_id}",
            location=_text(card.css_first("span.job-search-card__location")),
            posted_at=posted,
            external_id=job_id,
            needs_detail=True,
        ))
    return jobs


def parse_detail(html: str) -> tuple[str, dict[str, str]]:
    tree = HTMLParser(html)
    desc_node = tree.css_first("div.show-more-less-html__markup") or tree.css_first("div.description__text")
    description = html_to_text(desc_node.html) if desc_node is not None else ""
    criteria: dict[str, str] = {}
    for item in tree.css("li.description__job-criteria-item"):
        k = _text(item.css_first("h3"))
        v = _text(item.css_first("span"))
        if k:
            criteria[k] = v
    return description, criteria


@register
class LinkedInSource(Source):
    name = "linkedin"

    def _delay(self) -> float:
        return float(self.opts.get("delay_seconds", 4))

    def fetch(self) -> list[Job]:
        jobs: dict[str, Job] = {}
        errors: list[str] = []
        queries = self.opts.get("queries", [])
        for q in queries:
            params = {
                "keywords": q,
                "location": self.opts.get("location", "India"),
                "f_TPR": f"r{int(self.opts.get('posted_within_hours', 48)) * 3600}",
                "start": 0,
            }
            if self.opts.get("geo_id"):
                params["geoId"] = self.opts["geo_id"]
            if self.opts.get("experience_levels"):
                params["f_E"] = ",".join(str(x) for x in self.opts["experience_levels"])
            try:
                html = self.http.get(SEARCH, params=params, delay=self._delay()).text
            except HttpStatusError as e:
                errors.append(str(e))
                if e.status == 429:
                    self.log.warning("rate limited by LinkedIn; stopping searches for this run")
                    break
                continue
            for job in parse_search(html):
                jobs.setdefault(job.external_id, job)
        if queries and len(errors) >= len(queries) or (errors and not jobs):
            raise SourceError("; ".join(errors[:3]))
        self._details_left = int(self.opts.get("max_detail_fetches", 20))
        return list(jobs.values())

    def enrich(self, job: Job) -> Job:
        if not job.needs_detail or getattr(self, "_details_left", 0) <= 0:
            return job
        self._details_left -= 1
        try:
            html = self.http.get(DETAIL.format(job_id=job.external_id), delay=self._delay()).text
        except Exception as e:  # noqa: BLE001
            self.log.debug("detail fetch failed for %s: %s", job.external_id, e)
            return job
        desc, criteria = parse_detail(html)
        job.description = desc or job.description
        if criteria.get("Seniority level"):
            job.experience_text = criteria["Seniority level"]
        job.needs_detail = False
        return job
