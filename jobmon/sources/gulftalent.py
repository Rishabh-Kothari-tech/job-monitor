"""GulfTalent.com via a real browser (Playwright, PC-side / local runner).

GulfTalent sits behind Cloudflare on datacenter IPs, so this runs on your Windows PC alongside Naukri.
No login is required. Searches Gulf jobs (`allow_regions: [gulf]` in config.yaml lets UAE, Saudi,
Qatar, Kuwait, Bahrain and Oman roles pass the location filter) and fetches promising new job pages
inside the same browser session for full JSON-LD descriptions and experience.
"""

from __future__ import annotations

import random
import re
import time
from urllib.parse import quote_plus

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import Job
from ..scoring import prefilter_title
from ..text import html_to_text
from .base import Source, SourceError, register
from .browser import diagnose_block, open_browser_context
from .jsonld import apply_posting, job_postings

BASE = "https://www.gulftalent.com"


def build_search_url(query: str) -> str:
    return f"{BASE}/jobs/search?pos_ref={quote_plus(query)}"


def parse_gulftalent_search(html: str) -> list[Job]:
    tree = HTMLParser(html or "")
    jobs: list[Job] = []
    seen: set[str] = set()
    # GulfTalent renders search results as table rows or cards with links to /jobs/title/... or /<country>/jobs/title/...
    for row in tree.css("tr.content-visibility-auto, table.table-hover tbody tr, div.job-result-item, article.job-item"):
        link = row.css_first("a[href*='/jobs/title/'], a.ga-job-impression, a.job-title")
        if link is None:
            continue
        href = (link.attributes.get("href") or "").split("?")[0]
        if href.startswith("/"):
            href = BASE + href
        if not href or href in seen:
            continue
        seen.add(href)
        title = link.text(strip=True)
        if not title:
            continue
        comp_el = row.css_first("a[href*='/companies/'], .company-name, td:nth-child(1) span.text-muted, small")
        loc_el = row.css_first("td.col-location, .job-location, td:nth-child(2)")
        loc = loc_el.text(strip=True) if loc_el else ""
        m = re.search(r"-(\d{5,})(?:$|/)", href)
        jobs.append(Job(
            source="gulftalent",
            title=title,
            company=(comp_el.text(strip=True) if comp_el else "") or "Unknown",
            url=href,
            location=loc,
            external_id=m.group(1) if m else "",
            is_remote="remote" in loc.lower(),
            needs_detail=True,
        ))
    # Fallback: scan any direct /jobs/title/ links if table structure changed
    if not jobs:
        for link in tree.css("a[href*='/jobs/title/']"):
            href = (link.attributes.get("href") or "").split("?")[0]
            if href.startswith("/"):
                href = BASE + href
            title = link.text(strip=True)
            if not href or not title or href in seen:
                continue
            seen.add(href)
            m = re.search(r"-(\d{5,})(?:$|/)", href)
            jobs.append(Job(
                source="gulftalent",
                title=title,
                company="Unknown",
                url=href,
                location="",
                external_id=m.group(1) if m else "",
                needs_detail=True,
            ))
    return jobs


def apply_gulftalent_detail(job: Job, html: str) -> Job:
    postings = job_postings(html)
    if postings:
        return apply_posting(job, postings[0])
    tree = HTMLParser(html or "")
    desc = tree.css_first("#job-description, .job-description, .panel-body.job-details")
    if desc is not None:
        job.description = html_to_text(desc.html) or job.description
    job.needs_detail = False
    return job


@register
class GulfTalentSource(Source):
    name = "gulftalent"

    def fetch(self) -> list[Job]:
        opts = self.opts
        queries = opts.get("queries", [])
        delay = float(opts.get("delay_seconds", 6))
        max_details = int(opts.get("max_detail_fetches", 20))
        jobs: dict[str, Job] = {}
        errors: list[str] = []

        with open_browser_context(self.cfg, opts, "data/gulftalent_browser_profile", self.log) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(BASE + "/jobs", wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500 + random.randint(0, 1500))
            except Exception as e:  # noqa: BLE001
                raise SourceError(f"could not open gulftalent.com: {e}") from e

            for q in queries:
                url = build_search_url(q)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(3000 + random.randint(0, 1500))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{q}: {str(e).splitlines()[0]}")
                    continue
                batch = parse_gulftalent_search(page.content())
                if not batch:
                    errors.append(f"{q}: {diagnose_block(page)}")
                for job in batch:
                    jobs.setdefault(job.url, job)
                time.sleep(delay + random.uniform(0, 2))

            details_left = max_details
            for job in jobs.values():
                if details_left <= 0:
                    break
                if not job.needs_detail or self.store.is_seen(job):
                    continue
                if not prefilter_title(job, self.cfg.profile):
                    continue
                try:
                    page.goto(job.url, wait_until="domcontentloaded", timeout=35000)
                    page.wait_for_timeout(1500 + random.randint(0, 1000))
                    apply_gulftalent_detail(job, page.content())
                except Exception as e:  # noqa: BLE001
                    self.log.debug("gulftalent detail failed for %s: %s", job.url, e)
                details_left -= 1
                time.sleep(2 + random.uniform(0, 1.5))

        if queries and len(errors) == len(queries) and not jobs:
            raise SourceError("; ".join(errors[:3]))
        for e in errors:
            self.log.warning("gulftalent search failed: %s", e)
        return list(jobs.values())
