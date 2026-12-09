import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jobmon.config import load_config  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def cfg(monkeypatch):
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "JOBMON_THRESHOLD"):
        monkeypatch.delenv(k, raising=False)
    return load_config(ROOT / "config.yaml")


def load_json(name):
    return json.loads((FIX / name).read_text())


def load_text(name):
    return (FIX / name).read_text()
