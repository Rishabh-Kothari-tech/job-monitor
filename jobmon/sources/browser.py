"""Shared Playwright helper for PC-side sources (Naukri, Instahyre, Bayt, GulfTalent, Glassdoor)."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any

from ..config import Config
from .base import SourceError


@contextmanager
def open_browser_context(cfg: Config, opts: dict[str, Any], default_profile: str, log: logging.Logger):
    """Launch a persistent Chromium/Edge context that keeps cookies between runs."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise SourceError("playwright not installed (pip install -r requirements-local.txt)") from e

    profile_dir = str(cfg.resolve(opts.get("profile_dir", default_profile)))
    launch = dict(
        user_data_dir=profile_dir,
        headless=bool(opts.get("headless", True)),
        locale="en-IN",
        timezone_id="Asia/Kolkata",
        viewport={"width": 1366, "height": 900},
        user_agent=cfg.http.user_agent,
        args=["--disable-blink-features=AutomationControlled"],
    )
    channel = opts.get("browser_channel") or "chromium"

    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(
                channel=None if channel == "chromium" else channel, **launch)
        except Exception as e:  # noqa: BLE001
            log.warning("could not launch %s (%s); falling back to bundled chromium", channel, e)
            ctx = p.chromium.launch_persistent_context(**launch)
        try:
            yield ctx
        finally:
            ctx.close()


def diagnose_block(page) -> str:
    try:
        content = page.content().lower()
    except Exception:  # noqa: BLE001
        return "page still loading / navigation interrupted"
    if any(w in content for w in ("just a moment", "cf-challenge", "captcha", "access denied", "verify you are human")):
        return "cloudflare/captcha wall"
    return "no results parsed"
