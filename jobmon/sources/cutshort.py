"""Cutshort.io via its public jobs sitemap + each job page's JSON-LD. No login needed.

Cutshort's search UI needs an account, but every open job is listed in a public sitemap (newest first,
with a last-modified date) and each job page carries a schema.org JobPosting with the minimum
experience in months. So: read the sitemap → keep recently updated URLs whose slug looks relevant
→ skip ones already in the database → fetch at most `max_detail_fetches` job pages per run.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from ..models import Job
from ..scoring import prefilter_title
from ..text import is_india
from .base import Source, SourceError, register
from .jsonld import apply_posting, job_postings

SITEMAP = "https://cutshort-data.s3.amazonaws.com/cloudfront/public/jobs-sitemap.xml"
_ENTRY = re.compile(r"<loc>\s*(https://cutshort\.io/job/[^<\s]+)\s*</loc>\s*(?:<lastmod>\s*([^<\s]+)\s*</lastmod>)?")


def slug_title(url: str) -> str:
    """'…/job/Machine-Learning-Engineer-Bengaluru-Acme-AbC123xy' → 'Machine Learning Engineer Bengaluru Acme'."""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    parts = slug.split("-")
    if len(parts) > 1:
        parts = parts[:-1]                         # trailing id
    return " ".join(p for p in parts if p)


def parse_sitemap(xml: str, since: datetime | None) -> list[tuple[str, datetime | None]]:
    out = []
    for m in _ENTRY.finditer(xml or ""):
        lastmod = None
        if m.group(2):
            try:
                lastmod = datetime.fromisoformat(m.group(2).replace("Z", "+00:00"))
            except ValueError:
                pass
        if since and lastmod and lastmod < since:
            continue
        out.append((m.group(1), lastmod))
    return out


def job_from_page(url: str, html: str) -> Job | None:
    postings = job_postings(html)
    if not postings:
        return None
    job = apply_posting(Job(source="cutshort", title="", company="", url=url), postings[0])
    # Cutshort is an India-only board; remote roles there are "remote from India".
    if job.location and not is_india(job.location) and job.is_remote:
        job.location = f"{job.location}, India" if job.location != "Remote" else "Remote, India"
    if not job.location:
        job.location = "India"
    job.external_id = url.rsplit("-", 1)[-1]
    return job if job.title else None


@register
class CutshortSource(Source):
    name = "cutshort"

    def fetch(self) -> list[Job]:
        days = float(self.opts.get("max_age_days", 3))
        since = datetime.now(timezone.utc) - timedelta(days=days)
        try:
            xml = self.http.get(SITEMAP, delay=1).text
        except Exception as e:  # noqa: BLE001
            raise SourceError(f"could not read Cutshort sitemap: {e}") from e
        entries = parse_sitemap(xml, since)
        if not entries and "<urlset" not in xml:
            raise SourceError("Cutshort sitemap format changed")

        from ..scoring import title_tier
        from ..text import contains_word

        scored_candidates: list[tuple[float, str]] = []
        for url, _ in entries:
            title = slug_title(url)
            stub = Job(source="cutshort", title=title, company="", url=url)
            if not prefilter_title(stub, self.cfg.profile):
                continue
            if any(contains_word(title, k) for k in self.cfg.profile.title_penalty_keywords):
                continue
            t_score, _ = title_tier(title, self.cfg.profile)
            if t_score < 0.85:                                 # focus on core AI/ML/Python/Rust roles
                continue
            if self.store.is_seen(stub):
                continue
            scored_candidates.append((t_score, url))
        scored_candidates.sort(key=lambda x: x[0], reverse=True)
        candidates = [u for _, u in scored_candidates]
        limit = int(self.opts.get("max_detail_fetches", 25))
        self.log.info("cutshort: %d recent jobs, %d relevant and new, fetching %d",
                      len(entries), len(candidates), min(limit, len(candidates)))

        jobs: list[Job] = []
        delay = float(self.opts.get("delay_seconds", 3))
        failures = 0
        for url in candidates[:limit]:
            try:
                html = self.http.get(url, delay=delay).text
            except Exception as e:  # noqa: BLE001
                failures += 1
                self.log.debug("cutshort page failed %s: %s", url, e)
                continue
            job = job_from_page(url, html)
            if job:
                jobs.append(job)
        if candidates[:limit] and failures == len(candidates[:limit]):
            raise SourceError("every Cutshort job page failed to load")
        return jobs
