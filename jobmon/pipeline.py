"""One monitoring run: fetch → dedup → enrich → score → store → alert → health bookkeeping."""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass, field

from .config import Config
from .db import Store, now_iso
from .http import Http
from .models import Job, ScoreResult
from .notifier import Notifier
from .scoring import prefilter_title, score_job
from .sources import REGISTRY, SourceNotConfigured

log = logging.getLogger("pipeline")


@dataclass
class SourceStats:
    fetched: int = 0
    new: int = 0
    duplicates: int = 0
    rejected: int = 0
    matched: int = 0
    alerted: int = 0
    seeded: bool = False
    error: str | None = None


@dataclass
class RunResult:
    runner: str
    sources: dict[str, SourceStats] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {name: vars(s) for name, s in self.sources.items()}


def select_sources(cfg: Config, runner: str, only: list[str] | None) -> list[str]:
    if only:
        names = only
    elif runner == "all":
        names = list(cfg.sources)
    elif runner in cfg.runners:
        names = cfg.runners[runner]
    else:
        raise ValueError(f"unknown runner '{runner}'. Known: {', '.join(cfg.runners)} or 'all'")
    unknown = [n for n in names if n not in REGISTRY]
    if unknown:
        raise ValueError(f"no source module for: {', '.join(unknown)}")
    return [n for n in names if only or cfg.source_cfg(n).get("enabled", False)]


def run(
    cfg: Config,
    store: Store,
    notifier: Notifier,
    runner: str = "github",
    only: list[str] | None = None,
    force_seed: bool = False,
    show_scores: bool = False,
    http: Http | None = None,
) -> RunResult:
    started = now_iso()
    http = http or Http(cfg.http)
    result = RunResult(runner=runner)
    threshold = cfg.scoring.threshold
    alert_budget = cfg.notifications.max_alerts_per_run
    overflow: list[tuple[Job, ScoreResult]] = []

    for name in select_sources(cfg, runner, only):
        stats = result.sources.setdefault(name, SourceStats())
        source = REGISTRY[name](cfg, http, store)
        log.info("── %s ──", name)
        try:
            jobs = source.fetch()
        except SourceNotConfigured as e:
            stats.error = None
            log.info("%s skipped: %s", name, e)
            continue
        except Exception as e:  # noqa: BLE001  (one broken board must never stop the others)
            stats.error = f"{type(e).__name__}: {e}"
            log.error("%s failed: %s", name, stats.error)
            _handle_failure(cfg, store, notifier, name, stats.error)
            store.commit()
            continue

        stats.fetched = len(jobs)
        seeding = force_seed or (cfg.notifications.seed_new_sources and not store.has_succeeded_before(name))
        stats.seeded = seeding
        matches: list[tuple[Job, ScoreResult]] = []
        scored_log: list[tuple[Job, ScoreResult]] = []

        for job in jobs:
            if not job.url or not job.title:
                continue
            if store.is_seen(job):
                stats.duplicates += 1
                continue
            stats.new += 1
            if job.needs_detail and prefilter_title(job, cfg.profile):
                try:
                    job = source.enrich(job)
                except Exception as e:  # noqa: BLE001
                    log.debug("enrich failed: %s", e)
            res = score_job(job, cfg)
            scored_log.append((job, res))
            if not res.passed_filters:
                stats.rejected += 1
            elif res.total >= threshold:
                matches.append((job, res))
            store.record(job, res, "seen")

        stats.matched = len(matches)
        matches.sort(key=lambda m: m[1].total, reverse=True)

        if show_scores:
            for job, res in sorted(scored_log, key=lambda m: m[1].total, reverse=True):
                flag = f"REJECT: {res.rejected}" if res.rejected else ("ALERT" if res.total >= threshold else "")
                log.info("%3d %-55.55s | %-22.22s | %s %s", res.total, job.title, job.company,
                         res.breakdown, flag)

        if seeding:
            top = matches[: cfg.notifications.seed_alert_limit]
            for job, res in matches[len(top):]:
                store.set_status(job, "seeded")
            notifier.message(
                f"🌱 <b>First run for {html.escape(name)}</b>: {stats.new} listings marked as seen. "
                f"{len(matches)} matched ≥{threshold}; sending the top {len(top)}. "
                f"From now on you'll only get new postings."
            )
            matches = top
            budget_here = len(top)
        else:
            budget_here = max(0, alert_budget)

        for i, (job, res) in enumerate(matches):
            if i < budget_here and (seeding or alert_budget > 0):
                if notifier.job_alert(job, res):
                    store.set_status(job, "notified")
                    stats.alerted += 1
                    if not seeding:
                        alert_budget -= 1
            else:
                overflow.append((job, res))
                store.set_status(job, "suppressed")

        if store.mark_success(name):
            notifier.message(f"✅ <b>{html.escape(name)}</b> is working again.")
        store.commit()
        log.info("%s: fetched=%d new=%d dup=%d rejected=%d matched=%d alerted=%d%s",
                 name, stats.fetched, stats.new, stats.duplicates, stats.rejected, stats.matched,
                 stats.alerted, " (seed run)" if seeding else "")

    if overflow:
        _send_overflow(notifier, overflow)

    pruned = store.prune(cfg.storage.prune_after_days)
    if pruned:
        log.info("pruned %d old jobs", pruned)
    store.log_run(runner, started, result.as_dict())
    store.commit()
    return result


def _handle_failure(cfg: Config, store: Store, notifier: Notifier, name: str, error: str) -> None:
    count = store.mark_failure(name, error)
    row = store.health(name)
    limit = cfg.notifications.failure_alert_after
    if count >= limit and not row["alerted"]:
        sent = notifier.message(
            f"⚠️ <b>{html.escape(name)}</b> has failed {count} runs in a row.\n"
            f"Last error: <code>{html.escape(error[:300])}</code>\n"
            f"The other sources are still running."
        )
        if sent:
            store.mark_alerted(name)


def _send_overflow(notifier: Notifier, overflow: list[tuple[Job, ScoreResult]]) -> None:
    overflow.sort(key=lambda m: m[1].total, reverse=True)
    lines = [f"➕ <b>{len(overflow)} more matches this run</b> (over the per-run alert limit):"]
    for job, res in overflow[:15]:
        lines.append(
            f"• {res.total} · <a href=\"{html.escape(job.url, quote=True)}\">{html.escape(job.title)}</a>"
            f" — {html.escape(job.company)}"
        )
    if len(overflow) > 15:
        lines.append(f"…and {len(overflow) - 15} more (see `python main.py recent`).")
    notifier.message("\n".join(lines))
