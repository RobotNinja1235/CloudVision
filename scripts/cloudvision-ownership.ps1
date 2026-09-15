<#
.SYNOPSIS
    Deciding which processes belong to this CloudVision checkout.

.DESCRIPTION
    Dot-sourced by start-cloudvision.ps1 and stop-cloudvision.ps1 so both apply
    exactly the same rules. Two copies of a safety check is one copy too many:
    the version that adopts and the version that terminates must never be able
    to disagree about what "ours" means.

    **Substring matching is not ownership.** The rejected first version looked
    for `*vite*` or `*uvicorn app.main:app*` anywhere in a command line. That
    matches another project's dev server, a second checkout of this one, and a
    PowerShell window whose command text merely mentions Vite - all of which it
    would then have been willing to kill. On a machine that also runs Codex,
    Claude and unrelated Node and Python work, that is not acceptable.

    Ownership here requires three things to agree:

      1. the process is running an executable, or a script, **inside this
         repository root** - a second checkout elsewhere is a different system;
      2. its command line carries the role's own marker;
      3. for a tracked process, its creation time matches what was recorded -
         which is what makes a reused process id detectable rather than fatal.

    When ownership cannot be proven the answer is "not ours", and nothing is
    adopted and nothing is stopped. That direction is deliberate: failing to
    stop our own process is a visible annoyance, while stopping somebody else's
    is data loss in another program.
#>

Set-StrictMode -Version Latest

#: The roles this repository owns, and what proves each one.
#:
#: `CommandMarkers` are matched against the command line *in addition to* the
#: repository-path requirement, never instead of it. The scheduler lists both
#: entry points because they are one logical scheduler: the compatibility
#: wrapper delegates to the canonical module, so a process started either way
#: must be recognised as the same ownership class (R10).
$script:CloudVisionRoles = @{
    backend   = @{
        CommandMarkers = @('uvicorn', 'app.main:app')
        RequireAll     = $true
    }
    scheduler = @{
        CommandMarkers = @('app.jobs.cloudvision_scheduler', 'app.jobs.servicenow_sync_scheduler')
        RequireAll     = $false
    }
    frontend  = @{
        CommandMarkers = @('vite')
        RequireAll     = $true
    }
}

function Get-NormalizedPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    return ($Path -replace '/', '\').TrimEnd('\').ToLowerInvariant()
}

function Test-PathInsideRepository {
    <#
      Whether a path lies inside the repository root.

      Compared as normalized, lower-cased, backslash-separated text with a
      trailing separator on the root, so `C:\Repo2` is never mistaken for a
      child of `C:\Repo`.
    #>
    param([string]$Candidate, [string]$RepoRoot)

    $root = Get-NormalizedPath $RepoRoot
    $path = Get-NormalizedPath $Candidate
    if (-not $root -or -not $path) { return $false }
    return $path -eq $root -or $path.StartsWith($root + '\')
}

function Test-ProcessOwnedByRepository {
    <#
      Whether this process belongs to this checkout, in this role.

      Both halves are required. The repository half is what stops another
      project's Vite or another checkout's Uvicorn from being adopted; the role
      half is what keeps the backend and the scheduler - which share an
      executable - apart.
    #>
    param($Process, [string]$Role, [string]$RepoRoot)

    if (-not $Process) { return $false }
    if (-not $script:CloudVisionRoles.ContainsKey($Role)) { return $false }

    $commandLine = ''
    $executable = ''
    try { $commandLine = [string]$Process.CommandLine } catch { $commandLine = '' }
    try { $executable = [string]$Process.ExecutablePath } catch { $executable = '' }
    if (-not $commandLine) { return $false }

    # 1. This repository. Either the program itself lives here (the venv
    #    interpreter, node from frontend\node_modules) or the repository path
    #    appears in the arguments. A command line that merely *mentions* a role
    #    marker without naming this repository is somebody else's.
    $normalizedCommand = Get-NormalizedPath $commandLine
    $normalizedRoot = Get-NormalizedPath $RepoRoot
    $insideRepository = (Test-PathInsideRepository -Candidate $executable -RepoRoot $RepoRoot) -or
                        ($normalizedCommand -like "*$normalizedRoot\*")
    if (-not $insideRepository) { return $false }

    # 2. The role's own markers.
    $spec = $script:CloudVisionRoles[$Role]
    $matched = @($spec.CommandMarkers | Where-Object { $commandLine -like "*$_*" })
    if ($spec.RequireAll) {
        if ($matched.Count -ne $spec.CommandMarkers.Count) { return $false }
    } elseif ($matched.Count -eq 0) {
        return $false
    }

    # 3. A shell that merely has the text on its command line is not the
    #    component. `powershell -Command "... vite ..."` is a caller, not a
    #    server.
    $leaf = ''
    try { $leaf = [string]$Process.Name } catch { $leaf = '' }
    if ($leaf -match '^(powershell|pwsh|cmd|conhost|wt|windowsterminal)\.exe$') { return $false }

    return $true
}

function Find-OwnedProcess {
    <#
      Every running process this repository owns in the given role.
    #>
    param([string]$Role, [string]$RepoRoot)

    return @(
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object { Test-ProcessOwnedByRepository -Process $_ -Role $Role -RepoRoot $RepoRoot }
    )
}

function Get-RecordPath {
    param([string]$Name, [string]$RuntimeDir)
    return Join-Path $RuntimeDir "$Name.pid"
}

function Save-TrackedProcess {
    <#
      Record enough identity to recognise this exact process later.

      `CreationDate` is the field that matters: process ids are reused, and a
      record holding only a number is how a cleanup script comes to terminate an
      unrelated program that inherited it.
    #>
    param([string]$Name, $Process, [string]$Role, [string]$RuntimeDir)

    if (-not (Test-Path $RuntimeDir)) {
        New-Item -ItemType Directory -Path $RuntimeDir | Out-Null
    }
    $created = $null
    try { $created = ([datetime]$Process.CreationDate).ToString('o') } catch { $created = $null }

    @{
        ProcessId    = [int]$Process.ProcessId
        Role         = $Role
        CreationDate = $created
        CommandLine  = [string]$Process.CommandLine
        RecordedAt   = (Get-Date).ToString('o')
    } | ConvertTo-Json | Set-Content -Path (Get-RecordPath -Name $Name -RuntimeDir $RuntimeDir) -Encoding utf8
}

function Get-TrackedProcess {
    <#
      The recorded process, but only if it is still that process.

      Returns `$null` for a missing record, a stale record, a process that has
      exited, a process id that has been reused, and a process that no longer
      satisfies the ownership rules. Every one of those means "do not touch it".
    #>
    param([string]$Name, [string]$RepoRoot, [string]$RuntimeDir = $null)

    if (-not $RuntimeDir) { $RuntimeDir = Join-Path $RepoRoot '.runtime' }
    $path = Get-RecordPath -Name $Name -RuntimeDir $RuntimeDir
    if (-not (Test-Path $path)) { return $null }

    try { $record = Get-Content $path -Raw | ConvertFrom-Json } catch { return $null }

    # Records written by an older version of these scripts have different
    # fields, and under StrictMode reading an absent property throws. A record
    # this function cannot read is simply not a claim of ownership.
    $field = {
        param($Object, [string]$PropertyName)
        if ($Object.PSObject.Properties.Name -contains $PropertyName) {
            return $Object.$PropertyName
        }
        return $null
    }

    $recordedId = & $field $record 'ProcessId'
    if (-not $recordedId) { return $null }

    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $recordedId" -ErrorAction SilentlyContinue
    if (-not $proc) { return $null }

    # The reused-pid check. If the recorded creation time and the live one
    # disagree, this is a different program that happens to hold the number.
    #
    # A record with no creation time cannot make this check, so it does not get
    # the benefit of the doubt on identity alone - the ownership rules below
    # still have to pass, which is what actually protects an unrelated process.
    $recordedCreated = & $field $record 'CreationDate'
    if ($recordedCreated) {
        $liveCreated = $null
        try { $liveCreated = ([datetime]$proc.CreationDate).ToString('o') } catch { $liveCreated = $null }
        if (-not $liveCreated -or $liveCreated -ne $recordedCreated) { return $null }
    }

    $recordedRole = & $field $record 'Role'
    $role = if ($recordedRole) { [string]$recordedRole } else { $Name }
    if (-not (Test-ProcessOwnedByRepository -Process $proc -Role $role -RepoRoot $RepoRoot)) {
        return $null
    }

    return $proc
}
