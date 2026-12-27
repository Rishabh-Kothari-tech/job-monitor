"""schema.org JobPosting (JSON-LD) helpers.

Most boards embed a JobPosting block on each job page for Google Jobs. It is the most stable thing to
parse: title, company, location, full description and often `experienceRequirements.monthsOfExperience`.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from ..models import Job
from ..text import html_to_text

_LD = re.compile(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


def _walk(node: Any):
    if isinstance(node, list):
        for x in node:
            yield from _walk(x)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "itemListElement", "item"):
            if key in node:
                yield from _walk(node[key])


def job_postings(html: str) -> list[dict]:
    """Every JobPosting object found in the page's JSON-LD blocks."""
    out = []
    for m in _LD.finditer(html or ""):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            try:                       # some sites leave raw newlines/tabs inside strings
                data = json.loads(re.sub(r"[\n\r\t]+", " ", raw))
            except json.JSONDecodeError:
                continue
        for node in _walk(data):
            t = node.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                out.append(node)
    return out


def _name(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("name") or "")
    if isinstance(v, list) and v:
        return _name(v[0])
    return str(v or "")


def ld_location(p: dict) -> str:
    places = p.get("jobLocation") or []
    if isinstance(places, dict):
        places = [places]
    names = []
    for place in places:
        addr = (place or {}).get("address") or {}
        if isinstance(addr, str):
            names.append(addr)
            continue
        country = addr.get("addressCountry")
        country = _name(country) if isinstance(country, dict) else country
        parts = [addr.get("addressLocality"), addr.get("addressRegion"), country]
        s = ", ".join(str(x) for x in parts if x)
        if s and s not in names:
            names.append(s)
    loc = " | ".join(names[:3])
    remote = str(p.get("jobLocationType") or "").upper() == "TELECOMMUTE"
    if remote:
        req = p.get("applicantLocationRequirements")
        req_names = [_name(r) for r in (req if isinstance(req, list) else [req])] if req else []
        req_names = [r for r in req_names if r and r.upper() not in ("NA", "N/A")]
        loc = "Remote" + (f", {', '.join(req_names)}" if req_names else "") + (f" ({loc})" if loc else "")
    return loc


def ld_experience_months(p: dict) -> float | None:
    req = p.get("experienceRequirements")
    if isinstance(req, dict):
        m = req.get("monthsOfExperience")
        try:
            return float(m) if m is not None else None
        except (TypeError, ValueError):
            return None
    return None


def ld_posted(p: dict) -> datetime | None:
    v = p.get("datePosted")
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def experience_text_from_months(months: float | None) -> str:
    """Map monthsOfExperience to text the fresher filter understands ("2+ years" → rejected, "0 years" → kept)."""
    if months is None:
        return ""
    years = months / 12
    return "0 years" if years < 1 else f"{years:g}+ years"


def apply_posting(job: Job, p: dict) -> Job:
    """Fill a Job from a JobPosting, keeping anything the listing already had."""
    job.title = (p.get("title") or job.title or "").strip()
    job.company = _name(p.get("hiringOrganization")) or job.company
    job.description = html_to_text(p.get("description")) or job.description
    loc = ld_location(p)
    if loc:
        job.location = loc
        job.is_remote = job.is_remote or loc.lower().startswith("remote")
    months = ld_experience_months(p)
    if months is not None and not job.experience_text:
        job.experience_text = experience_text_from_months(months)
    job.posted_at = ld_posted(p) or job.posted_at
    skills = p.get("skills")
    if isinstance(skills, str):
        job.skills_hint = job.skills_hint + [s.strip() for s in skills.split(",") if s.strip()]
    job.needs_detail = False
    return job
