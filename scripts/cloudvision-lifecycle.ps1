<#
.SYNOPSIS
    The rule that decides whether a host-wide teardown is provably safe.

.DESCRIPTION
    `docker desktop stop` and `wsl --shutdown` are machine-wide. Neither belongs
    to CloudVision, and running either while somebody else's container or
    distribution is up turns a project script into a kill switch for the whole
    workstation.

    So they happen only when absence is **proven**. The defect this replaces is
    the reason that distinction needs a type: the inventory helpers returned an
    empty array both when nothing was running and when the command that would
    have told them failed. An unreachable daemon, a timed-out `wsl.exe`, a
    permissions error - every one of them looked exactly like "the machine is
    idle, go ahead".

    Three states, and only one of them establishes absence:

    ``SUCCESS_WITH_ITEMS``
        The command ran and named things that are running. A veto.
    ``SUCCESS_EMPTY``
        The command ran and there is nothing. **The only state that permits a
        host-wide operation.**
    ``FAILED_OR_UNKNOWN``
        The command did not run, or ran and could not be believed. A veto, and
        the operator is told why rather than left to assume success.

    Everything here is pure: it takes inventories and returns a decision. The
    calling script supplies real ones; the tests supply fabricated ones, which
    is what makes the dangerous paths testable without a machine to endanger.

.NOTES
    Dot-source this file. It defines functions and does nothing on load.
#>

Set-StrictMode -Version Latest

$script:InventoryWithItems = 'SUCCESS_WITH_ITEMS'
$script:InventoryEmpty = 'SUCCESS_EMPTY'
$script:InventoryUnknown = 'FAILED_OR_UNKNOWN'

function New-InventoryResult {
    <#
      One inventory answer, with its state made explicit.

      `Reason` is carried so a veto can say what it could not prove. "WSL was
      left running" is not an actionable message; "WSL was left running because
      `wsl --list --running` exited 4294967295" is.
    #>
    param(
        [Parameter(Mandatory)][ValidateSet('SUCCESS_WITH_ITEMS', 'SUCCESS_EMPTY', 'FAILED_OR_UNKNOWN')]
        [string]$State,
        [string[]]$Items = @(),
        [string]$Reason = ''
    )
    return [pscustomobject]@{
        State  = $State
        Items  = @($Items)
        Reason = $Reason
    }
}

function New-CommandInventory {
    <#
      Classify a captured command result into an inventory state.

      A non-zero exit is **never** read as emptiness. That is the whole point:
      `wsl --list --running` failing and `wsl --list --running` reporting
      nothing produce the same empty string, and only the exit code tells them
      apart.
    #>
    param(
        [Parameter(Mandatory)][string]$Description,
        [Parameter(Mandatory)][AllowNull()]$ExitCode,
        [AllowNull()][string]$Output = '',
        [string[]]$IgnorePattern = @()
    )

    if ($null -eq $ExitCode) {
        return New-InventoryResult -State $script:InventoryUnknown `
            -Reason "$Description did not run"
    }
    if ($ExitCode -ne 0) {
        return New-InventoryResult -State $script:InventoryUnknown `
            -Reason "$Description exited $ExitCode"
    }

    $items = @()
    if ($Output) {
        $items = @(
            $Output -split "`n" |
                ForEach-Object { ($_ -replace "`0", '').Trim() } |
                Where-Object { $_ }
        )
        foreach ($pattern in $IgnorePattern) {
            $items = @($items | Where-Object { $_ -notmatch $pattern })
        }
    }

    if ($items.Count -gt 0) {
        return New-InventoryResult -State $script:InventoryWithItems -Items $items
    }
    return New-InventoryResult -State $script:InventoryEmpty
}

# -- reading the machine ----------------------------------------------
#
# These live here rather than in the stop script because they are what the
# decision above depends on, and a test has to be able to reach them. While
# they were private to `stop-cloudvision.ps1`, reaching them meant running a
# stop - so the one path that must never be wrong was the one path no test
# could exercise.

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


function Get-WslInventory {
    <#
      Which **non-Docker** distributions are running, as a three-state answer.

      A failed `wsl.exe` is never read as "nothing is running". That confusion
      is what let a machine-wide `wsl --shutdown` proceed on the strength of a
      command that had not worked: the helper returned an empty array for a
      timeout, a missing binary and an idle machine alike, and the caller could
      not tell which it was holding.

      Docker Desktop's own distros are filtered out here rather than by the
      caller, so the inventory means one thing - "somebody else's WSL is up" -
      everywhere it is used.

      ``wsl.exe`` being absent is a genuine emptiness rather than an unknown:
      there is no WSL on this machine to shut down or to endanger.
    #>
    if (-not (Get-Command 'wsl.exe' -ErrorAction SilentlyContinue)) {
        return New-InventoryResult -State 'SUCCESS_EMPTY' -Reason 'wsl.exe is not installed'
    }
    $result = Invoke-NativeText -FilePath 'wsl.exe' -Arguments @('--list', '--running', '--quiet')
    return New-CommandInventory -Description 'wsl --list --running' `
        -ExitCode $result.ExitCode -Output $result.Output `
        -IgnorePattern @('^docker-desktop(?:-data)?$')
}

function Get-RunningWslDistributions {
    <#
      Every running distribution, Docker's included. Used only to report that
      there is nothing left to reclaim, never to authorise a teardown.
    #>
    if (-not (Get-Command 'wsl.exe' -ErrorAction SilentlyContinue)) { return @() }
    $result = Invoke-NativeText -FilePath 'wsl.exe' -Arguments @('--list', '--running', '--quiet')
    if ($result.ExitCode -ne 0 -or -not $result.Output) { return @() }
    return @(
        $result.Output -split "`n" |
            ForEach-Object { ($_ -replace "`0", '').Trim() } |
            Where-Object { $_ }
    )
}

function Test-DockerDaemon {
    <#
      True only when the Docker CLI can actually reach the daemon.

      `docker` being installed says nothing: with Docker Desktop stopped, every
      command still runs and still fails, and the failures are indistinguishable
      from "no such container". Asking once, up front, is what lets this script
      tell "already stopped" from "not there".
    #>
    if (-not (Get-Command 'docker' -ErrorAction SilentlyContinue)) { return $false }
    return (Invoke-Native -FilePath 'docker' -Arguments @('info')) -eq 0
}

function Get-DockerInventory {
    <#
      Which containers are running, as a three-state answer.

      Two of the three cases are genuine emptiness rather than ignorance, and
      saying why matters because the alternative is a stop script that can never
      reclaim memory:

      * the Docker CLI is absent - there is no daemon here to run containers;
      * the daemon is unreachable - it is stopped, and a stopped daemon runs
        nothing. This is the ordinary second-stop case.

      Everything else is unknown and vetoes. A reachable daemon whose `docker
      ps` fails is the dangerous one: containers may well be running and the
      script simply cannot see them.
    #>
    if (-not (Get-Command 'docker' -ErrorAction SilentlyContinue)) {
        return New-InventoryResult -State 'SUCCESS_EMPTY' -Reason 'the Docker CLI is not installed'
    }
    if (-not (Test-DockerDaemon)) {
        return New-InventoryResult -State 'SUCCESS_EMPTY' `
            -Reason 'the Docker daemon is not running, so no container is'
    }
    $result = Invoke-NativeText -FilePath 'docker' -Arguments @('ps', '--format', '{{.Names}}')
    return New-CommandInventory -Description 'docker ps' `
        -ExitCode $result.ExitCode -Output $result.Output
}


function Test-HostTeardownAllowed {
    <#
      Whether `docker desktop stop` / `wsl --shutdown` may run.

      Both inventories must be `SUCCESS_EMPTY`. Anything else is a veto, and an
      unknown is a veto for exactly the same reason an occupied machine is: the
      script cannot prove it would be safe, and proving it is the condition.

      Returns the decision plus a Hebrew-free operator message, so the caller
      prints one truthful sentence rather than inventing its own.
    #>
    param(
        [Parameter(Mandatory)]$DockerInventory,
        [Parameter(Mandatory)]$WslInventory
    )

    if ($DockerInventory.State -eq $script:InventoryUnknown) {
        return [pscustomobject]@{
            Allowed = $false
            Outcome = 'SKIPPED_DOCKER_UNKNOWN'
            Message = ('host-wide teardown skipped: Docker inventory could not be established (' +
                $DockerInventory.Reason + '). CloudVision is stopped; Docker Desktop and WSL were left alone.')
        }
    }
    if ($DockerInventory.State -eq $script:InventoryWithItems) {
        return [pscustomobject]@{
            Allowed = $false
            Outcome = 'SKIPPED_DOCKER_IN_USE'
            Message = ('host-wide teardown skipped: other Docker container(s) are running: ' +
                ($DockerInventory.Items -join ', '))
        }
    }

    if ($WslInventory.State -eq $script:InventoryUnknown) {
        return [pscustomobject]@{
            Allowed = $false
            Outcome = 'SKIPPED_WSL_UNKNOWN'
            Message = ('host-wide teardown skipped: WSL inventory could not be established (' +
                $WslInventory.Reason + '). CloudVision is stopped; WSL was left running.')
        }
    }
    if ($WslInventory.State -eq $script:InventoryWithItems) {
        return [pscustomobject]@{
            Allowed = $false
            Outcome = 'SKIPPED_WSL_IN_USE'
            Message = ('host-wide teardown skipped: non-Docker WSL distro(s) are running: ' +
                ($WslInventory.Items -join ', '))
        }
    }

    return [pscustomobject]@{
        Allowed = $true
        Outcome = 'ALLOWED'
        Message = 'no other Docker containers and no non-Docker WSL distributions are running'
    }
}
