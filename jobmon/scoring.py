"""Hard filters and the 0–100 relevance score."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz

from .config import Config, Profile
from .models import Job, ScoreResult
from .text import (
    classify_location,
    contains_word,
    experience_requirement,
    in_region,
    norm,
    parse_experience,
)

_ENTRY_TITLE_TERMS = ["junior", "jr", "associate", "graduate", "trainee", "intern", "fresher", "entry level", "new grad"]


@lru_cache(maxsize=64)
def _compiled(patterns: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in patterns]


@lru_cache(maxsize=64)
def _compiled_cs(patterns: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [re.compile(p) for p in patterns]


@dataclass(frozen=True)
class LocationPolicy:
    """Where a source's jobs may be. Default = the profile's India rule; sources can widen it in config.yaml:

        sources.<name>.allow_regions: [gulf]      # e.g. Bayt / GulfTalent: UAE, Saudi, Qatar...
        sources.<name>.allow_global_remote: true  # e.g. RemoteOK: "Remote (Worldwide)"
    """
    regions: tuple[str, ...] = ()
    global_remote: bool | None = None          # None = use profile.accept_global_remote


def location_policy(job: Job, cfg: Config) -> LocationPolicy:
    opts = cfg.source_cfg(job.source.split(":", 1)[0])
    gr = opts.get("allow_global_remote")
    return LocationPolicy(regions=tuple(opts.get("allow_regions") or ()), global_remote=None if gr is None else bool(gr))


def location_class(job: Job, profile: Profile, policy: LocationPolicy | None = None) -> str:
    """classify_location, plus 'region' for a foreign place inside one of the source's allowed regions."""
    cls = classify_location(job.location, profile.preferred_locations, job.is_remote)
    if cls == "foreign" and policy and any(in_region(job.location, r) for r in policy.regions):
        return "region"
    return cls


def hard_reject(job: Job, profile: Profile, policy: LocationPolicy | None = None) -> str | None:
    """Return a reason string if the job must never be alerted, else None."""
    for kw in profile.exclude_title_keywords:
        if contains_word(job.title, kw):
            return f"title contains '{kw}'"
    for pat in _compiled_cs(tuple(profile.exclude_title_patterns)):
        m = pat.search(job.title)
        if m:
            return f"title level '{m.group(0).strip()}'"
    haystack = " ".join([job.title, job.experience_text, job.description[:4000]])
    for pat in _compiled(tuple(profile.exclude_patterns)):
        m = pat.search(haystack)
        if m:
            return f"matches exclude pattern '{m.group(0)}'"
    if job.exp_min is not None and job.exp_min >= profile.reject_min_years_at_least:
        return f"needs {job.exp_min:g}+ years"
    if profile.fresher_only:
        why = experience_requirement(job.title, job.experience_text, job.description)
        if why:
            return f"not for freshers: {why}"
    loc_class = location_class(job, profile, policy)
    if loc_class == "foreign":
        return f"location outside India ({job.location})" if not (policy and policy.regions) else \
            f"location outside India/{'/'.join(policy.regions)} ({job.location})"
    global_ok = profile.accept_global_remote if policy is None or policy.global_remote is None else policy.global_remote
    if loc_class == "remote_global" and not global_ok:
        return "remote role with no India eligibility stated"
    return None


def title_tier(title: str, profile: Profile) -> tuple[float, float]:
    """(title relevance 0..1, multiplier applied to the skills score).

    core      AI/ML/LLM/robotics/FDE titles, or a near-exact target role   → 1.0, skills ×1.0
    language  a general engineering title naming Python or Rust             → 0.9, skills ×0.85
    general   software engineer / developer / SDE / trainee                 → 0.7, skills ×0.75
    other     any other engineer/analyst title                              → 0.35, skills ×0.4
    Skills are scaled because long company descriptions mention AI everywhere; a "People Systems
    Engineer" shouldn't reach the threshold on boilerplate alone.
    """
    t = norm(title)
    if not t:
        return 0.0, 0.0
    tiers = profile.title_tiers
    exact = max(fuzz.token_sort_ratio(t, norm(role)) for role in profile.target_roles) / 100
    if exact >= 0.9 or any(contains_word(title, term) for term in tiers.get("core", [])):
        return max(0.9, exact), 1.0
    if any(contains_word(title, term) for term in tiers.get("language", [])):
        return 0.9, 0.85
    if any(contains_word(title, term) for term in tiers.get("general", [])):
        return 0.7, 0.75
    return 0.35, 0.4


def title_score(title: str, profile: Profile) -> float:
    return title_tier(title, profile)[0]


def skill_matches(job: Job, profile: Profile) -> tuple[list[str], float]:
    text = " ".join([job.title, job.description, " ".join(job.skills_hint)])
    matched: list[str] = []
    weight = 0.0
    for spec, w in profile.skills.items():
        aliases = [a.strip() for a in spec.split("|") if a.strip()]
        if any(contains_word(text, a) for a in aliases):
            matched.append(aliases[0])
            weight += w
    return matched, weight


def experience_score(job: Job, profile: Profile) -> float:
    if any(contains_word(job.title, t) for t in _ENTRY_TITLE_TERMS) or re.search(r"\s(I|1)$", job.title.strip()):
        return 1.0
    lo = job.exp_min
    if lo is None:
        return 0.6                                    # unknown: partial credit
    if lo <= 1:
        return 1.0
    if lo <= profile.max_preferred_years:
        return 0.8
    if lo <= profile.max_preferred_years + 1:
        return 0.35
    return 0.1


def location_score(job: Job, profile: Profile, policy: LocationPolicy | None = None) -> float:
    cls = location_class(job, profile, policy)
    return {
        "preferred": 1.0,
        "remote_india": 1.0 if profile.accept_remote_india else 0.4,
        "india": 0.4,
        "region": 0.7,                                # allowed extra region (e.g. Gulf on Bayt)
        "remote_global": 0.5,
        "unknown": 0.5,
        "foreign": 0.0,
    }[cls]


def prefilter_title(job: Job, profile: Profile, min_title: float = 0.55) -> bool:
    """Cheap check before spending a request on a job's full description."""
    if any(contains_word(job.title, kw) for kw in profile.exclude_title_keywords):
        return False
    return title_score(job.title, profile) >= min_title


def score_job(job: Job, cfg: Config) -> ScoreResult:
    profile, w = cfg.profile, cfg.scoring.weights
    if job.exp_min is None and job.exp_max is None:
        job.exp_min, job.exp_max = parse_experience(job.experience_text, job.title, job.description)

    matched, skill_weight = skill_matches(job, profile)
    t_score, skill_mult = title_tier(job.title, profile)
    policy = location_policy(job, cfg)
    parts = {
        "title": round(w.title * t_score, 1),
        "skills": round(w.skills * min(skill_weight / profile.skills_saturation, 1.0) * skill_mult, 1),
        "experience": round(w.experience * experience_score(job, profile), 1),
        "location": round(w.location * location_score(job, profile, policy), 1),
    }
    penalty = 15.0 if any(contains_word(job.title, k) for k in profile.title_penalty_keywords) else 0.0
    if penalty:
        parts["penalty"] = -penalty
    total = int(round(max(0.0, min(100.0, sum(parts.values())))))
    return ScoreResult(total=total, breakdown=parts, matched_skills=matched,
                       rejected=hard_reject(job, profile, policy))
