import pytest

from jobmon.db import Store
from jobmon.models import Job
from jobmon.pipeline import run
from jobmon.sources.base import REGISTRY, Source, SourceError


class FakeNotifier:
    def __init__(self):
        self.alerts, self.messages = [], []

    def job_alert(self, job, res):
        self.alerts.append((job.title, res.total))
        return True

    def message(self, text):
        self.messages.append(text)
        return True


FEED: dict = {"jobs": [], "fail": False}


class FakeSource(Source):
    name = "fake"

    def fetch(self):
        if FEED["fail"]:
            raise SourceError("boom")
        return list(FEED["jobs"])


def mk(title, n, desc="Python PyTorch LLM transformers deep learning, 0-2 years"):
    return Job(source="fake", title=title, company=f"Co{n}", url=f"https://jobs.example.com/{n}",
               location="Pune, India", description=desc)


@pytest.fixture
def env(cfg):
    REGISTRY["fake"] = FakeSource
    cfg.sources["fake"] = {"enabled": True}
    cfg.runners["test"] = ["fake"]
    FEED.update(jobs=[], fail=False)
    yield cfg, Store(":memory:"), FakeNotifier()
    REGISTRY.pop("fake", None)


def go(env):
    cfg, store, n = env
    return run(cfg, store, n, runner="test", http=object())


def test_seed_then_alert_once(env):
    cfg, store, n = env
    FEED["jobs"] = [mk("ML Engineer", i) for i in range(8)] + [mk("Java Developer", 99, "Java")]
    r = go(env)
    assert r.sources["fake"].seeded
    assert len(n.alerts) == cfg.notifications.seed_alert_limit       # only the top few on the first run
    assert any("First run" in m for m in n.messages)

    n.alerts.clear()
    FEED["jobs"] = FEED["jobs"] + [mk("AI Engineer", 200)]
    go(env)
    assert n.alerts == [("AI Engineer", n.alerts[0][1])]              # only the genuinely new one

    n.alerts.clear()
    go(env)
    assert n.alerts == []                                              # never twice


def test_cross_source_duplicate_by_company_title(env):
    cfg, store, n = env
    FEED["jobs"] = [mk("Seed", 0)]
    go(env)
    n.alerts.clear()
    a = mk("ML Engineer", 1)
    b = Job(source="fake", title="ML engineer", company="Co1 Pvt Ltd", url="https://other-board.com/xyz",
            location="Pune", description=a.description)
    FEED["jobs"] = [a, b]
    go(env)
    assert len(n.alerts) == 1


def test_failure_alert_after_three_and_recovery(env):
    cfg, store, n = env
    FEED["fail"] = True
    for _ in range(5):
        go(env)
    failures = [m for m in n.messages if "failed" in m]
    assert len(failures) == 1 and "3 runs" in failures[0]
    FEED["fail"] = False
    go(env)
    assert any("working again" in m for m in n.messages)


def test_alert_cap_and_overflow(env):
    cfg, store, n = env
    cfg.notifications.max_alerts_per_run = 3
    FEED["jobs"] = [mk("Seed", 0)]
    go(env)
    n.alerts.clear(); n.messages.clear()
    FEED["jobs"] = [mk("ML Engineer", i) for i in range(1, 8)]
    go(env)
    assert len(n.alerts) == 3
    assert any("4 more matches" in m for m in n.messages)
