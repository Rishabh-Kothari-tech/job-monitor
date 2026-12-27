"""RemoteOK public JSON API (https://remoteok.com/api). No key, no login.

RemoteOK's terms ask that you link back to the listing on RemoteOK and credit them as the source:
alerts always use the remoteok.com listing URL and are labelled "RemoteOK".
Most RemoteOK roles are US/EU-only; those are dropped by the location filter. Only "Worldwide",
"Anywhere", Asia or India roles survive (enable with `allow_global_remote: true`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..models import Job
from ..text import html_to_text
from .base import Source, SourceError, register

API = "https://remoteok.com/api"


def _location(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw or raw.lower() in ("worldwide", "anywhere", "global", "remote"):
        return "Remote (Worldwide)"
    return raw if "remote" in raw.lower() else f"Remote ({raw})"


def parse_remoteok(data: list) -> list[Job]:
    jobs = []
    for j in data or []:
        if not isinstance(j, dict) or not j.get("position") or not j.get("id"):
            continue                                       # first element is the legal notice
        posted = None
        if j.get("epoch"):
            try:
                posted = datetime.fromtimestamp(int(j["epoch"]), tz=timezone.utc)
            except (TypeError, ValueError, OSError):
                pass
        jobs.append(Job(
            source="remoteok",
            title=str(j.get("position") or "").strip(),
            company=str(j.get("company") or "").strip(),
            url=j.get("url") or f"https://remoteok.com/remote-jobs/{j['id']}",
            location=_location(j.get("location", "")),
            description=html_to_text(j.get("description")),
            posted_at=posted,
            external_id=str(j["id"]),
            skills_hint=[str(t) for t in (j.get("tags") or [])],
            is_remote=True,
        ))
    return jobs


@register
class RemoteOKSource(Source):
    name = "remoteok"

    def fetch(self) -> list[Job]:
        data = self.http.get(API, delay=2, headers={"Accept": "application/json"}).json()
        if not isinstance(data, list):
            raise SourceError("unexpected RemoteOK response")
        jobs = parse_remoteok(data)
        max_age = float(self.opts.get("max_age_days", 3))
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_age)
        return [j for j in jobs if j.posted_at is None or j.posted_at >= cutoff]
