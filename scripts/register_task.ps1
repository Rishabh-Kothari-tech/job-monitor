# Registers a Windows Task Scheduler job that runs the local (Naukri) monitor every N hours.
#   powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1            # every 2 hours
#   powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -EveryHours 3
# Remove it later with:  Unregister-ScheduledTask -TaskName "JobMonitor-Naukri" -Confirm:$false
param(
    [int]$EveryHours = 2,
    [string]$TaskName = "JobMonitor-Naukri"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Script = Join-Path $Root "scripts\run_local.ps1"

$Action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Script`"" `
    -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
    -RepetitionInterval (New-TimeSpan -Hours $EveryHours) -RepetitionDuration (New-TimeSpan -Days 3650)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
    -Description "Checks Naukri for new matching jobs and sends Telegram alerts" -Force | Out-Null

Write-Host "Registered '$TaskName': first run in 2 minutes, then every $EveryHours hour(s)." -ForegroundColor Green
Write-Host "Runs only while you're logged in; missed runs (PC asleep) start when it wakes."
