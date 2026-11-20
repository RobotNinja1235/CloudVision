<#
.SYNOPSIS
    Run a second, isolated CloudVision stack (own database, own ports, own logs) next to the dev one.

.DESCRIPTION
    A fresh-start rehearsal needs processes that read ONLY the new database and never touch the dev
    stack's: another database, another API port, another frontend port, another log directory and
    another WhatsApp input directory. This script starts exactly that, records what it started in
    .runtime\rehearsal\state.json, and stops only those recorded processes (after checking each one is
    still the recorded process). It never edits .env: the configuration of the rehearsal is passed as
    process environment variables, which win over the .env file.

    It does not start PostgreSQL, does not run migrations and does not read ServiceNow. The scheduler
    is a separate step because it is the only component that asks ServiceNow, and it should start only
    after the handoff boundary (python -m app.jobs.servicenow_handoff) and the first load.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal.ps1 -Action Status
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal.ps1 -Action Start -Component Api
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\rehearsal.ps1 -Action Stop
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Status', 'Start', 'Stop', 'Migrate', 'Ensure', 'Restart')]
    [string]$Action,
    [ValidateSet('Api', 'Frontend', 'Scheduler')]
    [string]$Component,
    [string]$Database = 'cloudvision_fresh_20261019',
    [int]$ApiPort = 8100,
    [int]$FrontendPort = 5273
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $RepoRoot 'backend'
$Frontend = Join-Path $RepoRoot 'frontend'
$Python = Join-Path $Backend '.venv\Scripts\python.exe'
$Home_ = Join-Path $RepoRoot '.runtime\rehearsal'
$Logs = Join-Path $Home_ 'logs'
$StateFile = Join-Path $Home_ 'state.json'
$InputDir = Join-Path $Home_ 'input-export'
New-Item -ItemType Directory -Force -Path $Logs, $InputDir | Out-Null

function Get-State {
    if (Test-Path $StateFile) {
        $raw = Get-Content -Raw -Path $StateFile
        $parsed = $raw | ConvertFrom-Json
        if ($null -eq $parsed) { return @() }
        return @($parsed)
    }
    return @()
}

function Save-State($items) {
    $json = ConvertTo-Json -InputObject @($items) -Depth 4
    [System.IO.File]::WriteAllText($StateFile, $json, (New-Object System.Text.UTF8Encoding($false)))
}

function Get-RehearsalDsn {
    # The dev DSN with only the database name replaced; the password is never printed.
    $line = Get-Content -Path (Join-Path $RepoRoot '.env') | Where-Object { $_ -match '^DATABASE_URL=' } | Select-Object -First 1
    if (-not $line) { throw 'DATABASE_URL is not set in .env (needed only to derive host, user and password).' }
    $dsn = $line.Substring('DATABASE_URL='.Length).Trim()
    return ($dsn -replace '/[^/?]+(\?.*)?$', ("/$Database" + '$1'))
}

function Get-Spec([string]$Name) {
    switch ($Name) {
        'Api' {
            return @{ Name = 'Api'; Port = $ApiPort; Marker = "--port $ApiPort"
                      Args = "-m uvicorn app.main:app --host 127.0.0.1 --port $ApiPort"; Dir = $Backend }
        }
        'Scheduler' {
            return @{ Name = 'Scheduler'; Port = 0; Marker = 'cloudvision_scheduler'
                      Args = '-m app.jobs.cloudvision_scheduler'; Dir = $Backend }
        }
        'Frontend' {
            $vite = Join-Path $Frontend 'node_modules\vite\bin\vite.js'
            return @{ Name = 'Frontend'; Port = $FrontendPort; Marker = "--port $FrontendPort"
                      Args = ("`"$vite`" --port $FrontendPort --strictPort"); Dir = $Frontend }
        }
    }
}

function Test-Listening([int]$Port) {
    if ($Port -le 0) { return $null }
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function Get-CommandLine([int]$ProcessId_) {
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId_" -ErrorAction SilentlyContinue
    if ($p) { return $p.CommandLine }
    return $null
}

function Start-Component([string]$Name) {
    $spec = Get-Spec $Name
    $state = @(Get-State | Where-Object { $_.name -ne $Name })
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
    $out = Join-Path $Logs "$($Name.ToLower())-$stamp.out.log"
    $err = Join-Path $Logs "$($Name.ToLower())-$stamp.err.log"
    if ($spec.Port -gt 0 -and (Test-Listening $spec.Port)) { throw "port $($spec.Port) is already in use; nothing was started." }

    $set = @{
        DATABASE_URL                      = (Get-RehearsalDsn)
        FRONTEND_ORIGIN                   = "http://127.0.0.1:$FrontendPort,http://localhost:$FrontendPort"
        SERVICENOW_HANDOFF_REQUIRED       = 'true'
        SERVICENOW_SYNC_RUN_ON_START      = 'false'
        SERVICENOW_SYNC_REQUIRES_BROWSER  = 'false'
        WHATSAPP_EXPORT_DIR               = $InputDir
        VITE_API_BASE_URL                 = "http://127.0.0.1:$ApiPort/api"
    }
    $saved = @{}
    foreach ($key in $set.Keys) { $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process'); [Environment]::SetEnvironmentVariable($key, $set[$key], 'Process') }
    try {
        $exe = if ($Name -eq 'Frontend') { (Get-Command node).Source } else { $Python }
        $inner = "`"$exe`" $($spec.Args) 1>`"$out`" 2>`"$err`""
        $shell = Start-Process -FilePath $env:ComSpec -ArgumentList "/d /c `"$inner`"" -WorkingDirectory $spec.Dir -WindowStyle Hidden -PassThru
    }
    finally {
        foreach ($key in $set.Keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process') }
    }
    Start-Sleep -Seconds 4
    # The component is a descendant of the shell (a venv launcher, then the interpreter) whose
    # command line carries the marker; its console host is not.
    $child = $null
    $frontier = @($shell.Id)
    for ($depth = 0; $depth -lt 4 -and -not $child; $depth++) {
        $next = @()
        foreach ($parentId in $frontier) {
            foreach ($candidate in (Get-CimInstance Win32_Process -Filter "ParentProcessId=$parentId")) {
                $next += $candidate.ProcessId
                if (-not $child -and $candidate.CommandLine -like "*$($spec.Marker)*") { $child = $candidate }
            }
        }
        $frontier = $next
    }
    $record = [ordered]@{
        name = $Name; shellPid = $shell.Id; pid = if ($child) { $child.ProcessId } else { 0 }
        port = $spec.Port; marker = $spec.Marker; database = $Database
        startedUtc = (Get-Date).ToUniversalTime().ToString('o'); out = $out; err = $err
    }
    Save-State (@($state) + @([pscustomobject]$record))
    Write-Host ("started {0}: pid {1} (shell {2}), port {3}, log {4}" -f $Name, $record.pid, $record.shellPid, $record.port, $out)
}

function Show-Status {
    $state = Get-State
    if ($state.Count -eq 0) { Write-Host 'nothing recorded: no rehearsal component was started by this script.'; return }
    foreach ($item in $state) {
        $cmd = Get-CommandLine ([int]$item.pid)
        $same = ($null -ne $cmd) -and ($cmd -like "*$($item.marker)*")
        $listening = Test-Listening ([int]$item.port)
        $bound = ''
        if (Test-Path $item.out) {
            $hit = Select-String -Path $item.out -Pattern 'application_started|scheduler_started' -SimpleMatch:$false -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($hit -and $hit.Line -match 'database_name=(\S+)') { $bound = $Matches[1] }
        }
        Write-Host ("{0,-9} pid={1,-6} alive={2,-5} same-process={3,-5} port={4} listening={5} database-in-log={6}" -f $item.name, $item.pid, ($null -ne $cmd), $same, $item.port, $listening, $bound)
    }
}

function Stop-All {
    $state = Get-State
    $kept = @()
    foreach ($item in $state) {
        $cmd = Get-CommandLine ([int]$item.pid)
        if ($null -eq $cmd) { Write-Host ("{0}: already gone" -f $item.name); continue }
        if ($cmd -notlike "*$($item.marker)*") {
            Write-Host ("{0}: pid {1} is no longer the recorded process; left alone and still recorded" -f $item.name, $item.pid)
            $kept += $item
            continue
        }
        & taskkill.exe /PID $item.shellPid /T /F | Out-Null
        Write-Host ("{0}: stopped pid {1} and its shell {2}" -f $item.name, $item.pid, $item.shellPid)
    }
    Save-State $kept
}

# --- the whole environment at once (what start-cloudvision.ps1 asks for) ------------------------------

function Test-ComponentRunning([string]$Name) {
    foreach ($item in (Get-State)) {
        if ($item.name -ne $Name) { continue }
        $cmd = Get-CommandLine ([int]$item.pid)
        if ($null -ne $cmd -and $cmd -like "*$($item.marker)*") { return $true }
    }
    return $false
}

function Invoke-Migrate {
    # `alembic upgrade head` on the rehearsal database only: the DSN is passed as a process
    # variable, which wins over .env, exactly as for the components. Alembic logs to stderr, so it
    # runs under cmd with its output in a file (a PowerShell 5.1 stderr line would be an error).
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
    $log = Join-Path $Logs "migrate-$stamp.log"
    $saved = [Environment]::GetEnvironmentVariable('DATABASE_URL', 'Process')
    [Environment]::SetEnvironmentVariable('DATABASE_URL', (Get-RehearsalDsn), 'Process')
    try {
        $inner = "`"$Python`" -m alembic upgrade head 1>`"$log`" 2>&1"
        $run = Start-Process -FilePath $env:ComSpec -ArgumentList "/d /c `"$inner`"" -WorkingDirectory $Backend -WindowStyle Hidden -PassThru -Wait
    }
    finally {
        [Environment]::SetEnvironmentVariable('DATABASE_URL', $saved, 'Process')
    }
    if ($run.ExitCode -ne 0) { throw "alembic upgrade head failed on $Database (see $log)" }
    Write-Host "migrated $Database to head (log $log)"
}

function Ensure-All {
    # Start what is not running; leave what is. The scheduler is the only one that asks ServiceNow.
    foreach ($name in @('Api', 'Frontend', 'Scheduler')) {
        if (Test-ComponentRunning $name) { Write-Host "$name already running"; continue }
        Start-Component $name
    }
}

switch ($Action) {
    'Migrate' { Invoke-Migrate }
    'Ensure' { Ensure-All }
    'Restart' { Stop-All; Invoke-Migrate; Ensure-All }
    'Status' { Show-Status }
    'Start' {
        if (-not $Component) { throw '-Component Api|Frontend|Scheduler is required with -Action Start' }
        Start-Component $Component
    }
    'Stop' { Stop-All }
}
