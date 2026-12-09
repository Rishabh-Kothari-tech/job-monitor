"""Telegram notifications (plain Bot API over HTTPS; no bot framework needed)."""

from __future__ import annotations

import html
import logging
import time

import httpx

from .models import Job, ScoreResult

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"


def format_job(job: Job, result: ScoreResult) -> str:
    e = html.escape
    exp = job.experience_text or (
        f"{job.exp_min:g}-{job.exp_max:g} yrs" if job.exp_min is not None and job.exp_max is not None
        else f"{job.exp_min:g}+ yrs" if job.exp_min is not None else "Not stated"
    )
    skills = ", ".join(result.matched_skills) or "—"
    posted = f"\n🕒 Posted: {job.posted_at:%d %b %Y}" if job.posted_at else ""
    return (
        f"🎯 <b>{e(job.title)}</b>\n"
        f"🏢 {e(job.company)}\n"
        f"📍 {e(job.location or 'Not stated')}\n"
        f"💼 Experience: {e(exp)}\n"
        f"⭐ Match: <b>{result.total}/100</b>\n"
        f"🧠 Skills: {e(skills)}\n"
        f"🔎 Source: {e(job.source_label)}{posted}\n"
        f"🔗 <a href=\"{e(job.url, quote=True)}\">Open listing</a>"
    )


class Notifier:
    """Sends to Telegram when configured; otherwise (or in dry-run) prints to the log."""

    def __init__(self, token: str | None, chat_id: str | None, enabled: bool = True, dry_run: bool = False):
        self.token = token
        self.chat_id = chat_id
        self.live = bool(enabled and token and chat_id and not dry_run)
        self.client = httpx.Client(timeout=20)
        if enabled and not dry_run and not (token and chat_id):
            log.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing - alerts will only be logged")

    def _send(self, text: str, button_url: str | None = None) -> bool:
        if not self.live:
            log.info("[alert]\n%s", text)
            return True
        payload: dict = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if button_url:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": "Apply / View ↗", "url": button_url}]]}
        for attempt in range(4):
            try:
                r = self.client.post(API.format(token=self.token, method="sendMessage"), json=payload)
            except httpx.HTTPError as e:
                log.warning("telegram send failed (attempt %d): %s", attempt + 1, e)
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 429:
                wait = r.json().get("parameters", {}).get("retry_after", 5)
                time.sleep(min(wait, 60))
                continue
            if r.status_code == 400 and button_url:
                # A malformed URL makes Telegram reject the button; send without it.
                payload.pop("reply_markup", None)
                button_url = None
                continue
            if r.is_success:
                time.sleep(1.1)        # stay well under Telegram's per-chat limit
                return True
            log.error("telegram error %s: %s", r.status_code, r.text[:200])
            return False
        return False

    def job_alert(self, job: Job, result: ScoreResult) -> bool:
        url = job.url if job.url.startswith("http") else None
        return self._send(format_job(job, result), url)

    def message(self, text: str) -> bool:
        return self._send(text)

    def close(self) -> None:
        self.client.close()


def fetch_chat_ids(token: str) -> list[tuple[str, str]]:
    """Helper for setup: list chats that have messaged the bot (private chats first, newest first)."""
    r = httpx.get(API.format(token=token, method="getUpdates"), timeout=20)
    r.raise_for_status()
    out: dict[str, tuple[int, str]] = {}
    for upd in reversed(r.json().get("result", [])):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("id") and str(chat["id"]) not in out:
            rank = 0 if chat.get("type") == "private" else 1
            out[str(chat["id"])] = (rank, chat.get("username") or chat.get("title") or chat.get("first_name") or "")
    return [(cid, name) for cid, (rank, name) in sorted(out.items(), key=lambda kv: kv[1][0])]
