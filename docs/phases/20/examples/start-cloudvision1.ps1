<#
.SYNOPSIS
    Start CloudVision: containers, migrations, backend, frontend, scheduler.

.DESCRIPTION
    One predictable startup, safe to run repeatedly.

    **The default is "ensure running", not "start".** Everything here is
    idempotent by checking real state rather than by remembering what it did
    last time: a container that is already healthy is left alone, a process that
    is already running is not started twice, and readiness is proven by asking
    the component rather than by sleeping and hoping. Running this against a
    fully healthy system changes nothing and says so.

    `-Restart` is the explicit exception, for when code has changed and the
    running backend is still serving the previous module. It stops this
    repository's processes first - through `stop-cloudvision.ps1`, so the same
    ownership checks apply - and leaves the containers running.

    The repository root is taken from this script's own location, so it behaves
    the same whether it is run from the repository, from another drive, or from
    a shortcut. Nothing here hard-codes an absolute path.

    Docker Desktop / WSL lifecycle is handled conservatively. If the Docker
    daemon is down, startup can launch Docker Desktop and wait for it; Docker
    Desktop then starts its own WSL backend. CloudVision never starts an
    arbitrary user distro directly.

    VS Code's PowerShell Run button dot-sources the active script (for example
    `. 'C:\\...\\start-cloudvision.ps1'`). This script deliberately uses
    `return` rather than `exit`, so that execution finishes without closing the
    integrated PowerShell terminal. `$LASTEXITCODE` is set to 0/1 for callers.

    What it deliberately does NOT do:
      * recreate the E5 container. It predates the compose declaration and
        carries a 2.1 GB model cache; it is started, never replaced.
      * kill anything by image name. Stopping is `stop-cloudvision.ps1`'s job
        and it stops only processes this script recorded.
      * prune, or delete volumes, caches or data of any kind.
      * print a secret. Nothing below echoes a DSN, token or password.

.EXAMPLE
    .\start-cloudvision.ps1

    Ensure everything is running. A healthy system is left untouched.

.EXAMPLE
    .\start-cloudvision.ps1 -Restart

    Replace the running backend, frontend and scheduler with fresh ones.
    PostgreSQL and E5 keep running.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File ".\start-cloudvision.ps1" -Restart

    Run in a temporary PowerShell process when direct script execution is blocked.
    A MachinePolicy or UserPolicy can still override this setting.

.EXAMPLE
    .\start-cloudvision.ps1 -SkipFrontend
#>
[CmdletBinding()]
param(
    [switch]$SkipFrontend,
    [switch]$SkipScheduler,
    # Stop this repository's running processes before starting them again.
    #
    # Without it the script *ensures* things are running and leaves a healthy
    # component untouched, which is the right default for a script meant to be
    # run repeatedly. Use this after changing code, when the running backend is
    # still serving the previous module.
    #
    # Containers are deliberately not restarted: see the restart step below.
    [switch]$Restart,
    # Do not launch Docker Desktop automatically when its daemon is down.
    # Useful when the caller wants startup to be strictly observational.
    [switch]$NoAutoStartDocker,
    # Seconds to wait for a dependency to become ready before giving up.
    [int]$ReadyTimeoutSeconds = 180
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- where we are ----------------------------------------------------------
# From the script's own location, never from the caller's working directory.
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $RepoRoot 'backend'
$FrontendDir = Join-Path $RepoRoot 'frontend'
$RuntimeDir = Join-Path $RepoRoot '.runtime'
$VenvPython = Join-Path $BackendDir '.venv\Scripts\python.exe'

$script:Status = [ordered]@{}

function Write-Step { param([string]$Text) Write-Host "  $Text" -ForegroundColor DarkGray }
function Write-Good { param([string]$Text) Write-Host "  $Text" -ForegroundColor Green }
function Write-Bad  { param([string]$Text) Write-Host "  $Text" -ForegroundColor Red }
function Write-Note { param([string]$Text) Write-Host "  $Text" -ForegroundColor Yellow }

function Invoke-Native {
    <#
      Run an external program and return its exit code, without PowerShell
      turning ordinary progress output into a fatal error.

      Redirecting a native program's stderr inside PowerShell wraps every line
      in an ErrorRecord, and under `$ErrorActionPreference = 'Stop'` the first
      such line terminates the script. Alembic logs its progress to stderr, so
      a perfectly successful `upgrade head` killed this script at the exact
      moment it reported success. Exit codes are the contract; stderr is not.
    #>
    param([string]$FilePath, [string[]]$Arguments, [string]$WorkingDirectory = $null)

    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $location = $null
    try {
        if ($WorkingDirectory) { $location = Get-Location; Set-Location $WorkingDirectory }
        & $FilePath @Arguments *> $null
        return $LASTEXITCODE
    } finally {
        if ($location) { Set-Location $location }
        $ErrorActionPreference = $previous
    }
}

function Invoke-NativeText {
    <#
      As above, but returns the program's stdout for inspection.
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


function Get-LabelValue {
    <#
      One label's value from a parsed `docker inspect` object, or ''.

      A label name contains dots, which PowerShell reads as property access, and
      a container with no labels at all yields `$null` rather than an empty map.
      Going through `PSObject.Properties` handles both without the caller having
      to quote anything - and, unlike a Go `--format` template, it cannot be
      broken by how PowerShell passes arguments to a native program.
    #>
    param($Labels, [string]$Name)

    if (-not $Labels) { return '' }
    $property = $Labels.PSObject.Properties[$Name]
    if (-not $property) { return '' }
    return [string]$property.Value
}

function Test-DockerDaemon {
    <# True only when the Docker CLI can actually reach the daemon. #>
    if (-not (Get-Command 'docker' -ErrorAction SilentlyContinue)) { return $false }
    return (Invoke-Native -FilePath 'docker' -Arguments @('info')) -eq 0
}

function Get-DockerDesktopExecutable {
    <#
      Locate Docker Desktop without hard-coding one machine's user profile.
      The Program Files location is the normal system install; LocalAppData is
      retained as a compatibility fallback for older/per-user installs.
    #>
    $candidates = @()
    if ($env:ProgramFiles) {
        $candidates += (Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe')
    }
    if (${env:ProgramFiles(x86)}) {
        $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Docker\Docker\Docker Desktop.exe')
    }
    if ($env:LOCALAPPDATA) {
        $candidates += (Join-Path $env:LOCALAPPDATA 'Docker\Docker Desktop.exe')
    }
    return $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}

function Start-DockerDaemon {
    <#
      Bring Docker back only when CloudVision actually needs it.

      If `stop-cloudvision.ps1` previously shut WSL down, there is no separate
      WSL boot step here: Docker Desktop owns its WSL backend and starts it as
      part of bringing the daemon online. Starting an arbitrary user's Ubuntu
      distro would be both unnecessary and surprising.
    #>
    if (Test-DockerDaemon) {
        Write-Good 'Docker daemon available'
        $script:Status['Docker/WSL'] = 'READY'
        return $true
    }

    if (-not (Get-Command 'docker' -ErrorAction SilentlyContinue)) {
        Write-Bad 'Docker CLI is not installed or not on PATH.'
        $script:Status['Docker/WSL'] = 'FAILED_NO_DOCKER_CLI'
        return $false
    }

    if ($NoAutoStartDocker) {
        Write-Bad 'Docker daemon is not available (-NoAutoStartDocker was specified).'
        $script:Status['Docker/WSL'] = 'FAILED_NOT_RUNNING'
        return $false
    }

    Write-Step 'Docker daemon is down; starting Docker Desktop (its WSL backend will start automatically)'

    # Prefer Docker Desktop's own lifecycle command when the installed version
    # exposes it. If that subcommand is unavailable, fall back to launching the
    # desktop executable. Both are non-destructive and idempotent.
    $desktopStarted = (Invoke-Native -FilePath 'docker' -Arguments @('desktop', 'start')) -eq 0
    if (-not $desktopStarted) {
        $desktopExe = Get-DockerDesktopExecutable
        if (-not $desktopExe) {
            Write-Bad 'Docker Desktop could not be located. Start it manually and retry.'
            $script:Status['Docker/WSL'] = 'FAILED_DESKTOP_NOT_FOUND'
            return $false
        }
        try {
            Start-Process -FilePath $desktopExe | Out-Null
            $desktopStarted = $true
        } catch {
            Write-Bad "Docker Desktop could not be started: $($_.Exception.Message)"
            $script:Status['Docker/WSL'] = 'FAILED_DESKTOP_START'
            return $false
        }
    }

    $ready = Wait-For -What 'Docker Desktop / WSL backend' -TimeoutSeconds $ReadyTimeoutSeconds -Test {
        Test-DockerDaemon
    }
    if (-not $ready) {
        $script:Status['Docker/WSL'] = 'FAILED_TIMEOUT'
        return $false
    }

    Write-Good 'Docker daemon available (Docker Desktop / WSL started as needed)'
    $script:Status['Docker/WSL'] = 'READY'
    return $true
}

function Get-EnvValue {
    <#
      One key out of the repository .env, without importing the whole file into
      this session's environment and without ever returning it to the console.
    #>
    param([string]$Name, [string]$Default = $null)
    $envFile = Join-Path $RepoRoot '.env'
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
            if ($line -match "^\s*$([regex]::Escape($Name))\s*=\s*(.+?)\s*$") {
                return $Matches[1]
            }
        }
    }
    return $Default
}

# --- process ownership -----------------------------------------------------
#
# Substring matching is not ownership. The first version of this looked for
# `*vite*` and `*uvicorn app.main:app*` anywhere in a command line, which would
# happily have adopted - and later terminated - another project's dev server,
# another checkout of this one, or a PowerShell window that merely had the word
# `vite` in its command text. On a machine that also runs Codex, Claude and
# other Node and Python workloads, that is not an acceptable way to decide what
# to kill.
#
# Ownership now requires **this repository**. Every rule below is anchored to
# `$RepoRoot`, so a second checkout at a different path is a different system
# and is left alone.
#
# `dot-sourced-ownership.ps1` holds the rules themselves, because
# `stop-cloudvision.ps1` must apply exactly the same ones - two copies of a
# safety check is one copy too many.

. (Join-Path $PSScriptRoot 'scripts\cloudvision-ownership.ps1')

function Start-Tracked {
    <#
      Start a component unless an equivalent one is already running, either
      because we started it or because the operator did.

      "Equivalent" means *owned by this repository and playing this role* - not
      "has a similar-looking command line".
    #>
    param(
        [string]$Name,
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [string]$Role
    )

    $existing = Get-TrackedProcess -Name $Name -RepoRoot $RepoRoot -RuntimeDir $RuntimeDir
    if ($existing) {
        Write-Good "$Name already running (pid $($existing.ProcessId))"
        # Rewrite the record even though nothing started. Records written by an
        # older version of this script carry no creation time, so they cannot
        # detect a reused process id; re-saving upgrades them in place rather
        # than leaving the weaker identity until the next restart.
        Save-TrackedProcess -Name $Name -Process $existing -Role $Role -RuntimeDir $RuntimeDir
        return $true
    }

    # Not tracked, but possibly running anyway - an operator's own terminal, or
    # a record we lost. Starting a second one would be the duplicate this script
    # exists to prevent; adopting someone else's would be far worse.
    $foreign = Find-OwnedProcess -Role $Role -RepoRoot $RepoRoot | Select-Object -First 1
    if ($foreign) {
        Write-Good "$Name already running (pid $($foreign.ProcessId), started outside this script)"
        Save-TrackedProcess -Name $Name -Process $foreign -Role $Role -RuntimeDir $RuntimeDir
        return $true
    }

    Write-Step "starting $Name"
    $proc = Start-Process -FilePath $FilePath -ArgumentList $Arguments `
        -WorkingDirectory $WorkingDirectory -PassThru -WindowStyle Hidden

    # Re-read it through CIM so the stored identity is the one ownership checks
    # will later compare against - including the creation time, which is what
    # makes a reused process id detectable.
    Start-Sleep -Milliseconds 300
    $started = Get-CimInstance Win32_Process -Filter "ProcessId = $($proc.Id)" -ErrorAction SilentlyContinue
    if ($started) {
        Save-TrackedProcess -Name $Name -Process $started -Role $Role -RuntimeDir $RuntimeDir
    }
    return $true
}

# --- readiness -------------------------------------------------------------

function Wait-For {
    <#
      Poll a condition until it is true. A timeout is a failure, never a
      shrug: the final status must not claim READY for something unproven.
    #>
    param([string]$What, [scriptblock]$Test, [int]$TimeoutSeconds = $ReadyTimeoutSeconds)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try { if (& $Test) { return $true } } catch { }
        Start-Sleep -Milliseconds 700
    }
    Write-Bad "$What did not become ready within ${TimeoutSeconds}s"
    return $false
}

function Test-HttpOk {
    param([string]$Url)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5
        return $response.StatusCode -ge 200 -and $response.StatusCode -lt 500
    } catch { return $false }
}

function Get-ContainerState {
    param([string]$Name)
    $result = Invoke-NativeText -FilePath 'docker' -Arguments @('inspect', '--format', '{{.State.Status}}', $Name)
    if ($result.ExitCode -ne 0 -or -not $result.Output) { return 'absent' }
    return ($result.Output -split "`n" | Select-Object -First 1).Trim()
}

function Start-CloudVisionContainer {
    <#
      Start an existing container, or create it through compose if it is absent.

      Never `compose up` over a container that already exists: for `cloudvision-e5`
      that would replace a working server (and its warm process) to adopt a
      declaration it predates.
    #>
    param([string]$ContainerName, [string]$ComposeService)

    switch (Get-ContainerState $ContainerName) {
        'running' { Write-Good "$ContainerName already running"; return $true }
        'absent' {
            Write-Step "creating $ContainerName via compose service '$ComposeService'"
            $code = Invoke-Native -FilePath 'docker' -Arguments @(
                'compose', '-f', (Join-Path $RepoRoot 'docker-compose.yml'), 'up', '-d', $ComposeService
            )
            return $code -eq 0
        }
        default {
            Write-Step "starting existing $ContainerName"
            return (Invoke-Native -FilePath 'docker' -Arguments @('start', $ContainerName)) -eq 0
        }
    }
}

# ===========================================================================
Write-Host ''
Write-Host 'CloudVision startup' -ForegroundColor Cyan
Write-Host "  repository: $RepoRoot" -ForegroundColor DarkGray
Write-Host ''

# --- 0. restart, if asked ---------------------------------------------------
#
# The default is *ensure running*: a healthy component is left exactly as it is.
# `-Restart` is the explicit "replace the running processes", for the case the
# default deliberately does not cover - code changed and the running backend is
# still serving the old module.
#
# It delegates to `stop-cloudvision.ps1` rather than stopping anything itself.
# That script already revalidates ownership immediately before signalling
# anything, escalates only within one process tree, and verifies the process
# actually exited; a second implementation of that here would be a second copy
# of the safety check that keeps this machine's Claude, Codex and other Node and
# Python workloads alive.
#
# `-KeepContainers`, always: PostgreSQL stays warm and E5 is never recreated.
# Restarting the application is not a reason to bounce a container carrying a
# 2.1 GB model cache.
if ($Restart) {
    Write-Step 'restart requested - stopping this repository''s processes first'
    $stopScript = Join-Path $RepoRoot 'stop-cloudvision.ps1'
    if (-not (Test-Path $stopScript)) {
        Write-Bad "cannot restart: $stopScript is missing"
        $global:LASTEXITCODE = 1
        return
    }

    & $stopScript -KeepContainers
    if ($LASTEXITCODE -ne 0) {
        # A component that refused to die is the one case where continuing is
        # worse than stopping: starting a second backend against the same port
        # produces a confusing half-running system, and the operator needs to
        # know which process would not exit.
        Write-Bad 'restart aborted: something this repository owns did not stop'
        Write-Note 'nothing was started. Investigate the process named above and retry.'
        $global:LASTEXITCODE = 1
        return
    }
    Write-Good 'previous processes stopped'
    Write-Host ''
}

# --- 1. prerequisites ------------------------------------------------------
if (-not (Test-Path $VenvPython)) {
    Write-Bad "backend virtualenv not found at backend\.venv - create it first"
    $global:LASTEXITCODE = 1
    return
}

if (-not (Start-DockerDaemon)) {
    $global:LASTEXITCODE = 1
    return
}

# --- 2. containers ---------------------------------------------------------
if (-not (Start-CloudVisionContainer -ContainerName 'cloudvision-db' -ComposeService 'db')) {
    Write-Bad 'could not start PostgreSQL'
    $global:LASTEXITCODE = 1
    return
}

$dbPort = Get-EnvValue -Name 'POSTGRES_HOST_PORT' -Default '5433'
$dbReady = Wait-For -What 'PostgreSQL' -Test {
    # The container's own healthcheck is the authority; it runs pg_isready.
    $health = Invoke-NativeText -FilePath 'docker' -Arguments @(
        'inspect', '--format', '{{.State.Health.Status}}', 'cloudvision-db'
    )
    if ($health.ExitCode -eq 0 -and $health.Output) { return $health.Output -eq 'healthy' }
    # No healthcheck configured: fall back to a real TCP connection.
    return (Test-NetConnection -ComputerName '127.0.0.1' -Port $dbPort `
        -WarningAction SilentlyContinue -InformationLevel Quiet)
}
$script:Status['PostgreSQL'] = if ($dbReady) { 'READY' } else { 'FAILED' }
if (-not $dbReady) { Write-Bad 'PostgreSQL never became healthy'; $global:LASTEXITCODE = 1; return }
Write-Good 'PostgreSQL healthy'

$e5Port = Get-EnvValue -Name 'EMBEDDING_HOST_PORT' -Default '8081'

if (-not (Start-CloudVisionContainer -ContainerName 'cloudvision-e5' -ComposeService 'embeddings')) {
    Write-Bad 'could not start the embedding service'
    $global:LASTEXITCODE = 1
    return
}

# Who owns the embedding container, and does its runtime match what is
# declared? Both answers come from one `docker inspect` document.
#
# **Ownership used to be read through a Go template and was always wrong.** The
# call was
#   docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}'
# and PowerShell strips those inner double quotes before `docker.exe` sees them,
# so the template arrived as `{{index .Config.Labels com.docker.compose.project}}`
# and Go parsed `com.docker...` as a function call:
#   template parsing error: template: :1: function "com" not defined
# That goes to stderr, which `Invoke-NativeText` discards, so the result was an
# empty string - indistinguishable from "no such label". A Compose-managed
# container was therefore reported as UNMANAGED_COMPATIBLE for as long as the
# check existed. The comment beside it claimed the container "carries no Compose
# labels", which was the conclusion drawn from the broken read rather than an
# observation.
#
# The fix is to stop shelling out a second time: the JSON below is already being
# fetched and parsed for the drift check, and reading a label off a parsed object
# cannot be defeated by argument quoting. The same reasoning was already written
# down for the drift fields; it simply had not been applied to ownership.
$e5Managed = ''
$e5Drift = @()
$e5Json = (Invoke-NativeText -FilePath 'docker' -Arguments @('inspect', 'cloudvision-e5')).Output
if ($e5Json) {
    $e5 = ($e5Json | ConvertFrom-Json)[0]
    $e5Managed = Get-LabelValue -Labels $e5.Config.Labels -Name 'com.docker.compose.project'
    $expectedImage = 'ghcr.io/huggingface/text-embeddings-inference:cpu-1.9'
    if ($e5.Config.Image -ne $expectedImage) {
        $e5Drift += "image: running='$($e5.Config.Image)' declared='$expectedImage'"
    }
    $cmd = ($e5.Config.Cmd -join ' ')
    if ($cmd -notlike '*intfloat/multilingual-e5-large-instruct*') {
        $e5Drift += "model: running='$cmd'"
    }
    $bound = $e5.HostConfig.PortBindings.'80/tcp'
    $boundPort = if ($bound) { $bound[0].HostPort } else { '' }
    if ("$boundPort" -ne "$e5Port") {
        $e5Drift += "port: running='$boundPort' declared='$e5Port'"
    }
    if ($e5.HostConfig.RestartPolicy.Name -ne 'unless-stopped') {
        $e5Drift += "restart policy: running='$($e5.HostConfig.RestartPolicy.Name)' declared='unless-stopped'"
    }
}
if ($e5Managed) {
    $script:Status['Embedding owner'] = "COMPOSE:$e5Managed"
} else {
    $script:Status['Embedding owner'] = 'UNMANAGED_COMPATIBLE'
}
foreach ($drift in $e5Drift) { Write-Note "  embedding drift - $drift" }
if ($e5Drift.Count -gt 0) {
    # Reported, deliberately not fatal and deliberately not auto-corrected.
    # Reconciling the restart policy means recreating the container, which
    # interrupts a working service; that is the owner's call, not this script's.
    $script:Status['Embedding drift'] = "DRIFT_$($e5Drift.Count)_NEEDS_OWNER_DECISION"
} elseif ($e5Json) {
    # Stated rather than left blank. "No drift line" and "the check did not run"
    # look identical in a summary, and only one of them is reassuring.
    $script:Status['Embedding drift'] = 'NONE'
}
$e5Ready = Wait-For -What 'Embedding service' -Test { Test-HttpOk "http://127.0.0.1:$e5Port/info" }
$script:Status['Embedding'] = if ($e5Ready) { 'READY' } else { 'FAILED' }
if (-not $e5Ready) { Write-Bad 'embedding service never answered'; $global:LASTEXITCODE = 1; return }
Write-Good 'Embedding service ready'

# --- 3. migrations ---------------------------------------------------------
Write-Step 'applying database migrations'
$migrated = (Invoke-Native -FilePath $VenvPython -Arguments @('-m', 'alembic', 'upgrade', 'head') `
    -WorkingDirectory $BackendDir) -eq 0
$script:Status['Migrations'] = if ($migrated) { 'APPLIED' } else { 'FAILED' }
if (-not $migrated) { Write-Bad 'alembic upgrade head failed'; $global:LASTEXITCODE = 1; return }
Write-Good 'Migrations applied'

# --- 4. backend ------------------------------------------------------------
$apiPort = Get-EnvValue -Name 'APP_PORT' -Default '8000'
Start-Tracked -Name 'backend' -FilePath $VenvPython `
    -Arguments @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', $apiPort) `
    -WorkingDirectory $BackendDir -Role 'backend' | Out-Null

$apiReady = Wait-For -What 'Backend' -Test { Test-HttpOk "http://127.0.0.1:$apiPort/api/health" }
$script:Status['Backend'] = if ($apiReady) { 'READY' } else { 'FAILED' }
if (-not $apiReady) { Write-Bad 'backend never answered /api/health'; $global:LASTEXITCODE = 1; return }
Write-Good 'Backend ready'

# --- 5. frontend -----------------------------------------------------------
if ($SkipFrontend) {
    $script:Status['Frontend'] = 'SKIPPED'
} else {
    # An *executable* npm, not whatever `Get-Command npm` resolves to first.
    #
    # On this machine that is `npm.ps1`, a PowerShell script, and
    # `Start-Process -FilePath ...npm.ps1` fails with "%1 is not a valid Win32
    # application". The failure was invisible for as long as a frontend was
    # already running and got adopted; `-Restart` stops the adopted one first,
    # which is what finally exposed it.
    $npm = Get-Command npm -All -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandType -eq 'Application' } |
        Select-Object -First 1
    if (-not $npm) {
        $script:Status['Frontend'] = 'UNAVAILABLE_NO_NPM'
        Write-Bad 'npm not found; skipping frontend'
    } else {
        Start-Tracked -Name 'frontend' -FilePath $npm.Source `
            -Arguments @('run', 'dev') -WorkingDirectory $FrontendDir -Role 'frontend' | Out-Null
        $feReady = Wait-For -What 'Frontend' -Test { Test-HttpOk 'http://localhost:5173' }
        $script:Status['Frontend'] = if ($feReady) { 'READY' } else { 'FAILED' }
        if ($feReady) {
            Write-Good 'Frontend ready'
            # Record the Vite process itself, not the `npm.cmd` shim that
            # launched it. The shim is a `cmd.exe`, which the ownership rules
            # deliberately refuse to claim - so a record naming it would fail
            # revalidation and the frontend could never be stopped again.
            $owned = Find-OwnedProcess -Role 'frontend' -RepoRoot $RepoRoot | Select-Object -First 1
            if ($owned) {
                Save-TrackedProcess -Name 'frontend' -Process $owned -Role 'frontend' -RuntimeDir $RuntimeDir
            }
        }
    }
}

# --- 6. scheduler ----------------------------------------------------------
# One scheduler. `Start-Tracked` refuses to start a second, including one an
# operator left running in their own terminal.
if ($SkipScheduler) {
    $script:Status['Scheduler'] = 'SKIPPED'
} else {
    Start-Tracked -Name 'scheduler' -FilePath $VenvPython `
        -Arguments @('-m', 'app.jobs.cloudvision_scheduler') `
        -WorkingDirectory $BackendDir -Role 'scheduler' | Out-Null
    Start-Sleep -Milliseconds 1200
    $sched = Get-TrackedProcess -Name 'scheduler' -RepoRoot $RepoRoot
    $script:Status['Scheduler'] = if ($sched) { 'RUNNING' } else { 'FAILED' }
    if ($sched) { Write-Good "Scheduler running (pid $($sched.ProcessId))" }
}

# --- 7. domain job status --------------------------------------------------
# Reported from configuration, the same way the scheduler decides it.
$exportDir = Join-Path $RepoRoot (Get-EnvValue -Name 'WHATSAPP_EXPORT_DIR' -Default 'input-export')
$script:Status['ServiceNow job'] = if ((Get-EnvValue -Name 'SERVICENOW_URL')) { 'ENABLED' } else { 'DISABLED_NOT_CONFIGURED' }
$script:Status['WhatsApp job'] = if (Test-Path $exportDir) { 'ENABLED' } else { 'DISABLED_NO_EXPORT_DIR' }
# The backend exposes whether Grafana DCI is configured. Check it only after
# the scheduler and API are ready. A published snapshot alone does not prove
# that the scheduler is still running; report both conditions together.
# An unavailable endpoint is informational, not a reason to fail startup.
if ($script:Status['Scheduler'] -eq 'SKIPPED') {
    $script:Status['Grafana job'] = 'SKIPPED'
} elseif ($script:Status['Scheduler'] -ne 'RUNNING') {
    $script:Status['Grafana job'] = 'FAILED_SCHEDULER'
} else {
    try {
        $dciTopology = Invoke-RestMethod -Uri "http://127.0.0.1:$apiPort/api/dci/topology" -TimeoutSec 5
        if ($null -eq $dciTopology.source -or $null -eq $dciTopology.source.configured) {
            $script:Status['Grafana job'] = 'UNVERIFIED_API'
        } elseif ($dciTopology.source.configured -eq $true) {
            $script:Status['Grafana job'] = 'ENABLED'
        } else {
            $script:Status['Grafana job'] = 'DISABLED_NOT_CONFIGURED'
        }
    } catch {
        $script:Status['Grafana job'] = 'UNVERIFIED_API'
    }
}

# --- final -----------------------------------------------------------------
Write-Host ''
Write-Host 'CloudVision startup' -ForegroundColor Cyan
$failed = $false
foreach ($entry in $script:Status.GetEnumerator()) {
    $colour = switch -Wildcard ($entry.Value) {
        'READY'     { 'Green' }
        'RUNNING'   { 'Green' }
        'APPLIED'   { 'Green' }
        'ENABLED'   { 'Green' }
        'DISABLED*' { 'DarkGray' }
        'SKIPPED'   { 'DarkGray' }
        # Healthy: the container is owned by this repository's Compose project
        # and its runtime matches what is declared.
        'COMPOSE:*'  { 'Green' }
        'NONE'       { 'Green' }
        # Informational states. Drift and unmanaged-but-compatible ownership are
        # facts an operator should see, not reasons to fail a startup that
        # otherwise reached every component.
        'UNVERIFIED*' { 'Yellow' }
        'UNMANAGED*' { 'Yellow' }
        'DRIFT_*'    { 'Yellow' }
        # Anything this switch does not recognise is a failure by default, which
        # is why every new status value must be added here deliberately.
        default     { 'Red' }
    }
    # Only red is a failure. Yellow is something to know about.
    if ($colour -eq 'Red') { $failed = $true }
    Write-Host ('  {0,-16} {1}' -f $entry.Key, $entry.Value) -ForegroundColor $colour
}
Write-Host ''

if ($failed) {
    $global:LASTEXITCODE = 1
    return
}

# VS Code's Run button dot-sources PowerShell files. Returning keeps the
# integrated terminal alive; `$LASTEXITCODE` preserves a machine-readable result.
$global:LASTEXITCODE = 0
return