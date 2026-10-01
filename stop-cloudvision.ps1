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

    A service started hidden has no window, so the polite `taskkill` that Windows
    offers cannot reach it, and forcing the verified process tree *is* the stop.
    The script asks once; when the request is refused it goes straight to the
    forced stop - after checking ownership again - instead of waiting
    `-GracefulSeconds` for an answer that cannot come.

    After CloudVision's own containers are stopped, the script can also reclaim
    the WSL VM used by Docker Desktop - but only when doing so is provably safe:
    there must be no other running Docker containers and no non-Docker WSL
    distribution running. If either exists, WSL is deliberately left alone.
    `-KeepContainers` or `-KeepWsl` also suppresses that final host-wide step.

    VS Code's PowerShell Run button dot-sources the active script, which would
    leave strict mode, `$ErrorActionPreference = 'Stop'` and this script's
    functions behind in the operator's terminal. The script re-runs itself in a
    child scope when it sees that, so `exit` is safe: the exit code (also left in
    `$LASTEXITCODE`) is 0 or 1 however it was started, which is what callers such
    as `start-cloudvision.ps1 -Restart` rely on.

.EXAMPLE
    .\stop-cloudvision.ps1

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\stop-cloudvision.ps1"

    The Bypass applies only to this new PowerShell process, for a trusted
    locally inspected script. A MachinePolicy or UserPolicy may override it.
    Use stop-cloudvision.cmd to avoid typing these host options.

.EXAMPLE
    .\stop-cloudvision.ps1 -KeepContainers

.EXAMPLE
    .\stop-cloudvision.ps1 -KeepWsl

    Stop CloudVision itself, but leave Docker Desktop / WSL available.
#>
[CmdletBinding()]
param(
    # Leave PostgreSQL and the embedding service running; stop only the host
    # processes. Useful when restarting the application against a warm database.
    [switch]$KeepContainers,
    # Leave Docker Desktop / WSL running even after CloudVision containers stop.
    [switch]$KeepWsl,
    [int]$GracefulSeconds = 15
)

# Run in a child scope when dot-sourced - see start-cloudvision.ps1 for the full
# reason. In short: a dot-sourced script leaves its strict mode, its
# `$ErrorActionPreference = 'Stop'` and its functions in the operator's terminal.
if ($MyInvocation.InvocationName -eq '.') {
    & $PSCommandPath @PSBoundParameters
    return
}

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimeDir = Join-Path $RepoRoot '.runtime'

# The rule that decides whether a host-wide teardown is provably safe. Kept in
# its own file because it has to be testable with fabricated inventories - the
# dangerous paths are the ones no test may reproduce for real.
. (Join-Path $RepoRoot 'scripts\cloudvision-lifecycle.ps1')

function Write-Step { param([string]$Text) Write-Host "  $Text" -ForegroundColor DarkGray }
function Write-Good { param([string]$Text) Write-Host "  $Text" -ForegroundColor Green }
function Write-Note { param([string]$Text) Write-Host "  $Text" -ForegroundColor DarkGray }
function Write-Bad  { param([string]$Text) Write-Host "  $Text" -ForegroundColor Red }

function Stop-WslIfSafe {
    <#
      Reclaim VmmemWSL without turning a CloudVision stop into a machine-wide
      kill switch.

      `wsl --shutdown` is global. We therefore use it only after CloudVision's
      containers are verified stopped, when Docker has no other running
      containers, and when every running distro is Docker Desktop's own distro.
      A user's Ubuntu/Debian/etc. is a hard veto.
    #>
    if ($KeepContainers) {
        Write-Note 'WSL left running because -KeepContainers requires Docker to stay available'
        return 'SKIPPED_KEEP_CONTAINERS'
    }
    if ($KeepWsl) {
        Write-Note 'Docker Desktop / WSL left running (-KeepWsl)'
        return 'SKIPPED_KEEP_WSL'
    }
    if (-not (Get-Command 'wsl.exe' -ErrorAction SilentlyContinue)) {
        Write-Note 'WSL is not installed; nothing to shut down'
        return 'NOT_INSTALLED'
    }

    # **Fail closed.** Both inventories have to *prove* emptiness; an inventory
    # that could not be taken vetoes exactly as an occupied one does.
    $decision = Test-HostTeardownAllowed `
        -DockerInventory (Get-DockerInventory) -WslInventory (Get-WslInventory)
    if (-not $decision.Allowed) {
        Write-Note $decision.Message
        return $decision.Outcome
    }

    if (@(Get-RunningWslDistributions).Count -eq 0) {
        # Nothing to reclaim. Said rather than done: a second stop used to run
        # `docker desktop stop` and `wsl --shutdown` against an already-stopped
        # machine and report both as if they had achieved something.
        Write-Note 'WSL is not running; no VmmemWSL memory to release'
        return 'ALREADY_STOPPED'
    }

    # If supported, ask Docker Desktop to stop itself first. This prevents its
    # backend from immediately bringing docker-desktop back after WSL shuts down.
    # Older Docker Desktop versions may not expose this command; that is not a
    # reason to force-kill global Docker processes.
    #
    # Host-wide in its own right, so it is gated by the same decision - which
    # was taken immediately above and is re-taken before the shutdown below.
    if (Get-Command 'docker' -ErrorAction SilentlyContinue) {
        $desktopStop = Invoke-Native -FilePath 'docker' -Arguments @('desktop', 'stop')
        if ($desktopStop -eq 0) {
            Write-Good 'Docker Desktop stopped'
        } else {
            Write-Note 'Docker Desktop CLI stop is unavailable or failed; attempting WSL shutdown without force-killing Docker processes'
        }
    }

    # Re-validate immediately before the global operation. Another terminal
    # could have launched a distro while Docker Desktop was stopping, and
    # stopping Docker Desktop is itself a reason the next inventory might fail.
    $decision = Test-HostTeardownAllowed `
        -DockerInventory (Get-DockerInventory) -WslInventory (Get-WslInventory)
    if (-not $decision.Allowed) {
        Write-Note ('WSL shutdown cancelled - ' + $decision.Message)
        return $decision.Outcome
    }

    Write-Step 'shutting down WSL to release VmmemWSL memory'
    $code = Invoke-Native -FilePath 'wsl.exe' -Arguments @('--shutdown')
    if ($code -ne 0) {
        Write-Note 'WSL shutdown failed; CloudVision is stopped but VmmemWSL may remain'
        return 'FAILED'
    }

    # Give Windows a moment to tear the VM down, then verify. Do not force any
    # process if Docker Desktop decided to restart itself.
    $deadline = (Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 500
        $stillRunning = @(Get-RunningWslDistributions)
        if ($stillRunning.Count -eq 0) {
            Write-Good 'WSL stopped; VmmemWSL memory can be released'
            return 'STOPPED'
        }
    } while ((Get-Date) -lt $deadline)

    Write-Note ('WSL started again or did not stop fully: ' + ($stillRunning -join ', '))
    return 'RESTARTED_OR_STILL_RUNNING'
}

# The ownership rules, shared with start-cloudvision.ps1 so the script that
# adopts and the script that terminates cannot disagree about what "ours" means.
. (Join-Path $PSScriptRoot 'scripts\cloudvision-ownership.ps1')

# The port the backend was launched on. The same reader start-cloudvision.ps1
# uses, so the two scripts cannot disagree about which backend is "the" backend.
$script:ApiPort = Get-EnvValue -Name 'APP_PORT' -Default '8000'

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

    if (-not (Test-ExpectedEndpoint -Process $proc -Role $Name -BackendPort $script:ApiPort)) {
        Write-Note "$Name tracked pid $($proc.ProcessId) uses another endpoint; leaving it alone"
        Remove-Item $path -Force -ErrorAction SilentlyContinue
        return $true
    }

    $processId = [int]$proc.ProcessId

    # The launcher/child pair matters here: a Windows venv `python.exe` launcher
    # and its worker, or npm and its Vite child, are one component. Stopping the
    # tree stops the component; stopping only the parent orphans the child.
    Write-Step "stopping $Name (pid $processId)"
    $asked = Invoke-Native -FilePath 'taskkill.exe' -Arguments @('/PID', "$processId", '/T')

    # **Wait only when the request was delivered.** Without `/F`, `taskkill` asks
    # a process to close by posting to its windows. A service started hidden has
    # none, so Windows answers "can only be terminated forcefully" and exits 128 -
    # and this script used to wait the whole grace period anyway, for each of
    # three components, before forcing every one of them: a 50-second stop that
    # always ended the same way. Waiting cannot answer a refused request.
    if ($asked -eq 0) {
        $deadline = (Get-Date).AddSeconds($GracefulSeconds)
        while ((Get-Date) -lt $deadline) {
            if (-not (Get-Process -Id $processId -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Milliseconds 400
        }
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
        if (-not (Test-ExpectedEndpoint -Process $stillOurs -Role $Name -BackendPort $script:ApiPort)) {
            Write-Bad "$Name endpoint cannot be verified before force; refusing to force"
            return $false
        }
        if ([int]$stillOurs.ProcessId -ne $processId) {
            # Cannot happen through the record path, and if it ever did it
            # would mean signalling a number nothing has vouched for.
            Write-Bad "$Name identity moved between signals; refusing to force"
            return $false
        }

        # Only now, and still only this process tree. A child that refused the
        # polite request is why this escalation exists.
        if ($asked -eq 0) {
            Write-Step "$Name did not exit; forcing"
        } else {
            Write-Step "$Name has no window to close; stopping its process tree"
        }
        Invoke-Native -FilePath 'taskkill.exe' -Arguments @('/PID', "$processId", '/T', '/F') | Out-Null
        # Forced termination is immediate. This only gives the tree a moment to
        # leave the process table before it is verified below.
        $settled = (Get-Date).AddSeconds(3)
        while ((Get-Date) -lt $settled -and (Get-Process -Id $processId -ErrorAction SilentlyContinue)) {
            Start-Sleep -Milliseconds 100
        }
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
} elseif (-not (Test-DockerDaemon)) {
    # A container cannot be running when the daemon that would run it is not.
    #
    # Checked first because every `docker` call below fails identically whether
    # a container is absent or the daemon is unreachable, and the script used to
    # report the second as the first: a second `stop` after a successful one
    # printed "cloudvision-db is not present" about a container that exists and
    # is merely stopped. That is a false statement about the system, which is
    # exactly what this script must not produce - and re-stopping Docker and WSL
    # afterwards was work with nothing left to do.
    Write-Note 'Docker is not running, so no CloudVision container is either'
} else {
    Write-Step 'stopping containers (stop, not down - nothing is removed)'
    Invoke-Native -FilePath 'docker' -Arguments @(
        'compose', '-f', (Join-Path $RepoRoot 'docker-compose.yml'), 'stop'
    ) | Out-Null
    # Stopped by name as well, and kept deliberately after `compose stop` rather
    # than removed once the embedding container gained Compose labels. Two
    # reasons: an operator who started it outside Compose - which is how it ran
    # for the first weeks - still gets it stopped, and `compose stop` covering it
    # is a fact about the current labels rather than a guarantee. Stopping an
    # already-stopped container is not an error, so the redundancy costs nothing
    # and the omission would cost a container left serving.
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

# WSL is host-wide, so this is deliberately last and conditional. It never runs
# while CloudVision containers are kept, while another Docker workload is alive,
# or while a non-Docker WSL distribution is running.
$wslOutcome = Stop-WslIfSafe
if ($wslOutcome -eq 'FAILED') {
    # CloudVision itself is stopped; surface WSL failure without pretending the
    # application shutdown failed or force-killing an unrelated host process.
    Write-Note 'CloudVision is stopped, but WSL memory was not fully reclaimed'
}

Write-Host ''
Write-Host '  Nothing was deleted: no volumes, no model cache, no exports, no database.' -ForegroundColor DarkGray
Write-Host ''

if (-not $allStopped -or -not $containersStopped) {
    Write-Bad 'shutdown incomplete - see the components marked above'
    exit 1
}

# `exit`, not `return`: the process exit code is the machine-readable result for
# `-File`, for stop-cloudvision.cmd and for `start-cloudvision.ps1 -Restart`. A
# dot-sourced run never gets here - the guard at the top ran this script in a
# child scope - so `exit` cannot close the operator's terminal.
exit 0
