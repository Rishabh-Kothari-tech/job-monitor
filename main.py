#!/usr/bin/env python3
"""Job monitor CLI.

  python main.py run --runner github            # what GitHub Actions runs every 2 hours
  python main.py run --runner local --sync-github-state   # what Windows Task Scheduler runs (Naukri)
  python main.py run --dry-run --show-scores    # see scores, send nothing, change nothing
  python main.py test-telegram                  # send a sample alert
  python main.py telegram-chat-id               # find your chat id after messaging the bot
  python main.py check-watchlist                # which company career boards resolve
  python main.py recent --days 3                # best recent matches from the database
  python main.py stats                          # counts + source health
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from jobmon.config import load_config
from jobmon.db import Store
from jobmon.logging_setup import setup_logging
from jobmon.models import Job, ScoreResult
from jobmon.notifier import Notifier, fetch_chat_ids

log = logging.getLogger("main")
ROOT = Path(__file__).resolve().parent


def sync_github_state(target: Path) -> bool:
    """Copy jobs.db from the repo's `state` branch so local alerts skip jobs GitHub already sent."""
    try:
        subprocess.run(
            ["git", "fetch", "--depth=1", "origin", "+refs/heads/state:refs/remotes/origin/state"],
            cwd=ROOT, check=True, capture_output=True, timeout=60,
        )
        blob = subprocess.run(["git", "show", "origin/state:jobs.db"], cwd=ROOT, check=True,
                              capture_output=True, timeout=60).stdout
    except (subprocess.SubprocessError, FileNotFoundError) as e:
        log.warning("could not sync GitHub state (continuing without it): %s", e)
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(blob)
    log.info("synced GitHub state (%d KB)", len(blob) // 1024)
    return True


def cmd_run(args, cfg) -> int:
    db_path = cfg.resolve(cfg.storage.db_path)
    if args.dry_run:
        store = Store.scratch_copy(db_path, cfg.storage.content_dedup_days)
    else:
        store = Store(db_path, cfg.storage.content_dedup_days)

    shared = Path(args.shared_db) if args.shared_db else None
    if args.sync_github_state:
        shared = shared or cfg.resolve("data/github_state.db")
        sync_github_state(shared)
    if shared and store.attach_shared(shared):
        log.info("cross-checking against %s", shared)

    notifier = Notifier(cfg.secrets.telegram_bot_token, cfg.secrets.telegram_chat_id,
                        enabled=cfg.notifications.telegram, dry_run=args.dry_run)
    from jobmon.pipeline import run

    only = [s.strip() for s in args.source.split(",")] if args.source else None
    try:
        result = run(cfg, store, notifier, runner=args.runner, only=only, force_seed=args.seed,
                     show_scores=args.show_scores)
    finally:
        notifier.close()
        store.close()
    total_alerts = sum(s.alerted for s in result.sources.values())
    failed = [n for n, s in result.sources.items() if s.error]
    log.info("run complete: %d alerts sent%s", total_alerts, f"; failed: {', '.join(failed)}" if failed else "")
    return 0


def cmd_test_telegram(args, cfg) -> int:
    n = Notifier(cfg.secrets.telegram_bot_token, cfg.secrets.telegram_chat_id)
    if not n.live:
        print("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env first.")
        return 1
    job = Job(source="linkedin", title="Machine Learning Engineer (Test Alert)", company="Example Labs",
              url="https://www.linkedin.com/jobs/", location="Bengaluru, India", experience_text="0-2 Yrs",
              posted_at=datetime.now(timezone.utc))
    ok = n.job_alert(job, ScoreResult(total=88, breakdown={}, matched_skills=["python", "pytorch", "llm"]))
    print("Sent ✔" if ok else "Failed - check the token / chat id")
    return 0 if ok else 1


def cmd_chat_id(args, cfg) -> int:
    token = cfg.secrets.telegram_bot_token
    if not token:
        print("Set TELEGRAM_BOT_TOKEN in .env, send any message to your bot, then run this again.")
        return 1
    chats = fetch_chat_ids(token)
    if not chats:
        print("No messages yet. Open your bot in Telegram, press Start / send 'hi', then rerun.")
        return 1
    for cid, name in chats:
        print(f"TELEGRAM_CHAT_ID={cid}    ({name})")
    if args.write:
        env_path = Path(args.config).resolve().parent / ".env"
        lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
        new_line = f"TELEGRAM_CHAT_ID={chats[0][0]}"
        replaced = False
        for i, line in enumerate(lines):
            if line.strip().startswith("TELEGRAM_CHAT_ID="):
                lines[i], replaced = new_line, True
        if not replaced:
            lines.append(new_line)
        env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Saved TELEGRAM_CHAT_ID={chats[0][0]} to .env")
        import os
        os.environ["TELEGRAM_CHAT_ID"] = chats[0][0]
    return 0


def cmd_check_watchlist(args, cfg) -> int:
    from jobmon.http import Http
    from jobmon.sources.ats import ATSSource

    store = Store(cfg.resolve(cfg.storage.db_path), cfg.storage.content_dedup_days)
    if args.recheck:
        store.conn.execute("DELETE FROM ats_cache")
    src = ATSSource(cfg, Http(cfg.http), store)
    opts = src.opts
    print(f"{'company':<22} {'provider':<11} result")
    for provider in ("greenhouse", "lever", "ashby"):
        for item in opts.get(provider, []) or []:
            slug = item if isinstance(item, str) else item["slug"]
            try:
                data = src._fetch_raw(provider, slug)
                n = len(data.get("jobs", [])) if isinstance(data, dict) else len(data)
                print(f"{slug:<22} {provider:<11} ok, {n} open roles")
            except Exception as e:  # noqa: BLE001
                print(f"{slug:<22} {provider:<11} FAILED: {e}")
    for item in opts.get("auto", []) or []:
        slug = item if isinstance(item, str) else item["slug"]
        provider = src._resolve(slug)
        print(f"{slug:<22} {provider or '-':<11} {'found' if provider else 'no public board (unverified slug)'}")
    for item in opts.get("workday", []) or []:
        try:
            jobs = src._fetch_workday(item["url"], item.get("name", ""))
            print(f"{item.get('name', item['url']):<22} {'workday':<11} ok, {len(jobs)} roles for search terms")
        except Exception as e:  # noqa: BLE001
            print(f"{item.get('name', item['url']):<22} {'workday':<11} FAILED: {e}")
    store.close()
    return 0


def cmd_recent(args, cfg) -> int:
    store = Store(cfg.resolve(cfg.storage.db_path))
    rows = store.recent(args.days, args.min_score if args.min_score is not None else cfg.scoring.threshold)
    for r in rows:
        print(f"{r['score']:>3}  {r['status']:<10} {r['title'][:50]:<50}  {r['company'][:22]:<22}  {r['url']}")
    if not rows:
        print("Nothing yet.")
    store.close()
    return 0


def cmd_stats(args, cfg) -> int:
    import json
    store = Store(cfg.resolve(cfg.storage.db_path))
    print(json.dumps(store.stats(), indent=2))
    store.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Job monitor with Telegram alerts")
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="fetch, score and alert")
    r.add_argument("--runner", default="github", help="github | local | all (see `runners` in config.yaml)")
    r.add_argument("--source", help="comma-separated sources to run instead of the runner's list")
    r.add_argument("--dry-run", action="store_true", help="send nothing and leave the database untouched")
    r.add_argument("--seed", action="store_true", help="mark everything as seen (alerts only the top few)")
    r.add_argument("--show-scores", action="store_true", help="log every new job's score breakdown")
    r.add_argument("--shared-db", help="extra read-only jobs.db to dedup against")
    r.add_argument("--sync-github-state", action="store_true",
                   help="pull jobs.db from the repo's state branch and dedup against it")

    sub.add_parser("test-telegram")
    tc = sub.add_parser("telegram-chat-id")
    tc.add_argument("--write", action="store_true", help="save the chat id into .env")
    w = sub.add_parser("check-watchlist")
    w.add_argument("--recheck", action="store_true", help="forget cached provider lookups first")
    rc = sub.add_parser("recent")
    rc.add_argument("--days", type=int, default=7)
    rc.add_argument("--min-score", type=int)
    sub.add_parser("stats")

    args = p.parse_args(argv)
    setup_logging(ROOT / "logs", args.verbose)
    try:
        cfg = load_config(args.config)
    except Exception as e:  # noqa: BLE001
        log.error("config error: %s", e)
        return 2
    handlers = {
        "run": cmd_run, "test-telegram": cmd_test_telegram, "telegram-chat-id": cmd_chat_id,
        "check-watchlist": cmd_check_watchlist, "recent": cmd_recent, "stats": cmd_stats,
    }
    return handlers[args.cmd](args, cfg)


if __name__ == "__main__":
    sys.exit(main())
