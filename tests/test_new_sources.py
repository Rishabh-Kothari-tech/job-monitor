"""Tests for the 7 new sources and per-source location policies."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx

from jobmon.db import Store
from jobmon.http import Http
from jobmon.models import Job
from jobmon.pipeline import select_sources
from jobmon.scoring import score_job
from jobmon.sources import REGISTRY
from jobmon.sources.bayt import apply_bayt_detail, build_search_url as bayt_url, parse_bayt_search
from jobmon.sources.cutshort import CutshortSource, job_from_page, parse_sitemap, slug_title
from jobmon.sources.glassdoor import parse_glassdoor_html, rows_to_jobs as gd_rows
from jobmon.sources.gulftalent import (
    apply_gulftalent_detail,
    build_search_url as gt_url,
    parse_gulftalent_search,
)
from jobmon.sources.instahyre import (
    apply_instahyre_detail,
    build_search_url as ih_url,
    parse_instahyre_api,
    parse_instahyre_dom,
)
from jobmon.sources.jsonld import apply_posting, job_postings
from jobmon.sources.remoteok import parse_remoteok
from jobmon.sources.wellfound import WellfoundSource, parse_wellfound


def test_registry_and_runners(cfg):
    for name in ("wellfound", "cutshort", "remoteok", "glassdoor", "instahyre", "bayt", "gulftalent"):
        assert name in REGISTRY
    gh = select_sources(cfg, "github", None)
    assert {"wellfound", "cutshort", "remoteok"}.issubset(set(gh))
    loc = select_sources(cfg, "local", None)
    assert {"naukri", "glassdoor", "instahyre", "bayt", "gulftalent"}.issubset(set(loc))


def test_location_policy_gulf_and_global_remote(cfg):
    # Gulf allowed on Bayt & GulfTalent, rejected on LinkedIn
    dubai_bayt = Job(
        source="bayt", title="Machine Learning Engineer", company="G42",
        url="https://www.bayt.com/en/uae/jobs/ml-1/", location="Dubai, UAE",
        description="Python, PyTorch, LLM, deep learning. Freshers welcome.",
    )
    res = score_job(dubai_bayt, cfg)
    assert res.passed_filters
    assert res.breakdown["location"] == 7.0
    assert res.total >= cfg.scoring.threshold

    dubai_li = Job(
        source="linkedin", title="Machine Learning Engineer", company="G42",
        url="https://www.linkedin.com/jobs/view/123", location="Dubai, UAE",
        description="Python, PyTorch, LLM, deep learning.",
    )
    assert "outside India" in (score_job(dubai_li, cfg).rejected or "")

    us_bayt = Job(
        source="bayt", title="Machine Learning Engineer", company="Acme",
        url="https://www.bayt.com/en/us/jobs/ml-2/", location="New York, USA",
        description="Python, PyTorch, LLM.",
    )
    assert "outside India/gulf" in (score_job(us_bayt, cfg).rejected or "")

    # Worldwide remote allowed on RemoteOK & Wellfound, rejected on LinkedIn
    ww_rok = Job(
        source="remoteok", title="AI Engineer", company="RemoteAI",
        url="https://remoteok.com/remote-jobs/99", location="Remote (Worldwide)",
        description="Python, PyTorch, agentic AI, LLM.", is_remote=True,
    )
    assert score_job(ww_rok, cfg).passed_filters

    us_rok = Job(
        source="remoteok", title="AI Engineer", company="USOnly",
        url="https://remoteok.com/remote-jobs/100", location="Remote (US Only)",
        description="Python, PyTorch, agentic AI, LLM.", is_remote=True,
    )
    assert not score_job(us_rok, cfg).passed_filters

    ww_li = Job(
        source="linkedin", title="AI Engineer", company="RemoteAI",
        url="https://www.linkedin.com/jobs/view/999", location="Remote",
        description="Python, PyTorch, agentic AI, LLM.", is_remote=True,
    )
    assert "no India eligibility" in (score_job(ww_li, cfg).rejected or "")

    # Strict fresher-only still applies on all new sources
    exp_bayt = Job(
        source="bayt", title="Machine Learning Engineer", company="G42",
        url="https://www.bayt.com/en/uae/jobs/ml-3/", location="Dubai, UAE",
        description="Python, PyTorch, LLM. 2+ years of experience required.",
    )
    assert "not for freshers" in (score_job(exp_bayt, cfg).rejected or "")


def test_parse_remoteok():
    payload = [
        {"legal": "Notice"},
        {
            "id": "109876",
            "epoch": 1766700000,
            "company": "OpenLabs",
            "position": "Junior AI Engineer",
            "location": "Worldwide",
            "tags": ["python", "llm", "pytorch"],
            "description": "<p>Build LLM agents in Python.</p>",
            "url": "https://remoteok.com/remote-jobs/109876",
        },
        {
            "id": "109877",
            "epoch": 1766700000,
            "company": "USCorp",
            "position": "AI Engineer",
            "location": "United States",
            "tags": ["python"],
            "description": "<p>US only</p>",
        },
    ]
    jobs = parse_remoteok(payload)
    assert len(jobs) == 2
    assert jobs[0].location == "Remote (Worldwide)"
    assert jobs[0].source_label == "RemoteOK"
    assert jobs[1].location == "Remote (United States)"


def test_wellfound_parse_and_enrich(cfg):
    apollo = {
        "StartupResult:1": {
            "name": "Sarvam",
            "highlightedJobListings": [{"__ref": "JobListingSearchResult:42"}, {"__ref": "JobListingSearchResult:43"}],
        },
        "JobListingSearchResult:42": {
            "id": "42",
            "slug": "ai-engineer",
            "title": "AI Engineer",
            "locationNames": ["Bengaluru"],
            "remote": False,
            "yearsExperienceMin": 0,
            "liveStartAt": 1766700000,
        },
        "JobListingSearchResult:43": {
            "id": "43",
            "slug": "ml-engineer",
            "title": "ML Engineer",
            "locationNames": [],
            "remote": True,
            "acceptedRemoteLocationNames": ["India"],
            "yearsExperienceMin": 3,
            "liveStartAt": 1766700000,
        },
    }
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps({"props": {"pageProps": {"apolloState": {"data": apollo}}}})}</script>'
    jobs = parse_wellfound(html, india_page=True)
    assert len(jobs) == 2
    by_id = {j.external_id: j for j in jobs}
    assert by_id["42"].company == "Sarvam"
    assert by_id["42"].experience_text == "0 years"
    assert by_id["42"].needs_detail is True
    assert by_id["43"].experience_text == "3+ years"
    assert by_id["43"].needs_detail is False

    detail_ld = {
        "@type": "JobPosting",
        "title": "AI Engineer",
        "hiringOrganization": {"name": "Sarvam"},
        "description": "<p>Python, PyTorch, LLM agents.</p>",
        "experienceRequirements": {"monthsOfExperience": 0},
    }
    detail_html = f'<script type="application/ld+json">{json.dumps(detail_ld)}</script>'
    http = Http(cfg.http, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=detail_html)))
    src = WellfoundSource(cfg, http, Store(":memory:"))
    src._details_left = 5
    enriched = src.enrich(by_id["42"])
    assert "PyTorch" in enriched.description
    assert enriched.needs_detail is False


def test_cutshort_sitemap_and_page(cfg):
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    xml = f"""<urlset>
      <url><loc>https://cutshort.io/job/Machine-Learning-Engineer-Bengaluru-Acme-AbC123</loc><lastmod>{now}</lastmod></url>
      <url><loc>https://cutshort.io/job/PHP-Developer-Pune-OldCo-XyZ999</loc><lastmod>{now}</lastmod></url>
    </urlset>"""
    entries = parse_sitemap(xml, None)
    assert len(entries) == 2
    assert slug_title(entries[0][0]) == "Machine Learning Engineer Bengaluru Acme"

    ld = {
        "@type": "JobPosting",
        "title": "Machine Learning Engineer",
        "hiringOrganization": {"name": "Acme"},
        "description": "<p>Python, PyTorch, LLMs. Freshers welcome.</p>",
        "skills": "Python, PyTorch, LLM",
        "jobLocationType": "TELECOMMUTE",
        "experienceRequirements": {"monthsOfExperience": 0},
    }
    page_html = f'<script type="application/ld+json">{json.dumps(ld)}</script>'
    job = job_from_page(entries[0][0], page_html)
    assert job is not None
    assert job.location == "Remote, India"
    assert job.experience_text == "0 years"

    def handler(req: httpx.Request) -> httpx.Response:
        if "jobs-sitemap.xml" in str(req.url):
            return httpx.Response(200, text=xml)
        return httpx.Response(200, text=page_html)

    cfg.sources["cutshort"].update(delay_seconds=0, max_detail_fetches=5)
    http = Http(cfg.http, transport=httpx.MockTransport(handler))
    fetched = CutshortSource(cfg, http, Store(":memory:")).fetch()
    assert len(fetched) == 1                    # PHP Developer skipped by prefilter/tier
    assert fetched[0].title == "Machine Learning Engineer"


def test_glassdoor_parsers():
    rows = [{
        "id": "gd1",
        "title": "Junior AI Engineer",
        "company": "BetaAI",
        "location": "Bengaluru",
        "job_url": "https://www.glassdoor.co.in/job-listing/1",
        "description": "Python, PyTorch, LLMs.",
        "is_remote": False,
    }]
    jobs = gd_rows(rows)
    assert len(jobs) == 1
    assert jobs[0].source_label == "Glassdoor India"
    assert "India" in jobs[0].location

    html = """
    <li data-test="jobListing">
      <a data-test="job-title" href="/job-listing/ai?jobListingId=555">AI Engineer</a>
      <span data-test="employer-short-name">Gamma Labs</span>
      <div data-test="emp-location">Hyderabad</div>
      <div data-test="descSnippet">Python and agentic AI</div>
    </li>
    """
    parsed = parse_glassdoor_html(html)
    assert len(parsed) == 1
    assert parsed[0].external_id == "555"
    assert parsed[0].company == "Gamma Labs"


def test_instahyre_parsers():
    assert "years=0" in ih_url("Python", {"experience_years": 0})
    api_data = {
        "objects": [{
            "id": 9001,
            "title": "Machine Learning Engineer",
            "employer": {"company_name": "Krutrim"},
            "locations": ["Bengaluru"],
            "skills": ["Python", "PyTorch"],
            "workex_min": 0,
            "workex_max": 2,
            "public_url": "/job-9001-ml-engineer/",
        }],
    }
    jobs = parse_instahyre_api(api_data)
    assert len(jobs) == 1
    assert jobs[0].company == "Krutrim"
    assert jobs[0].experience_text == "0-2 years"
    assert jobs[0].needs_detail is True

    apply_instahyre_detail(jobs[0], {"description": "<p>Build LLMs with PyTorch.</p>", "skills": ["LLM"]})
    assert "LLMs" in jobs[0].description
    assert "LLM" in jobs[0].skills_hint
    assert jobs[0].needs_detail is False

    dom_html = """
    <div class="employer-block">
      <a href="/job-9002-ai-engineer">Sarvam - AI Engineer</a>
      <div class="job-locations">Bengaluru</div>
      <ul class="tags"><li>Python</li><li>LLM</li></ul>
    </div>
    """
    dom_jobs = parse_instahyre_dom(dom_html)
    assert len(dom_jobs) == 1
    assert dom_jobs[0].company == "Sarvam"
    assert dom_jobs[0].title == "AI Engineer"


def test_bayt_and_gulftalent_parsers():
    assert "/en/international/jobs/ai-engineer-jobs/" in bayt_url("AI Engineer")
    bayt_html = """
    <li data-js-job data-job-id="777">
      <h2><a href="/en/uae/jobs/ai-engineer-777/">AI Engineer</a></h2>
      <div class="jb-company">G42</div>
      <div class="jb-loc">Dubai, UAE</div>
      <p class="jb-descr">Work on LLMs and Python.</p>
    </li>
    """
    b_jobs = parse_bayt_search(bayt_html)
    assert len(b_jobs) == 1
    assert b_jobs[0].location == "Dubai, UAE"
    detail_html = '<script type="application/ld+json">{"@type":"JobPosting","description":"<p>Python, PyTorch, LLM.</p>"}</script>'
    apply_bayt_detail(b_jobs[0], detail_html)
    assert "PyTorch" in b_jobs[0].description

    assert "pos_ref=machine+learning+engineer" in gt_url("machine learning engineer")
    gt_html = """
    <table class="table-hover"><tbody>
      <tr class="content-visibility-auto">
        <td><a class="ga-job-impression" href="/uae/jobs/title/ml-engineer-123456">ML Engineer</a>
            <a href="/companies/tii">TII</a></td>
        <td class="col-location">Abu Dhabi, UAE</td>
      </tr>
    </tbody></table>
    """
    g_jobs = parse_gulftalent_search(gt_html)
    assert len(g_jobs) == 1
    assert g_jobs[0].company == "TII"
    assert g_jobs[0].location == "Abu Dhabi, UAE"
    apply_gulftalent_detail(g_jobs[0], detail_html)
    assert "PyTorch" in g_jobs[0].description
    assert job_postings(detail_html)
