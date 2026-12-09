"""Run the real source classes end-to-end against a mocked network."""


import httpx
import pytest
from conftest import load_json, load_text

from jobmon.db import Store
from jobmon.http import Http
from jobmon.pipeline import run
from jobmon.sources.base import SourceError
from jobmon.sources.ats import ATSSource
from jobmon.sources.linkedin import LinkedInSource


class Rec:
    def __init__(self):
        self.alerts, self.messages = [], []

    def job_alert(self, job, res):
        self.alerts.append((job.source, job.title, res.total))
        return True

    def message(self, t):
        self.messages.append(t)
        return True


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "boards-api.greenhouse.io/v1/boards/gleanwork" in url:
        return httpx.Response(200, json=load_json("greenhouse.json"))
    if "api.lever.co/v0/postings/meesho" in url:
        return httpx.Response(200, json=load_json("lever.json"))
    if "api.ashbyhq.com/posting-api/job-board/sarvam" in url:
        return httpx.Response(200, json=load_json("ashby.json"))
    if "api.lever.co/v0/postings/razorpay" in url:          # auto-detected on the 2nd provider
        return httpx.Response(200, json=[])
    if "myworkdayjobs.com/wday/cxs/intel/External/jobs" in url:
        return httpx.Response(200, json=load_json("workday.json"))
    if "myworkdayjobs.com/wday/cxs/intel/External/job/" in url:
        return httpx.Response(200, json={"jobPostingInfo": {
            "jobDescription": "<p>Python, PyTorch, deep learning, LLM. 0-2 years.</p>",
            "location": "Bangalore", "country": {"descriptor": "India"}}})
    if "seeMoreJobPostings" in url:
        return httpx.Response(200, text=load_text("linkedin_search.html"))
    if "jobs-guest/jobs/api/jobPosting" in url:
        return httpx.Response(200, text=load_text("linkedin_detail.html"))
    return httpx.Response(404, text="nope")


@pytest.fixture
def setup(cfg):
    cfg.sources["ats"] = {
        "enabled": True, "india_only": True, "search_terms": ["machine learning"],
        "greenhouse": [{"slug": "gleanwork", "name": "Glean"}], "lever": ["meesho"],
        "ashby": [{"slug": "sarvam", "name": "Sarvam AI"}],
        "workday": [{"name": "Intel", "url": "https://intel.wd1.myworkdayjobs.com/External"}],
        "auto": ["razorpay", "doesnotexist"],
    }
    cfg.sources["linkedin"].update(delay_seconds=0, queries=["ml engineer"])
    cfg.http.max_retries = 1
    http = Http(cfg.http, transport=httpx.MockTransport(handler))
    return cfg, http, Store(":memory:")


def test_ats_end_to_end(setup):
    cfg, http, store = setup
    src = ATSSource(cfg, http, store)
    jobs = src.fetch()
    titles = {j.title for j in jobs}
    assert "ML Engineer" not in titles                       # Palo Alto filtered (india_only)
    assert "Machine Learning Engineer" in titles             # Workday India role kept
    assert "ML Researcher" not in titles                     # Workday San Jose dropped
    assert store.ats_lookup("razorpay")["provider"] == "lever"
    assert store.ats_lookup("doesnotexist")["provider"] is None


def test_full_run_github_runner(setup):
    cfg, http, store = setup
    cfg.runners["t"] = ["ats", "linkedin"]
    cfg.notifications.seed_new_sources = False
    n = Rec()
    res = run(cfg, store, n, runner="t", http=http)
    sent = {(s, t) for s, t, _ in n.alerts}
    assert ("ats:greenhouse", "Software Engineer, Machine Learning") in sent
    assert ("ats:lever", "AI Engineer - Agentic Systems") in sent
    assert ("ats:ashby", "Applied AI Engineer") in sent
    assert ("ats:workday", "Machine Learning Engineer") in sent
    assert ("linkedin", "Machine Learning Engineer") in sent
    assert not any(t == "Java Developer" for _, t, _ in n.alerts)
    assert all(score >= cfg.scoring.threshold for *_, score in n.alerts)
    assert res.sources["linkedin"].error is None
    # second run: nothing new
    n2 = Rec()
    run(cfg, store, n2, runner="t", http=http)
    assert n2.alerts == []


def test_linkedin_all_blocked_raises(cfg):
    cfg.sources["linkedin"].update(delay_seconds=0, queries=["a", "b"])
    cfg.http.max_retries = 1
    http = Http(cfg.http, transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(SourceError):
        LinkedInSource(cfg, http, Store(":memory:")).fetch()
