"""Instahyre.com via a real browser (Playwright, PC-side / local runner).

Instahyre sits behind Cloudflare on datacenter IPs, so this runs on your Windows PC alongside Naukri.
No login is required: we open Instahyre's public search pages in a persistent browser profile, read
the `/api/v1/job_search` JSON responses the page itself receives (passing `years=0` for freshers),
and fetch `/api/v1/employer_public_jobs/{id}` inside the same browser context for promising new roles
to get full descriptions and exact experience ranges.
"""

from __future__ import annotations

import random
import re
import time
from urllib.parse import urlencode

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import Job
from ..scoring import prefilter_title
from ..text import html_to_text
from .base import Source, SourceError, register
from .browser import diagnose_block, open_browser_context

BASE = "https://www.instahyre.com"
API_MARKER = "/api/v1/job_search"


def build_search_url(skill: str, opts: dict) -> str:
    params: dict[str, object] = {"skills": skill}
    if opts.get("experience_years") is not None:
        params["years"] = int(opts["experience_years"])
    if opts.get("job_type"):
        params["job_type"] = opts["job_type"]
    return f"{BASE}/search-jobs/?{urlencode(params)}"


def _exp_text(lo, hi) -> str:
    try:
        lo_i = int(lo) if lo is not None else None
        hi_i = int(hi) if hi is not None else None
    except (TypeError, ValueError):
        return ""
    if lo_i is None and hi_i is None:
        return ""
    if lo_i is not None and hi_i is not None:
        return f"{lo_i}-{hi_i} years"
    if lo_i is not None:
        return "0 years" if lo_i == 0 else f"{lo_i}+ years"
    return f"0-{hi_i} years"


def parse_instahyre_api(data: dict) -> list[Job]:
    """Parse /api/v1/job_search JSON response."""
    items = data.get("objects") or data.get("jobs") or []
    jobs: list[Job] = []
    for j in items:
        if not isinstance(j, dict):
            continue
        jid = str(j.get("id") or "")
        title = (j.get("title") or j.get("candidate_title") or "").strip()
        if not title:
            continue
        emp = j.get("employer") or {}
        company = (
            (emp.get("company_name") or emp.get("name") if isinstance(emp, dict) else "")
            or j.get("company_name")
            or "Unknown"
        ).strip()
        url = j.get("public_url") or j.get("url") or (f"{BASE}/job-{jid}/" if jid else "")
        if url.startswith("/"):
            url = BASE + url
        locs = j.get("locations") or j.get("job_locations") or []
        if isinstance(locs, list):
            loc = ", ".join(
                (x.get("name") or x.get("city") or "") if isinstance(x, dict) else str(x)
                for x in locs
            ).strip(", ")
        else:
            loc = str(locs or "")
        if "india" not in loc.lower():
            loc = f"{loc}, India" if loc else "India"
        raw_skills = j.get("skills") or j.get("keywords") or []
        skills = [
            (s.get("name") if isinstance(s, dict) else str(s)).strip()
            for s in raw_skills
            if (s.get("name") if isinstance(s, dict) else str(s)).strip()
        ]
        exp = _exp_text(j.get("workex_min"), j.get("workex_max"))
        desc = html_to_text(j.get("description") or j.get("job_description") or "")
        jobs.append(Job(
            source="instahyre",
            title=title,
            company=company,
            url=url,
            location=loc,
            description=desc,
            experience_text=exp,
            external_id=jid,
            skills_hint=skills,
            is_remote="remote" in loc.lower() or "work from home" in loc.lower(),
            needs_detail=bool(jid and not desc),
        ))
    return jobs


def apply_instahyre_detail(job: Job, data: dict) -> Job:
    if not isinstance(data, dict):
        return job
    desc = html_to_text(data.get("description") or data.get("job_description") or "")
    if desc:
        job.description = desc
    exp = _exp_text(data.get("workex_min"), data.get("workex_max"))
    if exp:
        job.experience_text = exp
    raw_skills = data.get("skills") or data.get("keywords") or []
    extra = [
        (s.get("name") if isinstance(s, dict) else str(s)).strip()
        for s in raw_skills
        if (s.get("name") if isinstance(s, dict) else str(s)).strip()
    ]
    if extra:
        job.skills_hint = list(dict.fromkeys(job.skills_hint + extra))
    job.needs_detail = False
    return job


def parse_instahyre_dom(html: str) -> list[Job]:
    """Fallback if the XHR payload wasn't intercepted: parse rendered job cards."""
    tree = HTMLParser(html or "")
    jobs: list[Job] = []
    seen: set[str] = set()
    for card in tree.css("div.employer-block, div.opportunity-card, div[ng-repeat*='job']"):
        link = card.css_first("a[href*='/job-'], a.employer-job-name, a#interested-btn")
        if link is None:
            continue
        href = link.attributes.get("href") or ""
        if href.startswith("/"):
            href = BASE + href
        if not href or href in seen:
            continue
        seen.add(href)
        raw_heading = link.text(strip=True)
        # Instahyre card headings are often "Company - Role Title"
        if " - " in raw_heading:
            company, title = [p.strip() for p in raw_heading.split(" - ", 1)]
        else:
            title = raw_heading
            comp_el = card.css_first(".company-name, .employer-name")
            company = comp_el.text(strip=True) if comp_el else "Unknown"
        loc_el = card.css_first(".job-locations, .employer-locations")
        loc = loc_el.text(strip=True) if loc_el else ""
        if "india" not in loc.lower():
            loc = f"{loc}, India" if loc else "India"
        skills = [el.text(strip=True) for el in card.css(".tags li, .skill-tag") if el.text(strip=True)]
        m = re.search(r"/job-(\d+)", href)
        jobs.append(Job(
            source="instahyre",
            title=title,
            company=company,
            url=href,
            location=loc,
            external_id=m.group(1) if m else "",
            skills_hint=skills,
            is_remote="remote" in loc.lower() or "work from home" in loc.lower(),
            needs_detail=bool(m),
        ))
    return jobs


@register
class InstahyreSource(Source):
    name = "instahyre"

    def _enrich_in_browser(self, page, job: Job) -> Job:
        if not job.external_id:
            return job
        try:
            data = page.evaluate(
                """async (jid) => {
                    const r = await fetch(`/api/v1/employer_public_jobs/${jid}`);
                    return r.ok ? await r.json() : null;
                }""",
                job.external_id,
            )
            if isinstance(data, dict):
                return apply_instahyre_detail(job, data)
        except Exception as e:  # noqa: BLE001
            self.log.debug("instahyre detail fetch failed for %s: %s", job.external_id, e)
        return job

    def fetch(self) -> list[Job]:
        opts = self.opts
        skills = opts.get("skills", [])
        delay = float(opts.get("delay_seconds", 6))
        max_details = int(opts.get("max_detail_fetches", 20))
        jobs: dict[str, Job] = {}
        errors: list[str] = []

        with open_browser_context(self.cfg, opts, "data/instahyre_browser_profile", self.log) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            captured: list[dict] = []

            def on_response(resp) -> None:
                if API_MARKER not in resp.url or resp.request.method != "GET":
                    return
                try:
                    if resp.status == 200:
                        captured.append(resp.json())
                except Exception as e:  # noqa: BLE001
                    self.log.debug("could not read instahyre API body: %s", e)

            page.on("response", on_response)
            try:
                page.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500 + random.randint(0, 1500))
            except Exception as e:  # noqa: BLE001
                raise SourceError(f"could not open instahyre.com: {e}") from e

            for skill in skills:
                captured.clear()
                url = build_search_url(skill, opts)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{skill}: {str(e).splitlines()[0]}")
                    continue
                for _ in range(30):
                    if captured:
                        break
                    page.wait_for_timeout(500)
                batch: list[Job] = []
                for payload in captured:
                    batch.extend(parse_instahyre_api(payload))
                if not batch:
                    batch = parse_instahyre_dom(page.content())
                if not batch:
                    errors.append(f"{skill}: {diagnose_block(page)}")
                for job in batch:
                    if job.url:
                        jobs.setdefault(job.url, job)
                time.sleep(delay + random.uniform(0, 2))

            # Enrich promising new roles while we still have the live browser session + Cloudflare cookies.
            details_left = max_details
            for job in jobs.values():
                if details_left <= 0:
                    break
                if not job.needs_detail or self.store.is_seen(job):
                    continue
                if not prefilter_title(job, self.cfg.profile):
                    continue
                self._enrich_in_browser(page, job)
                details_left -= 1
                time.sleep(1.5 + random.uniform(0, 1))

        if skills and len(errors) == len(skills) and not jobs:
            raise SourceError("; ".join(errors[:3]))
        for e in errors:
            self.log.warning("instahyre search failed: %s", e)
        return list(jobs.values())
