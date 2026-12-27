"""Glassdoor India (PC-side / local runner).

Glassdoor blocks datacenter IPs (GitHub Actions gets 403), so this runs on your PC alongside Naukri.
Primary path: `python-jobspy` (uses Glassdoor's GraphQL API directly from your home IP, returning
full descriptions). If that is blocked, falls back to a real Playwright browser on glassdoor.co.in.
No Glassdoor login required.
"""

from __future__ import annotations

import math
import random
import re
import time
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import quote_plus

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import Job
from ..text import html_to_text
from .base import Source, SourceError, register
from .browser import diagnose_block, open_browser_context
from .jsonld import apply_posting, job_postings

BASE = "https://www.glassdoor.co.in"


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
        url = _clean(r.get("job_url")) or _clean(r.get("job_url_direct")) or ""
        posted = _clean(r.get("date_posted"))
        if isinstance(posted, date) and not isinstance(posted, datetime):
            posted = datetime(posted.year, posted.month, posted.day, tzinfo=timezone.utc)
        loc = _location(r.get("location"))
        if "india" not in loc.lower():
            loc = f"{loc}, India" if loc else "India"
        jobs.append(Job(
            source="glassdoor",
            title=str(_clean(r.get("title")) or "").strip(),
            company=str(_clean(r.get("company")) or "Unknown").strip(),
            url=str(url),
            location=loc,
            description=html_to_text(str(_clean(r.get("description")) or "")),
            experience_text=str(_clean(r.get("experience_range")) or ""),
            posted_at=posted if isinstance(posted, datetime) else None,
            external_id=str(_clean(r.get("id")) or ""),
            is_remote=bool(_clean(r.get("is_remote"))) or "remote" in loc.lower(),
        ))
    return jobs


def parse_glassdoor_html(html: str) -> list[Job]:
    """Parse Glassdoor search HTML (JSON-LD first, then rendered job cards)."""
    jobs: list[Job] = []
    seen: set[str] = set()
    for p in job_postings(html):
        url = str(p.get("url") or "")
        if not url:
            continue
        if url.startswith("/"):
            url = BASE + url
        if url in seen:
            continue
        seen.add(url)
        job = apply_posting(Job(source="glassdoor", title="", company="", url=url), p)
        if job.title:
            if "india" not in job.location.lower():
                job.location = f"{job.location}, India" if job.location else "India"
            jobs.append(job)
    if jobs:
        return jobs

    tree = HTMLParser(html or "")
    for card in tree.css('li[data-test="jobListing"], div[data-test="job-card-wrapper"]'):
        link = card.css_first('a[data-test="job-title"], a.JobCard_jobTitle__GLyJ1, a[href*="/job-listing/"]')
        if link is None:
            continue
        href = link.attributes.get("href") or ""
        if href.startswith("/"):
            href = BASE + href
        if not href or href in seen:
            continue
        seen.add(href)
        comp = card.css_first('[class*="EmployerProfile_compactEmployerName"], [data-test="employer-short-name"]')
        loc_node = card.css_first('[data-test="emp-location"], [class*="JobCard_location"]')
        desc_node = card.css_first('[data-test="descSnippet"], [class*="JobCard_jobDescriptionSnippet"]')
        loc = loc_node.text(strip=True) if loc_node else ""
        if "india" not in loc.lower():
            loc = f"{loc}, India" if loc else "India"
        m = re.search(r"jobListingId=(\d+)", href)
        jobs.append(Job(
            source="glassdoor",
            title=link.text(strip=True),
            company=(comp.text(strip=True) if comp else "") or "Unknown",
            url=href,
            location=loc,
            description=desc_node.text(strip=True) if desc_node else "",
            external_id=m.group(1) if m else "",
            is_remote="remote" in loc.lower(),
        ))
    return jobs


@register
class GlassdoorSource(Source):
    name = "glassdoor"

    def _fetch_jobspy(self) -> tuple[dict[str, Job], list[str]]:
        try:
            from jobspy import scrape_jobs
        except ImportError as e:
            return {}, [f"python-jobspy not installed: {e}"]

        jobs: dict[str, Job] = {}
        errors: list[str] = []
        for q in self.opts.get("queries", []):
            try:
                df = scrape_jobs(
                    site_name=["glassdoor"],
                    search_term=q,
                    location=self.opts.get("location", "India"),
                    country_indeed=self.opts.get("country", "India"),
                    hours_old=int(self.opts.get("hours_old", 72)),
                    results_wanted=int(self.opts.get("results_wanted", 25)),
                    description_format="markdown",
                    verbose=0,
                )
            except Exception as e:  # noqa: BLE001
                errors.append(f"{q}: {e}")
                continue
            site_errors = (getattr(df, "attrs", {}) or {}).get("errors") or {}
            if site_errors and df.empty:
                errors.append(f"{q}: {site_errors}")
                continue
            for job in rows_to_jobs(df.to_dict("records")):
                if job.url:
                    jobs.setdefault(job.url, job)
        return jobs, errors

    def _fetch_browser(self) -> tuple[dict[str, Job], list[str]]:
        jobs: dict[str, Job] = {}
        errors: list[str] = []
        delay = float(self.opts.get("delay_seconds", 6))
        with open_browser_context(self.cfg, self.opts, "data/glassdoor_browser_profile", self.log) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(BASE + "/Job/index.htm", wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500 + random.randint(0, 1500))
            except Exception as e:  # noqa: BLE001
                return {}, [f"could not open glassdoor.co.in: {e}"]

            for q in self.opts.get("queries", []):
                url = f"{BASE}/Job/jobs.htm?sc.keyword={quote_plus(q)}&locT=N&locId=115&fromAge=3"
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(3500 + random.randint(0, 1500))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{q}: {str(e).splitlines()[0]}")
                    continue
                batch = parse_glassdoor_html(page.content())
                if not batch:
                    errors.append(f"{q}: {diagnose_block(page)}")
                for job in batch:
                    jobs.setdefault(job.url, job)
                time.sleep(delay + random.uniform(0, 2))
        return jobs, errors

    def fetch(self) -> list[Job]:
        queries = self.opts.get("queries", [])
        jobs, errors = self._fetch_jobspy()
        if jobs:
            for e in errors:
                self.log.warning("glassdoor query failed: %s", e)
            return list(jobs.values())
        if self.opts.get("browser_fallback", True):
            self.log.info("glassdoor jobspy yielded 0 jobs (%s); trying browser fallback",
                          "; ".join(errors[:2]) or "empty")
            b_jobs, b_errors = self._fetch_browser()
            if b_jobs:
                return list(b_jobs.values())
            errors = b_errors or errors
        if queries and errors:
            raise SourceError("; ".join(errors[:2]))
        return []
