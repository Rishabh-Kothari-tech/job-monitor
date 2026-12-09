"""Naukri.com via a real browser (Playwright).

Naukri's search API rejects plain HTTP clients ("406 recaptcha required"): the request needs a token
that Naukri's own page JavaScript mints. So we open the normal search page in a real browser and read
the JSON response the page itself receives. A persistent browser profile keeps cookies between runs.

Meant for the `local` runner (your PC, Indian home IP). Datacenter IPs such as GitHub's get blocked.
Setup:  pip install -r requirements-local.txt  &&  python -m playwright install chromium
"""

from __future__ import annotations

import random
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from ..models import Job
from ..text import html_to_text
from .base import Source, SourceError, register

BASE = "https://www.naukri.com"
API_MARKER = "/jobapi/v3/search"


def build_search_url(query: str, opts: dict, page: int = 1) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
    path = f"/{slug}-jobs" + (f"-{page}" if page > 1 else "")
    params = {"k": query, "jobAge": opts.get("job_age_days", 3)}
    if opts.get("experience_years") is not None:
        params["experience"] = opts["experience_years"]
    if opts.get("locations"):
        params["l"] = opts["locations"]
    return f"{BASE}{path}?{urlencode(params)}"


def _placeholder(job: dict, kind: str) -> str:
    for p in job.get("placeholders") or []:
        if p.get("type") == kind:
            return p.get("label") or ""
    return ""


def parse_naukri(data: dict) -> list[Job]:
    jobs = []
    for j in data.get("jobDetails", []) or []:
        url = j.get("jdURL") or ""
        if url.startswith("/"):
            url = BASE + url
        posted = None
        if j.get("createdDate"):
            try:
                posted = datetime.fromtimestamp(int(j["createdDate"]) / 1000, tz=timezone.utc)
            except (TypeError, ValueError, OSError):
                pass
        skills = [s.strip() for s in (j.get("tagsAndSkills") or "").split(",") if s.strip()]
        loc = _placeholder(j, "location")
        jobs.append(Job(
            source="naukri",
            title=(j.get("title") or "").strip(),
            company=(j.get("companyName") or "").strip(),
            url=url,
            location=f"{loc}, India" if loc and "india" not in loc.lower() else loc or "India",
            description=html_to_text(j.get("jobDescription")),
            experience_text=_placeholder(j, "experience"),
            posted_at=posted,
            external_id=str(j.get("jobId", "")),
            skills_hint=skills,
            is_remote="remote" in loc.lower() or "work from home" in loc.lower(),
        ))
    return jobs


def parse_dom(page) -> list[Job]:
    """Fallback if the API response wasn't captured: read the rendered job cards."""
    jobs = []
    for card in page.query_selector_all("div.srp-jobtuple-wrapper, article.jobTuple"):
        title_el = card.query_selector("a.title")
        if not title_el:
            continue

        def txt(sel: str) -> str:
            el = card.query_selector(sel)
            return el.inner_text().strip() if el else ""

        loc = txt("span.locWdth, li.location")
        jobs.append(Job(
            source="naukri",
            title=title_el.inner_text().strip(),
            company=txt("a.comp-name, a.subTitle"),
            url=title_el.get_attribute("href") or "",
            location=f"{loc}, India" if loc else "India",
            experience_text=txt("span.expwdth, li.experience"),
            description=txt("span.job-desc, div.job-description"),
            skills_hint=[t.inner_text().strip() for t in card.query_selector_all("ul.tags-gt li, ul.tags li")],
        ))
    return jobs


@register
class NaukriSource(Source):
    name = "naukri"

    def _run_query(self, page, captured: list[dict], query: str, page_no: int) -> list[Job]:
        url = build_search_url(query, self.opts, page_no)
        captured.clear()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:  # noqa: BLE001
            self.log.warning("naukri '%s' did not load: %s", query, str(e).splitlines()[0])
            return []
        # Wait up to ~20s for the search API response to be captured.
        for _ in range(40):
            if captured:
                break
            page.wait_for_timeout(500)
        batch: list[Job] = []
        for data in captured:
            batch.extend(parse_naukri(data))
        if batch:
            return batch
        try:  # fallback: rendered job cards
            page.wait_for_selector("div.srp-jobtuple-wrapper, article.jobTuple", timeout=8000)
            return parse_dom(page)
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def _diagnose(page) -> str:
        try:
            content = page.content().lower()
        except Exception:  # noqa: BLE001
            return "page still loading / navigation interrupted"
        if "captcha" in content or "access denied" in content:
            return "captcha/bot wall"
        return "no results parsed"

    def fetch(self) -> list[Job]:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise SourceError("playwright not installed (pip install -r requirements-local.txt)") from e

        opts = self.opts
        jobs: dict[str, Job] = {}
        errors: list[str] = []
        attempts = 0
        profile_dir = str(self.cfg.resolve(opts.get("profile_dir", "data/naukri_browser_profile")))
        delay = float(opts.get("delay_seconds", 6))

        with sync_playwright() as p:
            launch = dict(
                user_data_dir=profile_dir,
                headless=bool(opts.get("headless", True)),
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                viewport={"width": 1366, "height": 900},
                user_agent=self.cfg.http.user_agent,
                args=["--disable-blink-features=AutomationControlled"],
            )
            channel = opts.get("browser_channel") or "chromium"
            try:
                ctx = p.chromium.launch_persistent_context(
                    channel=None if channel == "chromium" else channel, **launch)
            except Exception as e:  # noqa: BLE001
                self.log.warning("could not launch %s (%s); falling back to bundled chromium", channel, e)
                ctx = p.chromium.launch_persistent_context(**launch)
            captured: list[dict] = []

            def on_response(resp) -> None:
                # Read the body the moment it arrives: Naukri's page can navigate again right after,
                # and then the body is gone ("Response body is not available ... navigated away").
                if API_MARKER not in resp.url or resp.request.method != "GET":
                    return
                try:
                    if resp.status == 200:
                        captured.append(resp.json())
                    else:
                        self.log.warning("naukri API returned %s", resp.status)
                except Exception as e:  # noqa: BLE001
                    self.log.debug("could not read naukri API body: %s", e)

            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.on("response", on_response)
                try:
                    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)   # warm-up: cookies
                    page.wait_for_timeout(2500 + random.randint(0, 1500))
                except Exception as e:  # noqa: BLE001
                    raise SourceError(f"could not open naukri.com: {e}") from e

                for query in opts.get("queries", []):
                    for page_no in range(1, int(opts.get("max_pages", 1)) + 1):
                        attempts += 1
                        batch = self._run_query(page, captured, query, page_no)
                        if not batch:
                            errors.append(f"{query} p{page_no}: {self._diagnose(page)}")
                        for job in batch:
                            if job.url:
                                jobs.setdefault(job.url, job)
                        time.sleep(delay + random.uniform(0, 2))
                        if not batch:
                            break
            finally:
                ctx.close()

        if attempts and len(errors) == attempts:
            raise SourceError("; ".join(errors[:3]))
        return list(jobs.values())
