from conftest import load_json, load_text

from jobmon.sources.adzuna import parse_adzuna
from jobmon.sources.ats import parse_ashby, parse_greenhouse, parse_lever, parse_workday, workday_parts
from jobmon.sources.indeed import rows_to_jobs
from jobmon.sources.linkedin import parse_detail, parse_search
from jobmon.sources.naukri import build_search_url, parse_naukri


def test_greenhouse():
    jobs = parse_greenhouse(load_json("greenhouse.json"), "gleanwork", "Glean")
    assert len(jobs) == 3
    j = jobs[0]
    assert j.company == "Glean" and j.location == "Bangalore, India"
    assert "PyTorch" in j.description and "<p>" not in j.description


def test_lever_marks_india():
    jobs = parse_lever(load_json("lever.json"), "meesho")
    assert jobs[0].title == "AI Engineer - Agentic Systems"
    assert "PyTorch" in jobs[0].description and "1-3 years" in jobs[0].description
    assert jobs[0].company == "Meesho"


def test_ashby():
    j = parse_ashby(load_json("ashby.json"), "sarvam", "Sarvam AI")[0]
    assert "Remote - India" in j.location and j.url.endswith("/x")


def test_adzuna():
    j = parse_adzuna(load_json("adzuna.json"))[0]
    assert j.title == "Machine Learning Engineer"
    assert "India" in j.location


def test_naukri():
    jobs = parse_naukri(load_json("naukri.json"))
    j = jobs[0]
    assert j.url.startswith("https://www.naukri.com/job-listings-")
    assert j.experience_text == "0-2 Yrs" and "PyTorch" in j.skills_hint
    assert j.location == "Bengaluru, India"


def test_naukri_url():
    url = build_search_url("machine learning engineer", {"job_age_days": 3, "experience_years": 1, "locations": "pune"})
    assert url.startswith("https://www.naukri.com/machine-learning-engineer-jobs?")
    assert "jobAge=3" in url and "experience=1" in url


def test_linkedin_search_and_detail():
    jobs = parse_search(load_text("linkedin_search.html"))
    assert [j.external_id for j in jobs] == ["4101234567", "4109999999"]
    assert jobs[0].title == "Machine Learning Engineer" and jobs[0].company == "Foo Robotics"
    assert jobs[0].url == "https://www.linkedin.com/jobs/view/4101234567"
    desc, crit = parse_detail(load_text("linkedin_detail.html"))
    assert "PyTorch" in desc and crit["Seniority level"] == "Entry level"


def test_workday():
    assert workday_parts("https://adobe.wd5.myworkdayjobs.com/en-US/external_experienced") == (
        "adobe.wd5.myworkdayjobs.com", "adobe", "external_experienced")
    jobs = parse_workday(load_json("workday.json"), "https://intel.wd1.myworkdayjobs.com/External", "Intel")
    assert jobs[0].url == "https://intel.wd1.myworkdayjobs.com/External/job/Bangalore/Machine-Learning-Engineer_R123"
    assert jobs[0].posted_at is not None


def test_indeed_rows():
    rows = [{"id": "in-1", "title": "AI Engineer", "company": "X", "job_url": "https://in.indeed.com/viewjob?jk=abc",
             "job_url_direct": None, "location": {"city": "Pune", "state": "MH", "country": "INDIA"},
             "description": "Python **LLM**", "date_posted": None, "is_remote": False, "experience_range": float("nan")}]
    j = rows_to_jobs(rows)[0]
    assert j.url.endswith("jk=abc") and "Pune" in j.location and j.experience_text == ""
