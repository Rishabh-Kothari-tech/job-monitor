# Go live: connect Telegram, push the code to your private GitHub repo (as you), set the
# Actions secrets, and schedule the local Naukri run. Safe to run again; finished steps are skipped.
# Start it by double-clicking go_live.bat.

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Py      = Join-Path $Root ".venv\Scripts\python.exe"
$Owner   = "Rishabh-Kothari-tech"
$RepoName = "job-monitor"
$RepoUrl = "https://github.com/$Owner/$RepoName.git"
$GitName = "Rishabh Kothari"
$GitMail = "251034528+Rishabh-Kothari-tech@users.noreply.github.com"   # your GitHub no-reply address
$env:PYTHONIOENCODING = "utf-8"

function Step($text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }
function Stop-Here($msg) { Write-Host "`n$msg" -ForegroundColor Yellow; Read-Host "Press Enter to close"; exit 1 }

if (-not (Test-Path $Py)) { Stop-Here "Run first_run.bat once first (it creates the Python environment)." }
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }

# ── 1. Telegram ──────────────────────────────────────────────────────────────
Step "1/5  Telegram"
$TokenRx = "^\s*TELEGRAM_BOT_TOKEN\s*=\s*(\d{6,12}:[A-Za-z0-9_-]{30,})\s*$"

function Get-Token($path) {
    if (-not (Test-Path $path)) { return $null }
    foreach ($l in Get-Content $path) { if ($l -match $TokenRx) { return $Matches[1] } }
    return $null
}
function Set-Token($token) {
    $lines = @(Get-Content ".env")
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*TELEGRAM_BOT_TOKEN\s*=") { $lines[$i] = "TELEGRAM_BOT_TOKEN=$token"; $found = $true }
    }
    if (-not $found) { $lines += "TELEGRAM_BOT_TOKEN=$token" }
    Set-Content -Path ".env" -Value $lines -Encoding ASCII
}

$token = Get-Token ".env"
if (-not $token) {
    # A token pasted into a copy of the example file (e.g. ".env.example.txt") - move it into .env
    foreach ($stray in @(".env.txt", ".env.example.txt", ".env.example")) {
        $t = Get-Token $stray
        if ($t -and $t -notmatch "AAExampleToken") {
            $token = $t
            Set-Token $token
            if ($stray -eq ".env.example") {   # keep the committed example free of real tokens
                (Get-Content $stray) -replace "^\s*TELEGRAM_BOT_TOKEN\s*=.*$", "TELEGRAM_BOT_TOKEN=123456789:AAExampleTokenFromBotFather" |
                    Set-Content $stray -Encoding ASCII
            } else { Remove-Item $stray -Force }
            Write-Host "  Moved your token from $stray into .env (and removed the copy)." -ForegroundColor Green
            break
        }
    }
}
while (-not $token) {
    Write-Host "  Paste your bot token from @BotFather (right-click or Ctrl+V), then press Enter." -ForegroundColor Yellow
    Write-Host "  It looks like 7123456789:AAH4k...  (digits, a colon, then letters)"
    $t = (Read-Host "  Token").Trim()
    if ($t -match "^\d{6,12}:[A-Za-z0-9_-]{30,}$") { $token = $t; Set-Token $token; Write-Host "  Saved to .env" -ForegroundColor Green }
    elseif ($t -eq "") { Stop-Here "No token entered." }
    else { Write-Host "  That doesn't look like a bot token - try again." -ForegroundColor Red }
}
& $Py main.py telegram-chat-id --write
if ($LASTEXITCODE -ne 0) {
    Stop-Here "In Telegram, open your new bot, press Start (or send 'hi'), then double-click go_live.bat again."
}
& $Py main.py test-telegram
if ($LASTEXITCODE -ne 0) { Stop-Here "The test alert didn't go through. Check the token in .env and try again." }

# ── 2. Commit (authored by you only) ────────────────────────────────────────
Step "2/5  Commit"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Stop-Here "Git isn't installed. Install it from https://git-scm.com/download/win and run go_live.bat again."
}
if (-not (Test-Path ".git")) { git init -q -b main }
git config user.name  "$GitName"
git config user.email "$GitMail"
git add -A
# Safety net: never commit anything that looks like a Telegram bot token.
$leaks = git diff --cached --name-only | Where-Object { (Test-Path $_) -and (Select-String -Path $_ -Pattern "\d{6,12}:[A-Za-z0-9_-]{30,}" -Quiet) }
if ($leaks) {
    git reset -q
    Stop-Here ("These files contain something that looks like a bot token and must not go to GitHub: " +
               ($leaks -join ", ") + ". Remove the token from them (it belongs only in .env) and run go_live.bat again.")
}
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { git commit -q -m "Job monitor: Telegram alerts for new AI/ML roles" }
git branch -M main
if (-not ((git remote) -contains "origin")) { git remote add origin $RepoUrl }
git log --format="  commit %h by %an <%ae>" -n 3

# ── 3. Push ──────────────────────────────────────────────────────────────────
Step "3/5  Push to github.com/$Owner/$RepoName  (a GitHub sign-in window may open once)"
git push -u origin main
if ($LASTEXITCODE -ne 0) {
    Stop-Here ("Push failed. If it mentions 'workflow' scope, your saved GitHub login is an old token: " +
               "remove 'git:https://github.com' in Windows Credential Manager and run go_live.bat again.")
}

# ── 4. GitHub Actions secrets ────────────────────────────────────────────────
Step "4/5  GitHub Actions secrets"
$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
    $ans = Read-Host "GitHub CLI (gh) sets the secrets for you. Install it now with winget? (y/n)"
    if ($ans -match "^[yY]") {
        winget install --id GitHub.cli -e --accept-source-agreements --accept-package-agreements
        $env:Path += ";$env:ProgramFiles\GitHub CLI"
        $gh = Get-Command gh -ErrorAction SilentlyContinue
    }
}
$secretsDone = $false
if ($gh) {
    gh auth status -h github.com 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { gh auth login -h github.com --web --git-protocol https -s workflow }
    # Copy only the filled-in keys to a temp dotenv file for gh, then delete it.
    $tmp = Join-Path $env:TEMP ("jobmon-secrets-" + [guid]::NewGuid().ToString() + ".env")
    $keep = Get-Content ".env" | Where-Object { $_ -match "^\s*(TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID|ADZUNA_APP_ID|ADZUNA_APP_KEY)=\S+" }
    $count = @($keep).Count
    Set-Content -Path $tmp -Value $keep -Encoding ASCII
    gh secret set -f $tmp --repo "$Owner/$RepoName"
    $setOk = ($LASTEXITCODE -eq 0)
    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    if (-not $setOk) { $count = 0 }
    gh variable set STATE_COMMIT_EMAIL --body "$GitMail" --repo "$Owner/$RepoName" | Out-Null
    Write-Host "  $count secrets set."
    if ($count -ge 2) {
        $secretsDone = $true
        foreach ($try in 1..4) {          # GitHub needs a few seconds to register a just-pushed workflow
            gh workflow run job_monitor.yml --repo "$Owner/$RepoName" 2>$null
            if ($LASTEXITCODE -eq 0) { Write-Host "  First GitHub run started: https://github.com/$Owner/$RepoName/actions"; break }
            Start-Sleep -Seconds 5
        }
    }
}
if (-not $secretsDone) {
    $chat = (Select-String -Path ".env" -Pattern "^TELEGRAM_CHAT_ID=(.+)$").Matches[0].Groups[1].Value
    Write-Host ("  Add two secrets on the page that just opened (New repository secret):`n" +
                "    TELEGRAM_BOT_TOKEN = the token in your .env file`n" +
                "    TELEGRAM_CHAT_ID   = $chat") -ForegroundColor Yellow
    Start-Process "https://github.com/$Owner/$RepoName/settings/secrets/actions"
}

# ── 5. Windows Task Scheduler (Naukri) ───────────────────────────────────────
Step "5/5  Schedule the local Naukri run"
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\register_task.ps1")

Write-Host "`nAll set. GitHub checks the other boards every 2 hours; this PC checks Naukri every 2 hours." -ForegroundColor Green
Write-Host "Each source's first run sends its top 5 matches plus a summary; after that, only new postings."
Read-Host "Press Enter to close"
