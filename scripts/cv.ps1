<#
.SYNOPSIS
    One entry for the daily commands of CloudVision. No environment to type: it uses the one that ran last.

.DESCRIPTION
    Run it through cv.cmd at the repository root:

        cv status              where things stand (environment, database, processes, last runs)
        cv start               start everything (containers, migrations, API, page, scheduler)
        cv restart             replace the running API, page and scheduler (after a code change)
        cv stop                stop the host processes (the containers stay)
        cv doctor              the doctor, against this environment's database
        cv first-sync          the first sync of the whole system, step by step, on the present database
        cv first-sync -DryRun  only the count of every ServiceNow table (writes nothing)
        cv fresh -Yes          back the database up, delete it, build it again, run the first sync, start
        cv sync-now            the hourly ServiceNow round by hand, now, outside the hourly budget
        cv psql ["SQL"]        psql on this environment's database (a statement, or a prompt)
        cv run <job> [args]    python -m app.jobs.<job> [args] on this environment's database
        cv env                 which environment and database the commands above use
        cv use 5273|5173       choose the environment (remembered, like start-cloudvision.cmd)

    The environment is the one start-cloudvision.cmd remembers (.runtime\last-environment.txt). 5273 is
    the fresh-database environment (its own database, API 8100, page 5273); 5173 is the development one
    (the database of .env, shared with the second checkout). Every job below gets the settings of its
    environment as process variables, so none of them can reach the other environment's database by
    accident - the thing that went wrong when these were typed by hand.

    `fresh` and `first-sync` only ever READ ServiceNow (every request is a GET). `fresh` deletes a
    database, so it asks for -Yes, takes a backup first, and refuses the development database.

.EXAMPLE
    cv fresh -Yes
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Command = 'help',
    [switch]$Yes,
    [switch]$DryRun,
    [switch]$NoStart,
    [switch]$SkipIndex,
    [string]$Environment = '',
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest = @()
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $RepoRoot 'backend'
$Python = Join-Path $Backend '.venv\Scripts\python.exe'
$Runtime = Join-Path $RepoRoot '.runtime'
$EnvFile = Join-Path $RepoRoot '.env'
$LastEnvironmentFile = Join-Path $Runtime 'last-environment.txt'
$BackupDir = Join-Path $Runtime 'backups'
$InputDir = Join-Path $Runtime 'rehearsal\input-export'
$Container = 'cloudvision-db'
$DbUser = 'cloudvision'
# The 5273 database: the same name scripts\rehearsal.ps1 uses by default.
$FreshDatabase = 'cloudvision_fresh_20261019'

function Write-Head([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host "  $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host "  $Text" -ForegroundColor Yellow }
function Write-Bad([string]$Text) { Write-Host "  $Text" -ForegroundColor Red }

function Get-EnvLine([string]$Name) {
    if (-not (Test-Path $EnvFile)) { return $null }
    $line = Get-Content -Path $EnvFile | Where-Object { $_ -match ('^' + [regex]::Escape($Name) + '=') } | Select-Object -First 1
    if (-not $line) { return $null }
    return $line.Substring($Name.Length + 1).Trim()
}

function Resolve-Environment {
    $name = $Environment
    if (-not $name -and (Test-Path $LastEnvironmentFile)) { $name = (Get-Content -Raw -Path $LastEnvironmentFile).Trim() }
    if (-not $name) { $name = '5173' }
    switch ($name.ToLower()) {
        '5173' { return '5173' }
        'dev' { return '5173' }
        '5273' { return '5273' }
        'new' { return '5273' }
        'rehearsal' { return '5273' }
        'fresh' { return '5273' }
        default { throw "unknown environment '$name': use 5173 or 5273" }
    }
}

$Active = Resolve-Environment

function Get-Settings {
    # What this environment's jobs run with. 5173 runs on .env as it is; 5273 replaces the database
    # name and a few switches (the same as scripts\rehearsal.ps1 gives its components).
    if ($Active -eq '5273') {
        $line = Get-EnvLine 'DATABASE_URL'
        if (-not $line) { throw 'DATABASE_URL is not set in .env (needed only to derive host, user and password).' }
        $dsn = $line -replace '/[^/?]+(\?.*)?$', ("/$FreshDatabase" + '$1')
        return @{
            Environment = '5273'; Database = $FreshDatabase; ApiPort = 8100; FrontendPort = 5273
            Variables   = @{
                DATABASE_URL                     = $dsn
                FRONTEND_ORIGIN                  = 'http://127.0.0.1:5273,http://localhost:5273'
                SERVICENOW_HANDOFF_REQUIRED      = 'true'
                SERVICENOW_SYNC_RUN_ON_START     = 'false'
                SERVICENOW_SYNC_REQUIRES_BROWSER = 'false'
                WHATSAPP_EXPORT_DIR              = $InputDir
                PYTHONUTF8                       = '1'
            }
        }
    }
    $db = Get-EnvLine 'POSTGRES_DB'
    if (-not $db) { $db = 'cloudvision' }
    return @{ Environment = '5173'; Database = $db; ApiPort = 8000; FrontendPort = 5173; Variables = @{ PYTHONUTF8 = '1' } }
}

$Settings = Get-Settings

function Invoke-Backend([string[]]$Arguments) {
    # python <arguments> in backend\, with this environment's variables; returns the exit code.
    if (-not (Test-Path $Python)) { throw "backend virtualenv not found at $Python" }
    $saved = @{}
    foreach ($key in $Settings.Variables.Keys) {
        $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $Settings.Variables[$key], 'Process')
    }
    Push-Location $Backend
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'   # native stderr lines are not errors here
        # Out-Host: the output shows on the screen and is not part of what the function returns.
        & $Python @Arguments | Out-Host
        $code = $LASTEXITCODE
        return $code
    }
    finally {
        $ErrorActionPreference = $previous
        Pop-Location
        foreach ($key in $saved.Keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process') }
    }
}

function Invoke-Psql([string]$Database, [string]$Sql, [switch]$Plain) {
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        if ($Plain) { return (& docker exec $Container psql -X -U $DbUser -d $Database -At -F '|' -c $Sql) }
        & docker exec $Container psql -X -U $DbUser -d $Database -c $Sql | Out-Host
        $code = $LASTEXITCODE
        return $code
    }
    finally { $ErrorActionPreference = $previous }
}

function Test-Docker {
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $state = (& docker inspect --format '{{.State.Health.Status}}' $Container 2>$null)
        return ($LASTEXITCODE -eq 0 -and $state -eq 'healthy')
    }
    finally { $ErrorActionPreference = $previous }
}

function Test-DatabaseExists([string]$Database) {
    $found = Invoke-Psql 'postgres' "SELECT 1 FROM pg_database WHERE datname = '$Database'" -Plain
    return ($found -join '').Trim() -eq '1'
}

function Show-Environment {
    Write-Host ("  environment : {0}  ({1})" -f $Settings.Environment, $(if ($Settings.Environment -eq '5273') { 'fresh database' } else { 'development' }))
    Write-Host ("  database    : {0}" -f $Settings.Database)
    Write-Host ("  API / page  : http://127.0.0.1:{0}  /  http://localhost:{1}" -f $Settings.ApiPort, $Settings.FrontendPort)
}

# --- commands -------------------------------------------------------------------------------------------

function Show-Help {
    Get-Help $PSCommandPath -Detailed | Out-String | Write-Host
}

function Invoke-Status {
    Write-Head 'CloudVision'
    Show-Environment
    if (-not (Test-Docker)) { Write-Bad "the database container ($Container) is not running or not healthy: cv start"; return 1 }
    if (-not (Test-DatabaseExists $Settings.Database)) { Write-Bad "the database $($Settings.Database) does not exist: cv fresh -Yes builds it"; return 1 }
    Write-Ok 'database container healthy'
    $revision = (Invoke-Psql $Settings.Database 'SELECT version_num FROM alembic_version' -Plain) -join ''
    Write-Host "  migrations  : $revision"
    $counts = Invoke-Psql $Settings.Database ("SELECT 'incident', count(*) FROM incident UNION ALL SELECT 'problem', count(*) FROM problem UNION ALL " +
        "SELECT 'change_request', count(*) FROM change_request UNION ALL SELECT 'sc_req_item', count(*) FROM sc_req_item UNION ALL " +
        "SELECT 'incident_sla_responses', count(*) FROM incident_sla_responses UNION ALL SELECT 'search_documents', count(*) FROM search_documents") -Plain
    Write-Host '  rows        : ' -NoNewline
    Write-Host (($counts | ForEach-Object { ($_ -replace '\|', ' ') }) -join ', ')
    $general = Invoke-Psql $Settings.Database "SELECT status || ', window ' || to_char(window_from, 'YYYY-MM-DD') || ' .. ' || to_char(anchor_at, 'YYYY-MM-DD HH24:MI') || ' UTC, hourly sync from ' || coalesce(to_char(handover_at, 'YYYY-MM-DD HH24:MI'), '-') FROM servicenow_general_syncs ORDER BY id DESC LIMIT 1" -Plain
    if ($general) { Write-Host "  first sync  : $general" } else { Write-Warn 'first sync  : not run (cv first-sync)' }
    $failed = (Invoke-Psql $Settings.Database "SELECT count(*) FROM sync_runs WHERE status = 'failed' AND started_at > now() - interval '24 hours'" -Plain) -join ''
    $last = (Invoke-Psql $Settings.Database "SELECT to_char(max(started_at), 'YYYY-MM-DD HH24:MI:SS') FROM sync_runs" -Plain) -join ''
    Write-Host "  sync runs   : last $last UTC, failed in the last 24 h: $failed"
    $named = Get-EnvLine 'FIRST_RESPONSE_SLA_SYS_IDS'
    $count = 0
    if ($named) { $count = @($named -split ',' | Where-Object { $_.Trim() }).Count }
    if ($count -gt 0) { Write-Host "  first answer: read from the SLAs ($count definitions named in .env)" }
    else { Write-Host '  first answer: read from the journal (no SLA ids named in .env)' }
    if ($Settings.Environment -eq '5273') {
        Write-Head 'processes'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'rehearsal.ps1') -Action Status | Out-Host
    }
    return 0
}

function Invoke-Start([switch]$Replace) {
    $arguments = @($Settings.Environment)
    if ($Replace) { $arguments += '-Restart' }
    & (Join-Path $RepoRoot 'start-cloudvision.cmd') @arguments | Out-Host
    $code = $LASTEXITCODE
    return $code
}

function Invoke-Stop {
    if ($Settings.Environment -eq '5273') {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'rehearsal.ps1') -Action Stop | Out-Host
        $code = $LASTEXITCODE
        return $code
    }
    & (Join-Path $RepoRoot 'stop-cloudvision.cmd') -KeepContainers | Out-Host
    $code = $LASTEXITCODE
    return $code
}

function Invoke-Doctor {
    Write-Head 'doctor'
    return (Invoke-Backend @('-m', 'app.jobs.cloudvision_doctor', '--ports', "$($Settings.ApiPort)", "$($Settings.FrontendPort)"))
}

function Invoke-Step([string]$Title, [string[]]$Arguments, [int[]]$AlsoFine = @()) {
    Write-Head $Title
    $started = Get-Date
    $code = Invoke-Backend $Arguments
    $seconds = [int]((Get-Date) - $started).TotalSeconds
    if ($code -eq 0 -or ($AlsoFine -contains $code)) { Write-Ok ("done in {0} s" -f $seconds); return $true }
    Write-Bad ("FAILED (exit {0}) after {1} s" -f $code, $seconds)
    return $false
}

function Invoke-FirstSync {
    # The first sync of the whole system on the database as it is. Safe to run again: every step goes on
    # where it stopped or does nothing.
    if ($DryRun) {
        Write-Head 'first sync: the count of each table (nothing is written)'
        return (Invoke-Backend @('-m', 'app.jobs.servicenow_general_sync', '--dry-run'))
    }
    $failed = @()
    if (-not (Invoke-Step 'the mapping of the activities'' related tables' @('-m', 'app.jobs.activity_children_sync', '--discover', '--accept'))) { $failed += 'activity mapping' }
    # The general sync goes on where it stopped when it is run again, so one more pass is the retry.
    $ok = Invoke-Step 'the general sync: the last twelve months of every table' @('-m', 'app.jobs.servicenow_general_sync', '--confirm') -AlsoFine @(3)
    if (-not $ok) { $ok = Invoke-Step 'the general sync, again (it goes on where it stopped)' @('-m', 'app.jobs.servicenow_general_sync', '--confirm') -AlsoFine @(3) }
    if (-not $ok) { $failed += 'general sync' }
    if (-not (Invoke-Step 'the derived facts (names, SLAs, the nature of problems and of activities)' @('-m', 'app.jobs.refresh_record_facts'))) { $failed += 'derived facts' }
    if (Test-Path (Join-Path $InputDir '_chat.txt')) {
        if (-not (Invoke-Step 'the WhatsApp export' @('-m', 'app.jobs.ingest_whatsapp_export', '--confirm') -AlsoFine @(3))) { $failed += 'whatsapp' }
    }
    if (Get-EnvLine 'GRAFANA_URL') {
        if (-not (Invoke-Step 'the data-center links (Grafana), one read' @('-m', 'app.jobs.sync_grafana_dci', '--confirm') -AlsoFine @(2))) { $failed += 'grafana' }
    }
    if (-not $SkipIndex) {
        if (-not (Invoke-Step 'the search index' @('-m', 'app.jobs.build_search_index', '--confirm'))) { $failed += 'search index' }
    }
    if ($failed.Count -gt 0) { Write-Bad ('first sync did not finish cleanly: ' + ($failed -join ', ') + ' - run cv first-sync again'); return 1 }
    Write-Ok 'the first sync is complete'
    return 0
}

function Invoke-Fresh {
    if ($Settings.Environment -ne '5273') {
        Write-Bad "fresh rebuilds the 5273 database only. The development database ($($Settings.Database)) is shared with the second checkout and is never deleted by this command."
        return 1
    }
    $database = $Settings.Database
    Write-Head 'cv fresh'
    Show-Environment
    Write-Host '  plan        : back the database up, stop 5273, delete the database, build it from empty (all migrations),'
    Write-Host '                declare the ServiceNow handoff again, run the first sync, start everything, run the doctor'
    if (-not $Yes) {
        Write-Warn "nothing was done. This DELETES the database '$database' (after a backup): run   cv fresh -Yes"
        return 2
    }
    if (-not (Test-Docker)) { Write-Bad "the database container ($Container) is not healthy: run  cv start  first"; return 1 }

    # 1. backup + the handoff row (the right to ask ServiceNow lives in the database)
    New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $dump = Join-Path $BackupDir "$database-$stamp.dump"
    $handoff = $null
    if (Test-DatabaseExists $database) {
        Write-Head 'backup'
        & docker exec $Container pg_dump -U $DbUser -Fc -f "/tmp/cv-$stamp.dump" $database | Out-Host
        if ($LASTEXITCODE -ne 0) { Write-Bad 'pg_dump failed: nothing was deleted'; return 1 }
        & docker cp "${Container}:/tmp/cv-$stamp.dump" $dump | Out-Host
        if ($LASTEXITCODE -ne 0) { Write-Bad 'docker cp failed: nothing was deleted'; return 1 }
        & docker exec $Container pg_restore -l "/tmp/cv-$stamp.dump" | Out-Null
        if ($LASTEXITCODE -ne 0) { Write-Bad 'the backup does not read back: nothing was deleted'; return 1 }
        & docker exec $Container rm -f "/tmp/cv-$stamp.dump" | Out-Null
        Write-Ok ("backup: {0} ({1:N1} MB)" -f $dump, ((Get-Item $dump).Length / 1MB))
        $json = (Invoke-Psql $database 'SELECT row_to_json(h) FROM servicenow_handoff h ORDER BY id LIMIT 1' -Plain) -join ''
        if ($json) {
            $handoff = $json | ConvertFrom-Json
            [IO.File]::WriteAllText((Join-Path $BackupDir "$database-$stamp.handoff.json"), $json, (New-Object System.Text.UTF8Encoding($false)))
            Write-Ok 'the handoff declaration is saved'
        }
    }
    else { Write-Warn "the database $database does not exist: nothing to back up" }

    # 2. stop, delete, create, migrate
    Write-Head 'stopping 5273'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'rehearsal.ps1') -Action Stop | Out-Host
    Write-Head 'deleting and building the database'
    $code = Invoke-Psql 'postgres' "DROP DATABASE IF EXISTS $database WITH (FORCE)"
    if ($code -ne 0) { Write-Bad 'DROP DATABASE failed'; return 1 }
    $code = Invoke-Psql 'postgres' "CREATE DATABASE $database OWNER $DbUser"
    if ($code -ne 0) { Write-Bad 'CREATE DATABASE failed'; return 1 }
    Push-Location $Backend
    $alembic = Join-Path $Backend '.venv\Scripts\alembic.exe'
    $saved = [Environment]::GetEnvironmentVariable('DATABASE_URL', 'Process')
    [Environment]::SetEnvironmentVariable('DATABASE_URL', $Settings.Variables.DATABASE_URL, 'Process')
    $previous = $ErrorActionPreference
    try { $ErrorActionPreference = 'Continue'; & $alembic upgrade head | Out-Host; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $previous; [Environment]::SetEnvironmentVariable('DATABASE_URL', $saved, 'Process'); Pop-Location }
    if ($code -ne 0) { Write-Bad 'migrations failed'; return 1 }
    Write-Ok 'migrations applied from empty to head'

    # 3. the handoff again, exactly as it was declared
    if ($null -ne $handoff) {
        $arguments = @('-m', 'app.jobs.servicenow_handoff', '--declare',
            '--grid-anchor', ([DateTimeOffset]::Parse([string]$handoff.grid_anchor, [Globalization.CultureInfo]::InvariantCulture).ToString('o')),
            '--not-before', ([DateTimeOffset]::Parse([string]$handoff.not_before, [Globalization.CultureInfo]::InvariantCulture).ToString('o')),
            '--previous-reader', ([string]$handoff.previous_reader),
            '--previous-reader-stopped-at', ([DateTimeOffset]::Parse([string]$handoff.previous_reader_stopped_at, [Globalization.CultureInfo]::InvariantCulture).ToString('o')),
            '--note', ("re-declared $(Get-Date -Format 'yyyy-MM-dd') after the database was rebuilt from empty; same grid as before"))
        if (-not (Invoke-Step 'the ServiceNow handoff, declared again' $arguments)) { return 1 }
    }
    else { Write-Warn 'no handoff declaration existed: if this environment requires one, see docs\operations\FIRST_CONNECTION.md section 6' }

    # 4. the first sync of everything
    $syncCode = Invoke-FirstSync
    # 5. start, check
    if (-not $NoStart) {
        Write-Head 'starting everything'
        $null = Invoke-Start
    }
    $null = Invoke-Doctor
    if ($syncCode -ne 0) { return 1 }
    Write-Ok ("done. The old database is in {0}" -f $dump)
    return 0
}

function Invoke-SyncNow {
    if ($Settings.Environment -ne '5273') {
        Write-Bad 'the development database is shared with the second checkout: a manual round there would race its scheduler. cv use 5273 first.'
        return 1
    }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'rehearsal-sync-now.ps1') -Unbudgeted | Out-Host
    $code = $LASTEXITCODE
    return $code
}

# --- dispatch -------------------------------------------------------------------------------------------------

$exit = 0
switch ($Command.ToLower()) {
    'help' { Show-Help }
    'env' { Show-Environment }
    'use' {
        if ($Rest.Count -lt 1) { Write-Bad 'cv use 5273   or   cv use 5173'; $exit = 2; break }
        $Environment = $Rest[0]
        $chosen = Resolve-Environment
        New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
        [IO.File]::WriteAllText($LastEnvironmentFile, $chosen, (New-Object System.Text.UTF8Encoding($false)))
        Write-Ok "environment $chosen is remembered (cv start runs it)"
    }
    'status' { $exit = Invoke-Status }
    'start' { Show-Environment; $exit = Invoke-Start }
    'restart' { Show-Environment; $exit = Invoke-Start -Replace }
    'stop' { Show-Environment; $exit = Invoke-Stop }
    'doctor' { Show-Environment; $exit = Invoke-Doctor }
    'first-sync' { Show-Environment; $exit = Invoke-FirstSync }
    'fresh' { $exit = Invoke-Fresh }
    'sync-now' { Show-Environment; $exit = Invoke-SyncNow }
    'psql' {
        if ($Rest.Count -ge 1) { $exit = Invoke-Psql $Settings.Database ($Rest -join ' ') }
        else { & docker exec -it $Container psql -U $DbUser -d $Settings.Database; $exit = $LASTEXITCODE }
    }
    'run' {
        if ($Rest.Count -lt 1) { Write-Bad 'cv run <job> [arguments]   for example   cv run servicenow_general_sync --status'; $exit = 2; break }
        $tail = @()
        if ($Rest.Count -gt 1) { $tail = $Rest[1..($Rest.Count - 1)] }
        $exit = Invoke-Backend (@('-m', "app.jobs.$($Rest[0])") + $tail)
    }
    default { Write-Bad "unknown command '$Command'"; Show-Help; $exit = 2 }
}
exit $exit
