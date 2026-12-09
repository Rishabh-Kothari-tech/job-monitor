"""Source interface and registry. One module per board; adding a board = one new file + config entry."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, ClassVar

from ..config import Config
from ..db import Store
from ..http import Http
from ..models import Job

REGISTRY: dict[str, type["Source"]] = {}


def register(cls: type["Source"]) -> type["Source"]:
    REGISTRY[cls.name] = cls
    return cls


class SourceError(Exception):
    """Raised when a source cannot produce results this run (counts toward failure alerts)."""


class SourceNotConfigured(SourceError):
    """Raised when a source is missing its keys; it is skipped without failure alerts."""


class Source(ABC):
    name: ClassVar[str]

    def __init__(self, cfg: Config, http: Http, store: Store):
        self.cfg = cfg
        self.opts: dict[str, Any] = cfg.source_cfg(self.name)
        self.http = http
        self.store = store
        self.log = logging.getLogger(f"source.{self.name}")

    @abstractmethod
    def fetch(self) -> list[Job]:
        """Return listings. Raise SourceError (or anything) on total failure."""

    def enrich(self, job: Job) -> Job:
        """Optionally fetch the full description for a promising job. Default: no-op."""
        return job
