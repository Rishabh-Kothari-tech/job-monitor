"""Wellfound (formerly AngelList Talent) public role pages. No login needed.

The logged-out role pages (/role/l/<role>/india and /role/r/<role> for remote) embed the listing data
(Apollo state inside __NEXT_DATA__), including `yearsExperienceMin`, so experienced roles are dropped
without any extra request. For the rest, the job page's JSON-LD gives the full description.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from ..models import Job
from .base import Source, SourceError, register
from .jsonld import apply_posting, job_postings

BASE = "https://wellfound.com"
_NEXT = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def _apollo(html: str) -> dict:
    m = _NEXT.search(html or "")
    if not m:
        return {}
    try:
        props = json.loads(m.group(1)).get("props", {}).get("pageProps", {})
    except json.JSONDecodeError:
        return {}
    return (props.get("apolloState") or {}).get("data") or {}


def parse_wellfound(html: str, india_page: bool) -> list[Job]:
    data = _apollo(html)
    company_of: dict[str, str] = {}
    for key, node in data.items():
        if key.startswith("StartupResult:"):
            for ref in node.get("highlightedJobListings") or []:
                company_of[ref.get("__ref", "")] = node.get("name") or ""
    jobs = []
    for key, j in data.items():
        if not key.startswith("JobListingSearchResult:") or not j.get("id") or not j.get("title"):
            continue
        names = [n for n in (j.get("locationNames") or []) if n]
        if j.get("remote"):
            accepted = [n for n in (j.get("acceptedRemoteLocationNames") or []) if n]
            location = "Remote" + (f" ({', '.join(accepted)})" if accepted else "")
        else:
            location = ", ".join(names)
            if india_page and location and "india" not in location.lower():
                location += ", India"
        yrs = j.get("yearsExperienceMin")
        posted = None
        if j.get("liveStartAt"):
            try:
                posted = datetime.fromtimestamp(int(j["liveStartAt"]), tz=timezone.utc)
            except (TypeError, ValueError, OSError):
                pass
        jobs.append(Job(
            source="wellfound",
            title=str(j["title"]).strip(),
            company=company_of.get(key, "") or "Startup on Wellfound",
            url=f"{BASE}/jobs/{j['id']}-{j.get('slug') or 'job'}",
            location=location,
            experience_text=("" if yrs is None else "0 years" if int(yrs) == 0 else f"{int(yrs)}+ years"),
            posted_at=posted,
            external_id=str(j["id"]),
            is_remote=bool(j.get("remote")),
            needs_detail=not yrs,                       # skip detail fetch when it already needs experience
        ))
    return jobs


@register
class WellfoundSource(Source):
    name = "wellfound"

    def _delay(self) -> float:
        return float(self.opts.get("delay_seconds", 4))

    def fetch(self) -> list[Job]:
        pages: list[tuple[str, bool]] = []
        for role in self.opts.get("roles", []):
            pages.append((f"{BASE}/role/l/{role}/india", True))
            if self.opts.get("include_remote", True):
                pages.append((f"{BASE}/role/r/{role}", False))
        jobs: dict[str, Job] = {}
        errors: list[str] = []
        for url, india in pages:
            try:
                html = self.http.get(url, delay=self._delay()).text
            except Exception as e:  # noqa: BLE001
                errors.append(f"{url}: {e}")
                continue
            batch = parse_wellfound(html, india)
            if not batch and "__NEXT_DATA__" not in html:
                errors.append(f"{url}: no listing data (blocked?)")
            for job in batch:
                jobs.setdefault(job.external_id, job)
        if pages and len(errors) == len(pages):
            raise SourceError("; ".join(errors[:2]))
        for e in errors:
            self.log.warning("wellfound page failed: %s", e)
        self._details_left = int(self.opts.get("max_detail_fetches", 20))
        return list(jobs.values())

    def enrich(self, job: Job) -> Job:
        if not job.needs_detail or getattr(self, "_details_left", 0) <= 0:
            return job
        self._details_left -= 1
        try:
            html = self.http.get(job.url, delay=self._delay()).text
        except Exception as e:  # noqa: BLE001
            self.log.debug("wellfound detail failed for %s: %s", job.url, e)
            return job
        postings = job_postings(html)
        if postings:
            listing_loc, was_remote = job.location, job.is_remote
            apply_posting(job, postings[0])
            if was_remote:                               # the listing's remote eligibility is more precise
                job.location, job.is_remote = listing_loc, True
        return job
