"""Bayt.com via a real browser (Playwright, PC-side / local runner).

Bayt sits behind Cloudflare on datacenter IPs, so this runs on your Windows PC alongside Naukri.
No login is required. Searches Gulf + India listings (`allow_regions: [gulf]` in config.yaml lets
UAE, Saudi Arabia, Qatar, Kuwait, Bahrain and Oman roles pass the location filter) and fetches
promising new job pages inside the same browser session for full JSON-LD descriptions and experience.
"""

from __future__ import annotations

import random
import re
import time

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import Job
from ..scoring import prefilter_title
from ..text import html_to_text
from .base import Source, SourceError, register
from .browser import diagnose_block, open_browser_context
from .jsonld import apply_posting, job_postings

BASE = "https://www.bayt.com"


def build_search_url(query: str, country: str = "international", max_age_days: int = 3) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
    # Bayt's date filter values: 1 (24h), 3 (3 days), 7 (7 days), 30 (30 days)
    return f"{BASE}/en/{country}/jobs/{slug}-jobs/?filters%5Bjb_last_modification_date_interval%5D%5B%5D={int(max_age_days)}"


def parse_bayt_search(html: str) -> list[Job]:
    tree = HTMLParser(html or "")
    jobs: list[Job] = []
    seen: set[str] = set()
    for card in tree.css("li[data-js-job], li.has-pointer-d"):
        link = card.css_first("h2 a[href*='/jobs/'], a[data-js-aid='jobID'], h2 a")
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
        comp_el = card.css_first(".jb-company, [data-automation-id='job-company'], .t-default.t-bold, b")
        loc_el = card.css_first(".jb-loc, [data-automation-id='job-location'], .t-mute .t-small, .t-mute")
        desc_el = card.css_first(".jb-descr, p.m10t, p")
        loc = loc_el.text(strip=True) if loc_el else ""
        jid = card.attributes.get("data-job-id") or ""
        if not jid:
            m = re.search(r"-(\d+)/?$", href)
            jid = m.group(1) if m else ""
        jobs.append(Job(
            source="bayt",
            title=title,
            company=(comp_el.text(strip=True) if comp_el else "") or "Unknown",
            url=href,
            location=loc,
            description=desc_el.text(strip=True) if desc_el else "",
            external_id=jid,
            is_remote="remote" in loc.lower(),
            needs_detail=True,
        ))
    return jobs


def apply_bayt_detail(job: Job, html: str) -> Job:
    postings = job_postings(html)
    if postings:
        return apply_posting(job, postings[0])
    tree = HTMLParser(html or "")
    desc = tree.css_first("#job_description, .job-description, .card-content")
    if desc is not None:
        job.description = html_to_text(desc.html) or job.description
    job.needs_detail = False
    return job


@register
class BaytSource(Source):
    name = "bayt"

    def fetch(self) -> list[Job]:
        opts = self.opts
        queries = opts.get("queries", [])
        countries = opts.get("countries") or ["international"]
        max_age = int(opts.get("max_age_days", 3))
        delay = float(opts.get("delay_seconds", 6))
        max_details = int(opts.get("max_detail_fetches", 20))
        jobs: dict[str, Job] = {}
        errors: list[str] = []
        attempts = 0

        with open_browser_context(self.cfg, opts, "data/bayt_browser_profile", self.log) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(BASE + "/en/international/", wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500 + random.randint(0, 1500))
            except Exception as e:  # noqa: BLE001
                raise SourceError(f"could not open bayt.com: {e}") from e

            for country in countries:
                for q in queries:
                    attempts += 1
                    url = build_search_url(q, country, max_age)
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=45000)
                        page.wait_for_timeout(3000 + random.randint(0, 1500))
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{country}/{q}: {str(e).splitlines()[0]}")
                        continue
                    batch = parse_bayt_search(page.content())
                    if not batch:
                        errors.append(f"{country}/{q}: {diagnose_block(page)}")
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
                    apply_bayt_detail(job, page.content())
                except Exception as e:  # noqa: BLE001
                    self.log.debug("bayt detail failed for %s: %s", job.url, e)
                details_left -= 1
                time.sleep(2 + random.uniform(0, 1.5))

        if attempts and len(errors) == attempts and not jobs:
            raise SourceError("; ".join(errors[:3]))
        for e in errors:
            self.log.warning("bayt search failed: %s", e)
        return list(jobs.values())
