<#
.SYNOPSIS
    Stop the dev stack's scheduler - the one process that reads ServiceNow for the dev database - and
    save how to bring it back.

.DESCRIPTION
    The ServiceNow instance has ONE hourly budget per table, however many databases ask it. While a
    fresh-start rehearsal reads the same instance for its own new database, the dev scheduler must not
    read it as well, or the two together make two requests per table per hour.

    This stops only the scheduler recorded in .runtime\scheduler.pid, after checking that the recorded
    process is still the process that was recorded (a PID can be reused). The dev API and frontend keep
    running; they do not read ServiceNow. Nothing is deleted, no database is touched. The scheduler's
    command line, start time and the pid record are written to
    .runtime\rehearsal\dev_scheduler_before.json so the previous state can be restored.

    To restore after the rehearsal: .\start-cloudvision.cmd -Restart  (this also applies pending
    migrations and starts the scheduler again from the positions kept in the dev database).

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal-pause-dev-reader.ps1 -DryRun
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal-pause-dev-reader.ps1
#>
[CmdletBinding()]
param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$pidFile = Join-Path $repo '.runtime\scheduler.pid'
if (-not (Test-Path $pidFile)) { throw "no recorded scheduler ($pidFile); nothing to stop." }
$record = Get-Content -Raw -Path $pidFile | ConvertFrom-Json
$launcher = [int]$record.ProcessId
$proc = Get-CimInstance Win32_Process -Filter "ProcessId=$launcher" -ErrorAction SilentlyContinue
if ($null -eq $proc) { Write-Host "the recorded scheduler (pid $launcher) is not running: nothing to stop."; exit 0 }
if ($proc.CommandLine -notlike '*app.jobs.cloudvision_scheduler*') { throw "pid $launcher is no longer the recorded scheduler; nothing was stopped." }

$children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$launcher" | ForEach-Object { [pscustomobject]@{ ProcessId = $_.ProcessId; CommandLine = $_.CommandLine } })
Write-Host "recorded dev scheduler: pid $launcher, children: $((($children | ForEach-Object { $_.ProcessId }) -join ', '))"
Write-Host "started (UTC): $($proc.CreationDate.ToUniversalTime().ToString('o'))"
if ($DryRun) { Write-Host 'dry run: nothing was stopped.'; exit 0 }

$before = [ordered]@{
    stoppedAtUtc     = (Get-Date).ToUniversalTime().ToString('o')
    reason           = 'fresh-start rehearsal: one reader per physical instance (handoff)'
    launcherPid      = $launcher
    launcherStartUtc = $proc.CreationDate.ToUniversalTime().ToString('o')
    commandLine      = $proc.CommandLine
    children         = $children
    schedulerPidFile = $record
    restore          = '.\start-cloudvision.cmd -Restart'
}
$dir = Join-Path $repo '.runtime\rehearsal'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
[System.IO.File]::WriteAllText((Join-Path $dir 'dev_scheduler_before.json'), ($before | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))

& taskkill.exe /PID $launcher /T /F | Out-Null
Start-Sleep -Seconds 2

$left = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*app.jobs.cloudvision_scheduler*' -and $_.CommandLine -notlike '*rehearsal*' })
Write-Host ''
Write-Host "stoppedAtUtc: $($before.stoppedAtUtc)"
Write-Host "scheduler pid $launcher still running: $([bool](Get-Process -Id $launcher -ErrorAction SilentlyContinue))"
Write-Host "other scheduler processes still running: $($left.Count)"
try {
    $health = (Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 10).Content
    Write-Host "dev API still serving: $health"
} catch { Write-Host 'dev API not answering on 8000 (it was not touched by this script).' }
