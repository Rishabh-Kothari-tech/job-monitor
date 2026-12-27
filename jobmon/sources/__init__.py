"""Importing the modules registers each source in REGISTRY."""

from . import (  # noqa: F401
    adzuna,
    ats,
    bayt,
    cutshort,
    glassdoor,
    gulftalent,
    indeed,
    instahyre,
    linkedin,
    naukri,
    remoteok,
    remotive,
    wellfound,
)
from .base import REGISTRY, Source, SourceError, SourceNotConfigured

__all__ = ["REGISTRY", "Source", "SourceError", "SourceNotConfigured"]
