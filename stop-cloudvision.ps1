<#
.SYNOPSIS
    Stop CloudVision's own processes and containers, and nothing else.

.DESCRIPTION
    The dangerous version of this script is one line long:

        Stop-Process -Name python; taskkill /IM node.exe /F

    and it takes down whatever else the machine happened to be doing. This one
    stops only what `start-cloudvision.ps1` recorded, and only after checking
    that the recorded process is still the process that was recorded - a PID is
    reused by the operating system, so a stale record plus an unlucky number is
    how a cleanup script kills someone's editor.

    Containers are stopped, never removed. `docker compose stop` leaves the
    containers and their volumes in place; `down` would remove them, and on a
    machine where the E5 model cache and the PostgreSQL data directory live
    behind those definitions that is not a shutdown, it is a deletion.

    Nothing here prunes, removes volumes, clears caches or touches exports.
    Running it twice is safe: the second run finds nothing to do and says so.

.EXAMPLE
    .\stop-cloudvision.ps1

.EXAMPLE
    .\stop-cloudvision.ps1 -KeepContainers
#>
[CmdletBinding()]
param(
    # Leave PostgreSQL and the embedding service running; stop only the host
    # processes. Useful when restarting the application against a warm database.
    [switch]$KeepContainers,
    [int]$GracefulSeconds = 15
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimeDir = Join-Path $RepoRoot '.runtime'

function Write-Step { param([string]$Text) Write-Host "  $Text" -ForegroundColor DarkGray }
function Write-Good { param([string]$Text) Write-Host "  $Text" -ForegroundColor Green }
function Write-Note { param([string]$Text) Write-Host "  $Text" -ForegroundColor DarkGray }
function Write-Bad  { param([string]$Text) Write-Host "  $Text" -ForegroundColor Red }

function Invoke-Native {
    <#
      Run an external program and return its exit code, without PowerShell
      turning ordinary output into a fatal error.

      `taskkill` reports refused children on stderr, and `docker stop` reports
      an already-stopped container the same way. Under
      `$ErrorActionPreference = 'Stop'` the first such line would abort the
      shutdown halfway - leaving some components stopped, some running, and the
      operator with no clear state. Neither message is a failure here: the exit
      code is the contract, and a partially-refused tree kill is handled by the
      escalation below rather than by crashing.
    #>
    param([string]$FilePath, [string[]]$Arguments)

    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $FilePath @Arguments *> $null
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Invoke-NativeText {
    <#
      As above, but returns the program's stdout so a state can be inspected.
    #>
    param([string]$FilePath, [string[]]$Arguments)

    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $FilePath @Arguments 2>$null
        return @{ ExitCode = $LASTEXITCODE; Output = ($output -join "`n").Trim() }
    } finally {
        $ErrorActionPreference = $previous
    }
}

# The ownership rules, shared with start-cloudvision.ps1 so the script that
# adopts and the script that terminates cannot disagree about what "ours" means.
. (Join-Path $PSScriptRoot 'scripts\cloudvision-ownership.ps1')

function Stop-Tracked {
    <#
      Stop one recorded component, and **verify that it stopped**.

      Ownership is revalidated immediately before **every** signal, not once at
      the top. `Assert-StillOwned` returns `$null` for a missing record, an
      exited process, a reused process id (creation time disagrees), a process
      whose image or executable no longer matches what was recorded, and a
      process that no longer satisfies this repository's ownership rules. Every
      one of those means "leave it alone".

      The second check is the one that matters. Between the graceful signal and
      the forced one there are up to fifteen seconds of a process exiting -
      exactly the window in which Windows is free to hand its number to
      something else. The previous version proved ownership once, waited, and
      then sent `taskkill /F` at a number; an independent review pointed out
      that this is a forced kill aimed at whatever now holds it.

      An earlier version also discarded `taskkill`'s exit code, deleted the
      record before confirming anything, and printed "stopped" regardless - so a
      component that refused to die was reported as cleanly shut down. It now
      returns whether it actually succeeded, keeps the record when it did not,
      and the script's exit code reflects that.
    #>
    param([string]$Name)

    $proc = Assert-StillOwned -Name $Name -RepoRoot $RepoRoot -RuntimeDir $RuntimeDir
    $path = Get-RecordPath -Name $Name -RuntimeDir $RuntimeDir

    if (-not $proc) {
        if (Test-Path $path) {
            # A record that no longer describes one of our processes. Removing
            # the record is safe; touching whatever holds that id is not.
            Write-Note "$Name not running (stale or reassigned record removed)"
            Remove-Item $path -Force -ErrorAction SilentlyContinue
        } else {
            Write-Note "$Name not running (no record)"
        }
        return $true
    }

    $processId = [int]$proc.ProcessId

    # The launcher/child pair matters here: a Windows venv `python.exe` launcher
    # and its worker, or npm and its Vite child, are one component. Stopping the
    # tree stops the component; stopping only the parent orphans the child.
    Write-Step "stopping $Name (pid $processId)"
    Invoke-Native -FilePath 'taskkill.exe' -Arguments @('/PID', "$processId", '/T') | Out-Null

    $deadline = (Get-Date).AddSeconds($GracefulSeconds)
    while ((Get-Date) -lt $deadline) {
        if (-not (Get-Process -Id $processId -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 400
    }

    if (Get-Process -Id $processId -ErrorAction SilentlyContinue) {
        # Prove it again, now. Something still holds this number; whether it is
        # still *our* component is a question that has to be re-asked after the
        # wait, not carried over from before it.
        $stillOurs = Assert-StillOwned -Name $Name -RepoRoot $RepoRoot -RuntimeDir $RuntimeDir
        if (-not $stillOurs) {
            Write-Note "$Name (pid $processId) is no longer ours; not forcing"
            Remove-Item $path -Force -ErrorAction SilentlyContinue
            return $true
        }
        if ([int]$stillOurs.ProcessId -ne $processId) {
            # Cannot happen through the record path, and if it ever did it
            # would mean signalling a number nothing has vouched for.
            Write-Bad "$Name identity moved between signals; refusing to force"
            return $false
        }

        # Only now, and still only this process tree. A child that refused the
        # polite request is why this escalation exists.
        Write-Step "$Name did not exit; forcing"
        Invoke-Native -FilePath 'taskkill.exe' -Arguments @('/PID', "$processId", '/T', '/F') | Out-Null
        Start-Sleep -Milliseconds 700
    }

    # Verification, not assumption - and verification of *identity*, not of a
    # number. A number that is still in use by something that is no longer our
    # component means our component stopped, which is the honest answer.
    if (Assert-StillOwned -Name $Name -RepoRoot $RepoRoot -RuntimeDir $RuntimeDir) {
        Write-Bad "$Name (pid $processId) is still running after a forced stop"
        # The record is deliberately kept: the process is still ours, and a
        # later run must still know about it.
        return $false
    }

    Remove-Item $path -Force -ErrorAction SilentlyContinue
    Write-Good "$Name stopped"
    return $true
}

Write-Host ''
Write-Host 'CloudVision shutdown' -ForegroundColor Cyan
Write-Host "  repository: $RepoRoot" -ForegroundColor DarkGray
Write-Host ''

# Scheduler first: it is the component that starts work. Stopping it before the
# database means an in-flight cycle finishes against a database that is still
# there, rather than failing halfway and recording a spurious failure.
$allStopped = $true
foreach ($component in @('scheduler', 'frontend', 'backend')) {
    if (-not (Stop-Tracked -Name $component)) { $allStopped = $false }
}

$containersStopped = $true
if ($KeepContainers) {
    Write-Note 'containers left running (-KeepContainers)'
} else {
    Write-Step 'stopping containers (stop, not down - nothing is removed)'
    Invoke-Native -FilePath 'docker' -Arguments @(
        'compose', '-f', (Join-Path $RepoRoot 'docker-compose.yml'), 'stop'
    ) | Out-Null
    # The embedding container predates the compose declaration, so compose may
    # not consider it one of its own. Stop it by name as well; already-stopped
    # is not an error.
    Invoke-Native -FilePath 'docker' -Arguments @('stop', 'cloudvision-e5') | Out-Null

    # Verified, not assumed: `docker stop` can time out on a container that
    # ignores SIGTERM, and reporting a stopped system while PostgreSQL is still
    # serving is exactly the false success this script must not produce.
    foreach ($container in @('cloudvision-db', 'cloudvision-e5')) {
        $state = Invoke-NativeText -FilePath 'docker' -Arguments @(
            'inspect', '--format', '{{.State.Status}}', $container
        )
        if ($state.ExitCode -ne 0) {
            Write-Note "$container is not present"
            continue
        }
        if ($state.Output -eq 'running') {
            Write-Bad "$container is still running"
            $containersStopped = $false
        } else {
            Write-Good "$container $($state.Output)"
        }
    }
    if ($containersStopped) {
        Write-Good 'containers stopped (volumes, data and model cache intact)'
    }
}

Write-Host ''
Write-Host '  Nothing was deleted: no volumes, no model cache, no exports, no database.' -ForegroundColor DarkGray
Write-Host ''

if (-not $allStopped -or -not $containersStopped) {
    Write-Bad 'shutdown incomplete - see the components marked above'
    exit 1
}
exit 0
