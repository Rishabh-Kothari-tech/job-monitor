"""Deduplication keys: a normalized URL and a (company, title) content hash."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .text import norm

# Query parameters that actually identify a job; everything else (utm_*, trk, refId…) is dropped.
_KEEP_PARAMS = {"jk", "gh_jid", "jobid", "job_id", "currentjobid", "id", "vjk"}

_COMPANY_SUFFIXES = re.compile(
    r"\b(private|pvt|limited|ltd|inc|llc|llp|corp|corporation|co|company|gmbh|plc|india)\b"
)


def normalize_url(url: str) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower()
    if host.startswith("m."):
        host = "www." + host[2:]
    path = re.sub(r"/+$", "", parts.path) or "/"

    # LinkedIn: /jobs/view/<slug>-<id> → /jobs/view/<id>
    if "linkedin.com" in host:
        m = re.search(r"(\d{6,})/?$", path)
        if m and "/jobs/view/" in path:
            return f"https://www.linkedin.com/jobs/view/{m.group(1)}"

    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if k.lower() in _KEEP_PARAMS]
    query = urlencode(sorted(kept))
    return urlunsplit(("https", host, path, query, ""))


def url_key(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode()).hexdigest()


def normalize_company(company: str) -> str:
    c = norm(company)
    c = _COMPANY_SUFFIXES.sub(" ", c)
    return re.sub(r"\s+", " ", c).strip()


def normalize_title(title: str) -> str:
    t = norm(title)
    t = re.sub(r"\b(sr|snr)\b", "senior", t)
    t = re.sub(r"\b(jr)\b", "junior", t)
    return t


def content_key(company: str, title: str) -> str:
    return hashlib.sha1(f"{normalize_company(company)}|{normalize_title(title)}".encode()).hexdigest()
