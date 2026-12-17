"""Load and validate config.yaml + environment secrets."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator


class Profile(BaseModel):
    target_roles: list[str]
    skills: dict[str, float]
    skills_saturation: float = 10
    preferred_locations: list[str]
    accept_remote_india: bool = True
    accept_global_remote: bool = False
    reject_min_years_at_least: float = 5
    fresher_only: bool = False
    max_preferred_years: float = 2
    exclude_title_keywords: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    exclude_title_patterns: list[str] = Field(default_factory=list)
    title_tiers: dict[str, list[str]] = Field(default_factory=dict)
    title_penalty_keywords: list[str] = Field(default_factory=list)


class Weights(BaseModel):
    title: float = 40
    skills: float = 35
    experience: float = 15
    location: float = 10


class Scoring(BaseModel):
    threshold: int = 70
    weights: Weights = Weights()

    @field_validator("threshold")
    @classmethod
    def _range(cls, v: int) -> int:
        if not 0 <= v <= 100:
            raise ValueError("threshold must be 0-100")
        return v


class Notifications(BaseModel):
    telegram: bool = True
    max_alerts_per_run: int = 20
    failure_alert_after: int = 3
    seed_new_sources: bool = True
    seed_alert_limit: int = 5
    github_stale_hours: float = 9      # local runner warns if GitHub's cloud runs stop


class Storage(BaseModel):
    db_path: str = "data/jobs.db"
    content_dedup_days: int = 30
    prune_after_days: int = 90


class HttpSettings(BaseModel):
    timeout_seconds: float = 25
    max_retries: int = 3
    user_agent: str = "Mozilla/5.0"


class Secrets(BaseModel):
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    adzuna_app_id: str | None = None
    adzuna_app_key: str | None = None


class Config(BaseModel):
    profile: Profile
    scoring: Scoring = Scoring()
    notifications: Notifications = Notifications()
    storage: Storage = Storage()
    runners: dict[str, list[str]] = Field(default_factory=dict)
    http: HttpSettings = HttpSettings()
    sources: dict[str, dict[str, Any]] = Field(default_factory=dict)
    secrets: Secrets = Secrets()
    base_dir: Path = Path(".")

    def source_cfg(self, name: str) -> dict[str, Any]:
        return self.sources.get(name, {})

    def resolve(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.base_dir / p


def load_config(path: str | os.PathLike = "config.yaml") -> Config:
    path = Path(path).resolve()
    base_dir = path.parent
    load_dotenv(base_dir / ".env")
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    secrets = Secrets(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN") or None,
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID") or None,
        adzuna_app_id=os.getenv("ADZUNA_APP_ID") or None,
        adzuna_app_key=os.getenv("ADZUNA_APP_KEY") or None,
    )
    # Optional threshold override without editing the file (handy for tuning on GitHub).
    if os.getenv("JOBMON_THRESHOLD"):
        raw.setdefault("scoring", {})["threshold"] = int(os.environ["JOBMON_THRESHOLD"])
    return Config(**raw, secrets=secrets, base_dir=base_dir)
