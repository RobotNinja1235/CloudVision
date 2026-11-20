<#
.SYNOPSIS
    Run the hourly ServiceNow round by hand, now, against the 5273 (fresh) database.

.DESCRIPTION
    The schedule asks ServiceNow once per table per hourly slot, and it spends the slot's budget when
    the slot starts (HH:06:11 UTC with the present grid). A sync run by hand in the rest of that hour
    finds every table already asked and asks nothing - on purpose: that is the budget. Two commands
    can read outside it, and both are explicit and recorded as unbudgeted (`servicenow_dispatches`,
    context `manual`):

      * `servicenow_sync --once --unbudgeted`  the six mirrored tables, page after page, from the
                                               position each one holds: a real sync, rows written.
      * `activity_children_sync --cycle`       the activities' related tables and the files' list,
                                               as the schedule's children cycle does.

    The feeds (`sys_journal_field`, `sc_item_option_mtom`, `sys_user`, `task_sla`) have no such command:
    they stay on the budget and wait for the next slot.

    What it does NOT do: it never touches the development database (`cloudvision`, shared with the
    second checkout) - the database is the fresh one, named by -Database, and the script refuses the
    development one; it never starts, stops or restarts a component; and it never prints a password.
    Like the components, it passes the 5273 settings as process variables, which win over `.env`.

    The address kept for a table by such a run is the run's, not the round's: the window of the
    knowledge sources popup marks it `manual`, and the next scheduled round replaces it.

    Without -Unbudgeted the command is on the budget, like the schedule: it asks nothing that the
    slot has already asked.

.PARAMETER Unbudgeted
    Read outside the hourly budget (one explicit catch-up). Needed to ask again inside a slot.

.PARAMETER DryRun
    Preview only: the first page of each mirrored table, nothing written, no position moved. The
    children's cycle has no dry run and is skipped.

.PARAMETER SkipChildren
    Run only the mirrored tables.

.PARAMETER Check
    Print what would run and exit. Contacts nothing.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal-sync-now.ps1 -Check

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal-sync-now.ps1 -Unbudgeted
#>
[CmdletBinding()]
param(
    [switch]$Unbudgeted,
    [switch]$DryRun,
    [switch]$SkipChildren,
    [switch]$Check,
    [string]$Database = 'cloudvision_fresh_20261019'
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $RepoRoot 'backend'
$Python = Join-Path $Backend '.venv\Scripts\python.exe'
$InputDir = Join-Path $RepoRoot '.runtime\rehearsal\input-export'
$EnvFile = Join-Path $RepoRoot '.env'

function Get-EnvLine([string]$Name) {
    $line = Get-Content -Path $EnvFile | Where-Object { $_ -match ('^' + [regex]::Escape($Name) + '=') } | Select-Object -First 1
    if (-not $line) { return $null }
    return $line.Substring($Name.Length + 1).Trim()
}

if (-not (Test-Path $Python)) { throw "backend virtualenv not found at $Python" }
if (-not (Test-Path $EnvFile)) { throw ".env not found at $EnvFile (needed to derive host, user and password)." }

# The development database is never the target: it is shared with the second checkout, and a manual
# sync into it would race that checkout's own scheduler for the same budget.
$devDatabase = Get-EnvLine 'POSTGRES_DB'
if (-not $devDatabase) { $devDatabase = 'cloudvision' }
if ($Database -ieq $devDatabase) {
    throw "refusing: '$Database' is the development database. This script runs against the fresh one."
}

$dsn = Get-EnvLine 'DATABASE_URL'
if (-not $dsn) { throw 'DATABASE_URL is not set in .env (needed only to derive host, user and password).' }
$rehearsalDsn = $dsn -replace '/[^/?]+(\?.*)?$', ("/$Database" + '$1')

$instance = Get-EnvLine 'SERVICENOW_URL'
$instanceHost = if ($instance) { ([uri]($(if ($instance -match '://') { $instance } else { "https://$instance" }))).Host } else { '(not configured)' }

$mode = if ($DryRun) { 'dry run (nothing written, no position moved)' }
        elseif ($Unbudgeted) { 'unbudgeted (outside the hourly budget, recorded as manual)' }
        else { 'on the hourly budget (asks nothing the slot has already asked)' }

$steps = @()
$mirror = @('-m', 'app.jobs.servicenow_sync', '--once')
if ($DryRun) { $mirror += '--dry-run' } elseif ($Unbudgeted) { $mirror += '--unbudgeted' }
$steps += [pscustomobject]@{ Name = 'mirrored tables'; Arguments = $mirror }
if (-not $SkipChildren -and -not $DryRun) {
    $steps += [pscustomobject]@{ Name = "activities' related tables and files"; Arguments = @('-m', 'app.jobs.activity_children_sync', '--cycle') }
}

Write-Host ''
Write-Host 'ServiceNow round, by hand' -ForegroundColor Cyan
Write-Host "  database : $Database (the development database is never used)"
Write-Host "  instance : $instanceHost (GET only)"
Write-Host "  mode     : $mode"
foreach ($step in $steps) { Write-Host ("  runs     : python {0}   [{1}]" -f ($step.Arguments -join ' '), $step.Name) }
Write-Host '  not run  : the feeds (journal, request answers, users, SLAs) - no command reads those outside the budget'
Write-Host ''

if ($Check) { Write-Host 'Check only: nothing was run.' -ForegroundColor DarkGray; exit 0 }

$set = @{
    DATABASE_URL                     = $rehearsalDsn
    SERVICENOW_HANDOFF_REQUIRED      = 'true'
    SERVICENOW_SYNC_RUN_ON_START     = 'false'
    SERVICENOW_SYNC_REQUIRES_BROWSER = 'false'
    WHATSAPP_EXPORT_DIR              = $InputDir
}
$saved = @{}
foreach ($key in $set.Keys) { $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process'); [Environment]::SetEnvironmentVariable($key, $set[$key], 'Process') }
$failed = @()
Push-Location $Backend
try {
    # Native output goes straight to the console; stderr lines are not errors here.
    $ErrorActionPreference = 'Continue'
    foreach ($step in $steps) {
        Write-Host ("--- {0} ---" -f $step.Name) -ForegroundColor Cyan
        & $Python @($step.Arguments)
        $code = $LASTEXITCODE
        if ($code -ne 0) { $failed += ("{0} (exit {1})" -f $step.Name, $code) }
        Write-Host ''
    }
}
finally {
    Pop-Location
    foreach ($key in $set.Keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process') }
}

if ($failed.Count -gt 0) {
    Write-Host ('Did not finish cleanly: ' + ($failed -join '; ')) -ForegroundColor Red
    exit 1
}
Write-Host 'Done. Open the ServiceNow queries window and press refresh.' -ForegroundColor Green
exit 0
