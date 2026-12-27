# Job Monitor: Telegram alerts for new AI/ML roles

Checks job boards every 2 hours, scores each **new** listing against your profile (0–100), and sends a
Telegram alert with the direct link when a job scores **≥ 70**. It never applies anywhere; it only notifies you.

| Source | How | Runs on |
|---|---|---|
| Company career pages (Greenhouse, Lever, Ashby, Workday) | Official public JSON APIs | GitHub Actions |
| Adzuna India | Official API (free key) | GitHub Actions |
| LinkedIn (logged-out) | Public guest search endpoint | GitHub Actions |
| Indeed India | `python-jobspy` | GitHub Actions |
| Wellfound | Public role pages + JSON-LD (India + worldwide remote) | GitHub Actions |
| Cutshort.io | Public jobs sitemap + JSON-LD | GitHub Actions |
| RemoteOK | Official public JSON API (worldwide remote) | GitHub Actions |
| Naukri | Real browser (Playwright + Edge) | Your Windows PC |
| Glassdoor India | `python-jobspy` (Playwright fallback) | Your Windows PC |
| Instahyre | Real browser (Playwright + Edge) | Your Windows PC |
| Bayt | Real browser (Playwright + Edge; India + Gulf) | Your Windows PC |
| GulfTalent | Real browser (Playwright + Edge; Gulf) | Your Windows PC |

None of the new boards require creating an account or storing a password. Naukri, Glassdoor, Instahyre,
Bayt, and GulfTalent block datacenter IPs, so they run from your PC (home IP) via Task Scheduler.
Everything else runs on GitHub. The local run downloads GitHub's `jobs.db` first, so a job already
alerted from LinkedIn won't alert again from Naukri or Instahyre.

---

## Quick start on Windows (what you actually do)

1. **`first_run.bat`**: creates `.venv`, installs packages, runs one dry run (no alerts) and writes
   `logs\jobmon.log`.
2. In Telegram: **@BotFather** → `/newbot` → copy the token. Open your new bot and press **Start**.
3. **`go_live.bat`**: opens `.env` in Notepad if the token is missing, then:
   - finds your chat ID, saves it to `.env` and sends a test alert;
   - commits the code as **Rishabh Kothari &lt;251034528+Rishabh-Kothari-tech@users.noreply.github.com&gt;**
     (repo-local git identity, no co-author lines) and pushes to the private repo `Rishabh-Kothari-tech/job-monitor`;
   - sets the Actions secrets with GitHub CLI (offers to install it with winget) and starts the first cloud run;
   - registers the Windows Task Scheduler job for Naukri (every 2 hours).
   Re-run it any time; finished steps are skipped.

Optional: Adzuna key (free, <https://developer.adzuna.com>) → add `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` to `.env`
and to the repo's Actions secrets. Without it Adzuna is simply skipped.

## Manual setup (any OS)

1. **Telegram:** create the bot as above, put `TELEGRAM_BOT_TOKEN` in `.env` (copy `.env.example`), message the
   bot, then `python main.py telegram-chat-id --write` and `python main.py test-telegram`.
2. **GitHub:** push this folder to a private repo; add secrets `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   (and the Adzuna pair) under **Settings → Secrets and variables → Actions**; optional variables
   `JOBMON_THRESHOLD`, `STATE_COMMIT_NAME`, `STATE_COMMIT_EMAIL`. Run the *job-monitor* workflow once by hand.
3. **Local runner:** `pip install -r requirements-local.txt`, then schedule
   `python main.py run --runner local --sync-github-state` every 2 hours (on Windows:
   `scripts\register_task.ps1`). The folder must be a git clone of the repo for `--sync-github-state`.

The workflow runs on `0 */2 * * *` (UTC) and saves `jobs.db` to an orphan `state` branch as one force-pushed
commit. That branch isn't the default branch, so it never affects the repo's contributor list. A private repo
uses roughly 1–2 Actions minutes per run, well inside the free 2,000/month.

---

## How it decides what to alert

**Pipeline per source:** fetch → skip already-seen → (fetch full description only if the title looks
promising) → hard filters → score → store → alert if ≥ threshold.

**Hard filters** (never alerted):
- Title contains an excluded word: Senior, Sr, Staff, Principal, Lead, Sales, BPO, Support, Director, Head,
  Manager, Architect, VP, Intermediate. Whole words, title only.
- Title shows a mid/senior level: III, IV, "Engineer 3", "SDE 4A"… (level II is allowed).
- "4+ years", "minimum 5 years" etc., or a parsed minimum experience of 4+ years (your target is 0–2).
- Location outside India, or "Remote" with no India eligibility.

**Score (0–100)**, weights in `config.yaml`:

| Part | Max | How |
|---|---|---|
| Title | 40 | Tier from `title_tiers`: core AI/ML/LLM/robotics/FDE = 36–40; title naming Python/Rust = 36; general SWE/developer/trainee = 28; anything else = 14 |
| Skills | 35 | Weighted skills in title + description + board tags, saturating at weight 10, **then scaled by the title tier** (×1, ×0.85, ×0.75, ×0.4) so company boilerplate can't lift an unrelated role |
| Experience | 15 | 0–1 yrs or junior/graduate/trainee/intern titles = full; unknown = 9; 3 yrs = 5 |
| Location | 10 | Your cities or Remote-India = 10; other Indian city = 4 |
| Penalty | −15 | Off-target titles (Java, Frontend, UI, QA, Quality Assurance, DevOps, Firmware, …) |

With the default config: "Machine Learning Engineer, Bengaluru, Python + PyTorch + LLM, 0–2 yrs" → 100;
"Python Developer" with ML skills → ~85; plain "Software Engineer" with Python/Django only → ~58 (no alert);
"People Systems Engineer" or "Threat Research Engineer" with AI-heavy company text → ~47 (no alert).

**Tuning:** run `python main.py run --dry-run --show-scores` (or the GitHub "Dry run" option) to see every
new job's breakdown, then adjust `threshold`, weights, skills or excludes in `config.yaml`.

**Dedup:** a job counts as seen if its normalized URL (tracking parameters stripped) **or** its
company + title (ignoring "Pvt Ltd" etc.) was seen in the last 30 days. Same role, new posting a month later →
you hear about it again.

**Seed run:** the first successful run of each source marks its current backlog as seen and sends only the
top 5 matches plus a summary, so you aren't flooded. After that, only genuinely new postings alert.

**Alert cap:** at most 20 alerts per run; extra matches arrive as one summary message.

**Failure alerts:** if a source fails 3 runs in a row you get one ⚠️ message, then a ✅ when it recovers.
One broken source never stops the others.

## Company watchlist

`sources.ats` in `config.yaml`:
- `greenhouse` / `lever` / `ashby`: slugs verified to exist with India roles (Dec 2026).
- `workday`: big product companies (Adobe, Intel verified; NVIDIA, Salesforce unverified).
- `auto`: unverified slugs. Each is tried on Greenhouse → Lever → Ashby; the provider that answers is
  remembered, and slugs that match nothing are retried weekly.

To add a company, find its careers page:
- `boards.greenhouse.io/<slug>` → add to `greenhouse`
- `jobs.lever.co/<slug>` → add to `lever`
- `jobs.ashbyhq.com/<slug>` → add to `ashby`
- `<company>.wdN.myworkdayjobs.com/<site>` → add to `workday`

Unsure which? Put the slug under `auto`. `python main.py check-watchlist` shows what resolves.

## Commands

```
python main.py run --runner github|local|all [--source a,b] [--dry-run] [--show-scores] [--seed]
python main.py test-telegram
python main.py telegram-chat-id
python main.py check-watchlist [--recheck]
python main.py recent --days 3            # best recent matches in the DB
python main.py stats                      # counts + source health
pytest -q                                 # tests (fixtures, no network)
```

## Adding a source

Create `jobmon/sources/<name>.py`:

```python
from ..models import Job
from .base import Source, register

@register
class MyBoard(Source):
    name = "myboard"

    def fetch(self) -> list[Job]:
        data = self.http.get("https://example.com/api/jobs", params={"q": "ml"}, delay=2).json()
        return [Job(source=self.name, title=j["title"], company=j["company"],
                    url=j["url"], location=j["location"], description=j["desc"]) for j in data]
```

Import it in `jobmon/sources/__init__.py`, add a `sources.myboard` block with `enabled: true`, and list it
under a runner. Retries, dedup, scoring, alerts and failure tracking come for free.

## Troubleshooting

- **Naukri "captcha/bot wall"**: set `headless: false` under `sources.naukri` and run once manually. The
  persistent browser profile keeps the cookies, which usually fixes later headless runs.
- **LinkedIn 429**: it rate-limits the guest endpoint now and then. The source stops for that run and tries
  again next time. If it persists, cut `queries` or raise `delay_seconds`.
- **Adzuna 401/429**: check the key, or drop to one query.
- **Indeed empty**: JobSpy follows Indeed's API changes; `pip install -U python-jobspy` and bump the pin.
- **No alerts at all**: run a dry run with `--show-scores`. Most often the threshold is too strict for the
  current market, or a source has a typo in config.

## A note on terms of use

LinkedIn's and Naukri's terms prohibit automated scraping. This tool stays low-volume, never logs in and
never applies, which keeps the risk small, but that's your call. The company-board and Adzuna sources are
official public APIs.
