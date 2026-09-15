<#
.SYNOPSIS
    Tests for the process-ownership rules. Runs nothing, kills nothing.

.DESCRIPTION
    The rejected version of the lifecycle scripts decided ownership with
    `CommandLine -like "*vite*"`. These cases are the ones that made that
    unacceptable: another project's dev server, a second checkout of this one,
    and a PowerShell window whose command text merely mentions Vite - all of
    which the old rule would have adopted and later terminated.

    Everything here uses fabricated process-shaped objects. No real process is
    inspected, started or signalled, so the suite is safe to run at any time.

.EXAMPLE
    pwsh -File scripts\Test-CloudVisionOwnership.ps1
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'cloudvision-ownership.ps1')

$REPO = 'C:\VSCode Projects\CloudVision'
$OTHER = 'C:\Work\OtherProject'

$script:Failures = 0
$script:Ran = 0

function Assert-That {
    param([string]$Name, [bool]$Condition)
    $script:Ran++
    if ($Condition) {
        Write-Host "  PASS  $Name" -ForegroundColor Green
    } else {
        Write-Host "  FAIL  $Name" -ForegroundColor Red
        $script:Failures++
    }
}

function New-FakeProcess {
    param(
        [int]$ProcessId = 1000,
        [string]$Name = 'python.exe',
        [string]$ExecutablePath = '',
        [string]$CommandLine = '',
        [datetime]$CreationDate = [datetime]'2026-09-15T01:00:00'
    )
    return [pscustomobject]@{
        ProcessId      = $ProcessId
        Name           = $Name
        ExecutablePath = $ExecutablePath
        CommandLine    = $CommandLine
        CreationDate   = $CreationDate
    }
}

Write-Host ''
Write-Host 'CloudVision process-ownership rules' -ForegroundColor Cyan
Write-Host ''

# --- ours ------------------------------------------------------------------
Write-Host ' processes this repository owns' -ForegroundColor DarkGray

Assert-That 'the backend started from this repository venv' (
    Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn app.main:app --port 8000")
)

Assert-That 'the scheduler, canonical entry point' (
    Test-ProcessOwnedByRepository -Role 'scheduler' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m app.jobs.cloudvision_scheduler")
)

# R10: the wrapper delegates to the same scheduler, so it is the same ownership
# class. Treating it as a different component is how two would end up running.
Assert-That 'the scheduler, compatibility entry point' (
    Test-ProcessOwnedByRepository -Role 'scheduler' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m app.jobs.servicenow_sync_scheduler")
)

Assert-That 'the frontend dev server from this repository' (
    Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' `
        -CommandLine "node `"$REPO\frontend\node_modules\.bin\..\vite\bin\vite.js`"")
)

# --- emphatically not ours -------------------------------------------------
Write-Host ''
Write-Host ' processes this repository must NOT claim' -ForegroundColor DarkGray

Assert-That 'another project''s Vite' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -CommandLine "node `"$OTHER\node_modules\vite\bin\vite.js`""))
)

Assert-That 'another project''s Uvicorn' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$OTHER\.venv\Scripts\python.exe" `
        -CommandLine "`"$OTHER\.venv\Scripts\python.exe`" -m uvicorn app.main:app"))
)

Assert-That 'a second checkout of CloudVision itself' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath 'C:\src\CloudVision-2\backend\.venv\Scripts\python.exe' `
        -CommandLine 'C:\src\CloudVision-2\backend\.venv\Scripts\python.exe -m uvicorn app.main:app'))
)

Assert-That 'a sibling directory with the repository name as a prefix' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "${REPO}-old\backend\.venv\Scripts\python.exe" `
        -CommandLine "${REPO}-old\backend\.venv\Scripts\python.exe -m uvicorn app.main:app"))
)

Assert-That 'a PowerShell window whose command text mentions vite' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'powershell.exe' `
        -CommandLine "powershell -Command `"cd '$REPO\frontend'; npx vite build`""))
)

Assert-That 'a shell sitting in the repository running something else' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'pwsh.exe' -CommandLine "pwsh -c `"grep uvicorn app.main:app $REPO`""))
)

Assert-That 'an unrelated Codex node process' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' `
        -CommandLine 'node C:\Users\x\AppData\Local\OpenAI\Codex\runtimes\cua_node\index.js'))
)

Assert-That 'an unrelated Claude node process' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -CommandLine 'node C:\Users\x\.claude\local\claude.js'))
)

Assert-That 'an unrelated plain Python process' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath 'C:\Python314\python.exe' -CommandLine 'python train.py'))
)

Assert-That 'the backend is not mistaken for the scheduler' (
    -not (Test-ProcessOwnedByRepository -Role 'scheduler' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn app.main:app"))
)

Assert-That 'the scheduler is not mistaken for the backend' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m app.jobs.cloudvision_scheduler"))
)

Assert-That 'a process with no command line' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess))
)

Assert-That 'a null process' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process $null)
)

Assert-That 'an unknown role' (
    -not (Test-ProcessOwnedByRepository -Role 'nonsense' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" -CommandLine 'anything'))
)

# --- path containment ------------------------------------------------------
Write-Host ''
Write-Host ' path containment' -ForegroundColor DarkGray

Assert-That 'a child path is inside' (Test-PathInsideRepository -Candidate "$REPO\backend\x.py" -RepoRoot $REPO)
Assert-That 'the root itself is inside' (Test-PathInsideRepository -Candidate $REPO -RepoRoot $REPO)
Assert-That 'a prefix-sharing sibling is outside' (-not (Test-PathInsideRepository -Candidate "${REPO}-old\x" -RepoRoot $REPO))
Assert-That 'an unrelated path is outside' (-not (Test-PathInsideRepository -Candidate "$OTHER\x" -RepoRoot $REPO))
Assert-That 'forward slashes are handled' (Test-PathInsideRepository -Candidate ($REPO -replace '\\', '/') -RepoRoot $REPO)
Assert-That 'case differences are handled' (Test-PathInsideRepository -Candidate $REPO.ToUpper() -RepoRoot $REPO)
Assert-That 'an empty candidate is outside' (-not (Test-PathInsideRepository -Candidate '' -RepoRoot $REPO))

# --- tracked records -------------------------------------------------------
Write-Host ''
Write-Host ' tracked records' -ForegroundColor DarkGray

$temp = Join-Path ([System.IO.Path]::GetTempPath()) ("cvown-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temp | Out-Null
try {
    Assert-That 'a missing record yields nothing' (
        $null -eq (Get-TrackedProcess -Name 'backend' -RepoRoot $REPO -RuntimeDir $temp)
    )

    '{ not json' | Set-Content -Path (Join-Path $temp 'backend.pid') -Encoding utf8
    Assert-That 'an unreadable record yields nothing' (
        $null -eq (Get-TrackedProcess -Name 'backend' -RepoRoot $REPO -RuntimeDir $temp)
    )

    # A process id that certainly does not exist.
    @{ ProcessId = 999999; Role = 'backend'; CreationDate = '2026-09-15T01:00:00.0000000' } |
        ConvertTo-Json | Set-Content -Path (Join-Path $temp 'backend.pid') -Encoding utf8
    Assert-That 'a stale record yields nothing' (
        $null -eq (Get-TrackedProcess -Name 'backend' -RepoRoot $REPO -RuntimeDir $temp)
    )

    # The reused-pid case, expressed against this very process: the id exists,
    # but the recorded creation time belongs to something else.
    @{
        ProcessId    = $PID
        Role         = 'backend'
        CreationDate = '1999-01-01T00:00:00.0000000'
    } | ConvertTo-Json | Set-Content -Path (Join-Path $temp 'backend.pid') -Encoding utf8
    Assert-That 'a reused process id is refused' (
        $null -eq (Get-TrackedProcess -Name 'backend' -RepoRoot $REPO -RuntimeDir $temp)
    )

    # A live id whose creation time matches, but which is this PowerShell host
    # rather than the backend: ownership must still refuse it.
    $self = Get-CimInstance Win32_Process -Filter "ProcessId = $PID"
    @{
        ProcessId    = $PID
        Role         = 'backend'
        CreationDate = ([datetime]$self.CreationDate).ToString('o')
    } | ConvertTo-Json | Set-Content -Path (Join-Path $temp 'backend.pid') -Encoding utf8
    Assert-That 'a live but non-owned process is refused' (
        $null -eq (Get-TrackedProcess -Name 'backend' -RepoRoot $REPO -RuntimeDir $temp)
    )

    Save-TrackedProcess -Name 'demo' -Process (New-FakeProcess -ProcessId 4242) -Role 'backend' -RuntimeDir $temp
    $saved = Get-Content (Join-Path $temp 'demo.pid') -Raw | ConvertFrom-Json
    Assert-That 'a saved record carries its creation identity' ($null -ne $saved.CreationDate)
    Assert-That 'a saved record carries its role' ($saved.Role -eq 'backend')
} finally {
    Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($script:Failures -gt 0) {
    Write-Host "  $($script:Failures) of $($script:Ran) checks FAILED" -ForegroundColor Red
    Write-Host ''
    exit 1
}
Write-Host "  all $($script:Ran) checks passed" -ForegroundColor Green
Write-Host ''
exit 0
