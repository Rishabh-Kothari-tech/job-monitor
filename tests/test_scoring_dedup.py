from conftest import load_json

from jobmon.dedup import content_key, normalize_url
from jobmon.models import Job
from jobmon.scoring import score_job
from jobmon.sources.ats import parse_greenhouse
from jobmon.sources.naukri import parse_naukri
from jobmon.text import classify_location, parse_experience


def J(title, desc="", loc="Bengaluru, India", exp="", company="Acme", skills=None):
    return Job(source="test", title=title, company=company, url="https://x.com/" + title.replace(" ", "-"),
               location=loc, description=desc, experience_text=exp, skills_hint=skills or [])


def test_url_normalization():
    a = normalize_url("https://in.linkedin.com/jobs/view/ml-engineer-at-foo-4101234567?refId=1&trackingId=2")
    b = normalize_url("https://www.linkedin.com/jobs/view/4101234567/")
    assert a == b
    assert normalize_url("https://in.indeed.com/viewjob?jk=abc&utm_source=x&from=serp") == "https://in.indeed.com/viewjob?jk=abc"
    assert normalize_url("https://boards.greenhouse.io/x/jobs/1?gh_src=abc&utm_source=y") == "https://boards.greenhouse.io/x/jobs/1"


def test_content_key_ignores_company_suffixes():
    assert content_key("Acme AI Pvt Ltd", "ML Engineer") == content_key("acme ai private limited", "ML  engineer!")
    assert content_key("Acme", "ML Engineer") != content_key("Acme", "Java Engineer")


def test_experience_parsing():
    assert parse_experience("0-2 Yrs") == (0.0, 2.0)
    assert parse_experience("3+ years of experience") == (3.0, None)
    assert parse_experience("We hire freshers") == (0.0, 1.0)
    assert parse_experience("minimum 4 years in ML") == (4.0, None)
    assert parse_experience("") == (None, None)


def test_locations(cfg):
    pref = cfg.profile.preferred_locations
    assert classify_location("Bengaluru, Karnataka, India", pref) == "preferred"
    assert classify_location("Gurgaon, Haryana", pref) == "preferred"
    assert classify_location("Chennai, India", pref) == "india"
    assert classify_location("Remote - India", pref) == "remote_india"
    assert classify_location("San Francisco, CA", pref) == "foreign"
    assert classify_location("Remote", pref) == "remote_global"
    assert classify_location("Remote, US", pref) == "foreign"
    assert classify_location("Bengaluru, KA, IN", pref) == "preferred"


def test_strong_ml_role_passes(cfg):
    r = score_job(J("Machine Learning Engineer", "Python, PyTorch, LLM, transformers, deep learning. 0-2 years."), cfg)
    assert r.passed_filters and r.total >= 85, r


def test_naukri_fixture_scores(cfg):
    good, lead = parse_naukri(load_json("naukri.json"))
    rg, rl = score_job(good, cfg), score_job(lead, cfg)
    assert rg.passed_filters and rg.total >= cfg.scoring.threshold
    assert {"python", "pytorch", "agentic ai"} <= set(rg.matched_skills)
    assert rl.rejected  # "Lead" title + 8-12 yrs


def test_excludes(cfg):
    assert score_job(J("Senior ML Engineer", "Python"), cfg).rejected
    assert score_job(J("Sr. AI Engineer", "Python"), cfg).rejected
    assert score_job(J("AI Engineer", "Requires 5+ years of experience"), cfg).rejected
    assert score_job(J("Technical Support Engineer", "Python"), cfg).rejected
    assert score_job(J("ML Engineer", "python", loc="Palo Alto, CA"), cfg).rejected
    # "support" in the description alone must not reject
    assert not score_job(J("ML Engineer", "You will support the team using Python"), cfg).rejected


def test_generic_or_offtarget_titles_score_low(cfg):
    java = score_job(J("Java Developer", "Spring Boot, microservices, some Python scripting"), cfg)
    assert java.total < cfg.scoring.threshold, java
    swe = score_job(J("Software Engineer", "Java, Go, Kubernetes"), cfg)
    assert swe.total < cfg.scoring.threshold, swe


def test_python_swe_with_skills_can_pass(cfg):
    r = score_job(J("Software Engineer - Python", "Python, Rust, machine learning pipelines, PyTorch. 1-3 years."), cfg)
    assert r.passed_filters and r.total >= cfg.scoring.threshold, r


def test_greenhouse_fixture(cfg):
    ml, senior, foreign = parse_greenhouse(load_json("greenhouse.json"), "gleanwork", "Glean")
    assert score_job(ml, cfg).total >= cfg.scoring.threshold
    assert score_job(senior, cfg).rejected
    assert score_job(foreign, cfg).rejected


BOILERPLATE = "We build LLM and generative AI products with Python, PyTorch, machine learning, deep learning, RAG."


def test_boilerplate_does_not_lift_unrelated_titles(cfg):
    # Real false positives from the first live dry run (Dec 2026)
    for title in ["Threat Research Engineer", "Quality Assurance Engineer", "People Systems Engineer",
                  "Cloud & Integration Engineer", "Customer Success Engineer - II", "fraud analytics engineer",
                  "Linux Integration and Automation Engineer"]:
        r = score_job(J(title, BOILERPLATE), cfg)
        assert r.total < cfg.scoring.threshold, (title, r)


def test_level_and_experience_excludes(cfg):
    for title in ["Software Engineer 3 - Enterprise Architecture", "AI Engineer 4A", "Applied Scientist III",
                  "SDE IV (ML Engineering)", "Intermediate Backend Engineer"]:
        assert score_job(J(title, BOILERPLATE), cfg).rejected, title
    assert score_job(J("AI/ML Engineer - Python, MLOps & GenAI | 4+ Years", BOILERPLATE), cfg).rejected
    assert not score_job(J("Machine Learning Engineer II", BOILERPLATE), cfg).rejected


def test_python_swe_without_ml_skills_stays_below(cfg):
    r = score_job(J("Software Engineer", "Python backend APIs, Django, 0-2 years"), cfg)
    assert r.total < cfg.scoring.threshold, r
