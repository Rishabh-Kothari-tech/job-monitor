"""Company career pages via public ATS job-board APIs: Greenhouse, Lever, Ashby, Workday."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from ..http import HttpStatusError
from ..models import Job
from ..text import html_to_text, is_india, is_remote
from .base import Source, SourceError, register

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
LEVER = "https://api.lever.co/v0/postings/{slug}?mode=json"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=false"
PROBE_ORDER = ("greenhouse", "lever", "ashby")
NOT_FOUND_RETRY_DAYS = 7


def _iso(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OSError):
        return None


def _display(slug: str) -> str:
    return slug.replace("-", " ").title()


# ── parsers (pure functions, unit-tested with fixtures) ─────────────────────

def parse_greenhouse(data: dict, slug: str, name: str | None = None) -> list[Job]:
    jobs = []
    for j in data.get("jobs", []):
        offices = ", ".join(o.get("name", "") for o in j.get("offices", []) if o.get("name"))
        loc = (j.get("location") or {}).get("name", "") or offices
        if offices and offices not in loc:
            loc = f"{loc}; {offices}" if loc else offices
        jobs.append(Job(
            source="ats:greenhouse",
            title=(j.get("title") or "").strip(),
            company=name or j.get("company_name") or _display(slug),
            url=j.get("absolute_url", ""),
            location=loc,
            description=html_to_text(j.get("content")),
            posted_at=_iso(j.get("first_published") or j.get("updated_at")),
            external_id=str(j.get("id", "")),
            is_remote=is_remote(loc),
        ))
    return jobs


def parse_lever(data: list, slug: str, name: str | None = None) -> list[Job]:
    jobs = []
    for j in data or []:
        cats = j.get("categories") or {}
        locs = cats.get("allLocations") or ([cats["location"]] if cats.get("location") else [])
        loc = "; ".join(locs)
        if j.get("country") == "IN" and not is_india(loc):
            loc = f"{loc} (India)" if loc else "India"
        lists = " ".join(html_to_text(item.get("content")) for item in j.get("lists") or [])
        desc = " ".join(filter(None, [j.get("descriptionPlain"), lists, j.get("additionalPlain")]))
        jobs.append(Job(
            source="ats:lever",
            title=(j.get("text") or "").strip(),
            company=name or _display(slug),
            url=j.get("hostedUrl", ""),
            location=loc,
            description=desc.strip(),
            posted_at=_iso(j.get("createdAt")),
            external_id=str(j.get("id", "")),
            is_remote=j.get("workplaceType") == "remote" or is_remote(loc),
        ))
    return jobs


def parse_ashby(data: dict, slug: str, name: str | None = None) -> list[Job]:
    jobs = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        country = (((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry")) or ""
        loc = "; ".join(x for x in locs if x)
        if country and country not in loc:
            loc = f"{loc}, {country}" if loc else country
        jobs.append(Job(
            source="ats:ashby",
            title=(j.get("title") or "").strip(),
            company=name or _display(slug),
            url=j.get("jobUrl") or j.get("applyUrl") or "",
            location=loc,
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
            posted_at=_iso(j.get("publishedAt")),
            external_id=str(j.get("id", "")),
            is_remote=bool(j.get("isRemote")) or is_remote(loc),
        ))
    return jobs


def workday_parts(url: str) -> tuple[str, str, str]:
    """https://adobe.wd5.myworkdayjobs.com/en-US/external_experienced → (host, tenant, site)"""
    parts = urlsplit(url)
    segs = [s for s in parts.path.split("/") if s]
    if segs and len(segs[0]) == 5 and segs[0][2] == "-":      # locale prefix like en-US
        segs = segs[1:]
    if not segs:
        raise ValueError(f"Workday URL needs a site path: {url}")
    return parts.netloc, parts.netloc.split(".")[0], segs[0]


def _workday_posted(text: str | None) -> datetime | None:
    if not text:
        return None
    t = text.lower()
    now = datetime.now(timezone.utc)
    if "today" in t:
        return now
    if "yesterday" in t:
        return now - timedelta(days=1)
    digits = "".join(ch for ch in t if ch.isdigit())
    return now - timedelta(days=int(digits)) if digits else None


def parse_workday(data: dict, url: str, name: str) -> list[Job]:
    host, _tenant, site = workday_parts(url)
    jobs = []
    for j in data.get("jobPostings", []):
        path = j.get("externalPath", "")
        jobs.append(Job(
            source="ats:workday",
            title=(j.get("title") or "").strip(),
            company=name,
            url=f"https://{host}/{site}{path}",
            location=j.get("locationsText", ""),
            posted_at=_workday_posted(j.get("postedOn")),
            external_id=path,
            needs_detail=True,
        ))
    return jobs


# ── source ────────────────────────────────────────────────────────────────────

@register
class ATSSource(Source):
    name = "ats"

    def _boards(self) -> list[tuple[str, str, str | None]]:
        """(provider, slug_or_url, display_name)"""
        boards: list[tuple[str, str, str | None]] = []
        for provider in PROBE_ORDER:
            for item in self.opts.get(provider, []) or []:
                slug, name = (item, None) if isinstance(item, str) else (item["slug"], item.get("name"))
                boards.append((provider, slug, name))
        for item in self.opts.get("workday", []) or []:
            boards.append(("workday", item["url"], item.get("name") or workday_parts(item["url"])[1].title()))
        for item in self.opts.get("auto", []) or []:
            slug, name = (item, None) if isinstance(item, str) else (item["slug"], item.get("name"))
            provider = self._resolve(slug)
            if provider:
                boards.append((provider, slug, name))
        return boards

    def _resolve(self, slug: str) -> str | None:
        cached = self.store.ats_lookup(slug)
        if cached:
            if cached["provider"]:
                return cached["provider"]
            checked = datetime.fromisoformat(cached["checked_at"])
            if datetime.now(timezone.utc) - checked < timedelta(days=NOT_FOUND_RETRY_DAYS):
                return None
        for provider in PROBE_ORDER:
            try:
                self._fetch_raw(provider, slug)
            except HttpStatusError as e:
                if e.status in (404, 400, 410):
                    continue
                self.log.warning("probe %s/%s failed: %s", provider, slug, e)
                return None          # transient: don't cache, try again next run
            except Exception as e:   # noqa: BLE001
                self.log.warning("probe %s/%s failed: %s", provider, slug, e)
                return None
            self.store.ats_store(slug, provider)
            self.log.info("auto-detected %s on %s", slug, provider)
            return provider
        self.store.ats_store(slug, None)
        self.log.info("no public Greenhouse/Lever/Ashby board for '%s' (retry in %d days)", slug, NOT_FOUND_RETRY_DAYS)
        return None

    def _fetch_raw(self, provider: str, slug: str) -> Any:
        tmpl = {"greenhouse": GREENHOUSE, "lever": LEVER, "ashby": ASHBY}[provider]
        return self.http.get(tmpl.format(slug=slug), delay=0.5).json()

    def _fetch_workday(self, url: str, name: str) -> list[Job]:
        host, tenant, site = workday_parts(url)
        api = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
        seen: dict[str, Job] = {}
        for term in self.opts.get("search_terms", ["machine learning"]):
            body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": term}
            data = self.http.post(api, json=body, delay=1.0, headers={"Accept": "application/json"}).json()
            for job in parse_workday(data, url, name):
                seen.setdefault(job.url, job)
        return list(seen.values())

    def fetch(self) -> list[Job]:
        india_only = self.opts.get("india_only", True)
        accept_global = self.cfg.profile.accept_global_remote
        jobs: list[Job] = []
        boards = self._boards()
        errors = 0
        for provider, slug, name in boards:
            try:
                if provider == "workday":
                    batch = self._fetch_workday(slug, name or "")
                else:
                    raw = self._fetch_raw(provider, slug)
                    parser = {"greenhouse": parse_greenhouse, "lever": parse_lever, "ashby": parse_ashby}[provider]
                    batch = parser(raw, slug, name)
            except HttpStatusError as e:
                if e.status == 404:
                    self.log.warning("%s board '%s' not found (404) - check the slug in config.yaml", provider, slug)
                    if self.store.ats_lookup(slug):
                        self.store.ats_store(slug, None)
                else:
                    errors += 1
                    self.log.warning("%s/%s failed: %s", provider, slug, e)
                continue
            except Exception as e:  # noqa: BLE001
                errors += 1
                self.log.warning("%s/%s failed: %s", provider, slug, e)
                continue
            if india_only:
                batch = [
                    j for j in batch
                    if is_india(j.location)
                    or (provider == "workday" and "location" in j.location.lower())   # "3 Locations": resolve later
                    or (accept_global and j.is_remote)
                ]
            jobs.extend(batch)
        if boards and errors == len(boards):
            raise SourceError(f"all {len(boards)} ATS boards failed")
        self.log.info("%d India roles across %d boards (%d errors)", len(jobs), len(boards), errors)
        return jobs

    def enrich(self, job: Job) -> Job:
        if job.source != "ats:workday" or not job.needs_detail:
            return job
        host, tenant, site = workday_parts(job.url)
        api = f"https://{host}/wday/cxs/{tenant}/{site}{job.external_id}"
        try:
            info = self.http.get(api, delay=1.0, headers={"Accept": "application/json"}).json().get("jobPostingInfo", {})
        except Exception as e:  # noqa: BLE001
            self.log.debug("workday detail failed for %s: %s", job.url, e)
            return job
        job.description = html_to_text(info.get("jobDescription"))
        locs = [info.get("location", "")] + list(info.get("additionalLocations") or [])
        country = (info.get("country") or {}).get("descriptor", "")
        job.location = "; ".join(x for x in locs if x) + (f", {country}" if country else "")
        job.needs_detail = False
        return job
