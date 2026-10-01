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

# --- F05: a filename is not an argument ------------------------------------
Write-Host ''
Write-Host ' F05: role words inside filenames and arguments' -ForegroundColor DarkGray

# The exact case an independent review reproduced against the previous rule.
# It passed because the command line contained the repository path *and* the
# four letters "vite" - both of them inside the name of a text file.
Assert-That 'Notepad editing a repository file named notes-vite.txt' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'notepad.exe' -ExecutablePath 'C:\Windows\System32\notepad.exe' `
        -CommandLine "`"C:\Windows\System32\notepad.exe`" `"$REPO\notes-vite.txt`""))
)

Assert-That 'any editor opening any repository file' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'notepad.exe' -ExecutablePath 'C:\Windows\System32\notepad.exe' `
        -CommandLine "`"C:\Windows\System32\notepad.exe`" `"$REPO\backend\app\main.py`""))
)

Assert-That 'an unrelated node script whose argument names the repository and vite' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -ExecutablePath 'C:\Program Files\nodejs\node.exe' `
        -CommandLine "`"node`" `"$OTHER\tool.js`" --note `"$REPO vite`""))
)

Assert-That 'node running a repository file that is not the Vite launcher' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -ExecutablePath 'C:\Program Files\nodejs\node.exe' `
        -CommandLine "`"node`" `"$REPO\frontend\scripts\check-visual-parity.mjs`""))
)

Assert-That 'the system Python running the backend command line' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath 'C:\Python314\python.exe' `
        -CommandLine "`"C:\Python314\python.exe`" -m uvicorn app.main:app --port 8000"))
)

Assert-That 'this venv Python running something that is not the backend' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m pytest -k uvicorn"))
)

Assert-That 'a module name that appears as a value rather than after -m' (
    -not (Test-ProcessOwnedByRepository -Role 'scheduler' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m pytest --log app.jobs.cloudvision_scheduler"))
)

Assert-That 'the real frontend command line, with its .bin\..\ indirection' (
    Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -ExecutablePath 'C:\Program Files\nodejs\node.exe' `
        -CommandLine "`"node`"   `"$REPO\frontend\node_modules\.bin\\..\vite\bin\vite.js`"")
)

Assert-That 'the frontend launched through the plain vite.js path' (
    Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -ExecutablePath 'C:\Program Files\nodejs\node.exe' `
        -CommandLine "`"node`" `"$REPO\frontend\node_modules\vite\bin\vite.js`" --host")
)

# --- F05 round two: what the interpreter actually executes -------------------
Write-Host ''
Write-Host ' F05: the invocation, not tokens that look like one' -ForegroundColor DarkGray

# An independent review supplied both of these. Each contains every token the
# previous rule looked for, and runs none of them: everything after a script
# path is the *script's* argv.
Assert-That 'this venv Python running another script that mentions -m uvicorn' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" " +
            "C:\Other\worker.py -- -m uvicorn app.main:app")))
)

Assert-That 'Node running another script handed our Vite path as a value' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -ExecutablePath 'C:\Program Files\nodejs\node.exe' `
        -CommandLine ("`"node`" C:\Other\worker.js --input " +
            "`"$REPO\frontend\node_modules\vite\bin\vite.js`"")))
)

Assert-That 'Node preloading our Vite before running another script' (
    -not (Test-ProcessOwnedByRepository -Role 'frontend' -RepoRoot $REPO -Process (New-FakeProcess `
        -Name 'node.exe' -ExecutablePath 'C:\Program Files\nodejs\node.exe' `
        -CommandLine ("`"node`" -r `"$REPO\frontend\node_modules\vite\bin\vite.js`" " +
            "C:\Other\worker.js")))
)

Assert-That 'python -c with our module in the trailing arguments' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -c `"import x`" " +
            "-m uvicorn app.main:app")))
)

Assert-That 'a scheduler module name after a script path' (
    -not (Test-ProcessOwnedByRepository -Role 'scheduler' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" tools.py " +
            "-m app.jobs.cloudvision_scheduler")))
)

# And the real invocations still pass, including interpreter flags before -m.
Assert-That 'the backend with interpreter flags before -m' (
    Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -u -m uvicorn app.main:app")
)

Assert-That 'the backend with -X before -m' (
    Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -X utf8 -m uvicorn " +
            "app.main:app --port 8000"))
)

# --- F05 round three: which application uvicorn is actually serving ----------
Write-Host ''
Write-Host ' F05: the application, not a token that spells one' -ForegroundColor DarkGray

# The review's third case. Everything the previous rule asked for is true: this
# checkout's interpreter, a real `-m uvicorn`, and `app.main:app` present in
# argv. It serves `other.main:app`; the token is the value of `--root-path`.
Assert-That 'this venv uvicorn serving another app with ours as an option value' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn other.main:app " +
            "--root-path app.main:app")))
)

Assert-That 'the same with an inline --root-path=app.main:app' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn other.main:app " +
            "--root-path=app.main:app")))
)

Assert-That 'our app named only as a --reload-dir value' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn other.main:app " +
            "--reload --reload-dir app.main:app")))
)

Assert-That 'uvicorn with no application at all' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine "`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn --port 8000"))
)

# Refusing to guess. An option this parser does not know could take a value or
# not, and either assumption can be made to produce a wrong answer, so the
# answer is "not ours" and the operator stops the process themselves.
Assert-That 'an unrecognised uvicorn option makes ownership unprovable' (
    -not (Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn " +
            "--future-option x app.main:app")))
)

# And the real shapes still pass, in every order the CLI accepts.
Assert-That 'our app before its options' (
    Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn app.main:app " +
            "--host 127.0.0.1 --port 8000 --reload"))
)

Assert-That 'our app after its options' (
    Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn --port 8000 " +
            "--root-path /api app.main:app"))
)

Assert-That 'our app with a boolean flag between the options' (
    Test-ProcessOwnedByRepository -Role 'backend' -RepoRoot $REPO -Process (New-FakeProcess `
        -ExecutablePath "$REPO\backend\.venv\Scripts\python.exe" `
        -CommandLine ("`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn --no-access-log " +
            "--factory app.main:app"))
)

# --- uvicorn argument parsing ------------------------------------------------
Write-Host ''
Write-Host ' uvicorn argument parsing' -ForegroundColor DarkGray

Assert-That 'the positional is the app when it comes first' (
    (Get-UvicornApp -Argv @('app.main:app', '--port', '8000')) -eq 'app.main:app'
)
Assert-That 'an option value is never the app' (
    (Get-UvicornApp -Argv @('other.main:app', '--root-path', 'app.main:app')) -eq 'other.main:app'
)
Assert-That 'an inline option value is never the app' (
    (Get-UvicornApp -Argv @('other.main:app', '--root-path=app.main:app')) -eq 'other.main:app'
)
Assert-That 'a boolean flag does not consume the app' (
    (Get-UvicornApp -Argv @('--reload', 'app.main:app')) -eq 'app.main:app'
)
Assert-That 'a value option does consume the token after it' (
    (Get-UvicornApp -Argv @('--port', '8000', 'app.main:app')) -eq 'app.main:app'
)
Assert-That 'everything after -- is the app' (
    (Get-UvicornApp -Argv @('--port', '8000', '--', 'app.main:app')) -eq 'app.main:app'
)
Assert-That 'an unknown option refuses rather than guesses' (
    (Get-UvicornApp -Argv @('--future-option', 'x', 'app.main:app')) -eq ''
)
Assert-That 'no positional is no app' ((Get-UvicornApp -Argv @('--port', '8000')) -eq '')

Assert-That 'module arguments exclude python and the module itself' (
    (Get-ModuleArguments -Argv @('python', '-u', '-m', 'uvicorn', 'app.main:app', '--port', '8000')) `
        -join ' ' -eq 'app.main:app --port 8000'
)
Assert-That 'a script invocation has no module arguments' (
    @(Get-ModuleArguments -Argv @('python', 'worker.py', '-m', 'uvicorn', 'app.main:app')).Count -eq 0
)
Assert-That 'an interpreter option value does not hide the module' (
    @(Get-ModuleArguments -Argv @('python', '-X', 'utf8', '-m', 'uvicorn', 'app.main:app')) `
        -join ' ' -eq 'app.main:app'
)

# --- invocation parsing ------------------------------------------------------
Write-Host ''
Write-Host ' invocation parsing' -ForegroundColor DarkGray

$py = Get-PythonInvocation -Argv @('python', '-m', 'uvicorn', 'app.main:app')
Assert-That 'python -m is a module invocation' ($py.Mode -eq 'module' -and $py.Target -eq 'uvicorn')

$py2 = Get-PythonInvocation -Argv @('python', 'worker.py', '--', '-m', 'uvicorn')
Assert-That 'python script.py is a script invocation' (
    $py2.Mode -eq 'script' -and $py2.Target -eq 'worker.py'
)

$py3 = Get-PythonInvocation -Argv @('python', '-W', 'ignore', '-m', 'pkg')
Assert-That 'a value-taking option does not hide the module' (
    $py3.Mode -eq 'module' -and $py3.Target -eq 'pkg'
)

$py4 = Get-PythonInvocation -Argv @('python', '-c', 'print(1)', '-m', 'uvicorn')
Assert-That 'python -c is a command invocation' ($py4.Mode -eq 'command')

$node = Get-NodeInvocation -Argv @('node', 'C:\a\b.js', '--input', 'C:\c\d.js')
Assert-That 'node runs its first non-option argument' (
    $node.Mode -eq 'script' -and $node.Target -eq 'C:\a\b.js'
)

$node2 = Get-NodeInvocation -Argv @('node', '--max-old-space-size=4096', 'C:\a\b.js')
Assert-That 'an --opt=value option is self-contained' (
    $node2.Mode -eq 'script' -and $node2.Target -eq 'C:\a\b.js'
)

$node3 = Get-NodeInvocation -Argv @('node', '-e', 'console.log(1)')
Assert-That 'node -e runs no script' ($node3.Mode -eq 'command')

# --- command-line parsing ---------------------------------------------------
Write-Host ''
Write-Host ' command-line parsing' -ForegroundColor DarkGray

$argv = @(ConvertTo-CommandArgv -CommandLine "`"C:\Program Files\nodejs\node.exe`" `"C:\a b\x.js`" --flag value")
Assert-That 'a quoted program path is one argument' ($argv[0] -eq 'C:\Program Files\nodejs\node.exe')
Assert-That 'a quoted argument with a space is one argument' ($argv[1] -eq 'C:\a b\x.js')
Assert-That 'the remaining arguments are separate' ($argv.Count -eq 4 -and $argv[3] -eq 'value')

$argv2 = @(ConvertTo-CommandArgv -CommandLine 'python  -m   uvicorn   app.main:app')
Assert-That 'runs of whitespace do not produce empty arguments' ($argv2.Count -eq 4)
Assert-That 'an empty command line yields no arguments' (
    @(ConvertTo-CommandArgv -CommandLine '').Count -eq 0
)

Assert-That '-m adjacency is required' (
    -not (Test-ModuleInvocation -Argv @('python', '-m', 'pytest', 'uvicorn') -Modules @('uvicorn'))
)
Assert-That '-m adjacency is recognised' (
    Test-ModuleInvocation -Argv @('python', '-m', 'uvicorn', 'app.main:app') -Modules @('uvicorn')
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

    # What it *is*, not only when it started. A record that binds the image and
    # the executable can tell "our backend" from "something else that inherited
    # the number and happens to have started at the same moment".
    Assert-That 'a saved record carries its image' ($saved.PSObject.Properties.Name -contains 'Image')
    Assert-That 'a saved record carries its executable' (
        $saved.PSObject.Properties.Name -contains 'ExecutablePath'
    )

    $self = Get-CimInstance Win32_Process -Filter "ProcessId = $PID"
    @{
        ProcessId      = $PID
        Role           = 'backend'
        CreationDate   = ([datetime]$self.CreationDate).ToString('o')
        Image          = 'python.exe'
        ExecutablePath = "$REPO\backend\.venv\Scripts\python.exe"
    } | ConvertTo-Json | Set-Content -Path (Join-Path $temp 'backend.pid') -Encoding utf8
    Assert-That 'a record whose recorded image disagrees with the live one is refused' (
        $null -eq (Get-TrackedProcess -Name 'backend' -RepoRoot $REPO -RuntimeDir $temp)
    )

    # Assert-StillOwned is what every termination signal now goes through, so
    # it must refuse exactly what Get-TrackedProcess refuses.
    Assert-That 'Assert-StillOwned refuses a process that is not ours' (
        $null -eq (Assert-StillOwned -Name 'backend' -RepoRoot $REPO -RuntimeDir $temp)
    )
    Assert-That 'Assert-StillOwned refuses a missing record' (
        $null -eq (Assert-StillOwned -Name 'never-recorded' -RepoRoot $REPO -RuntimeDir $temp)
    )
} finally {
    Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
}

# --- reparse points ---------------------------------------------------------
Write-Host ''
Write-Host ' reparse points' -ForegroundColor DarkGray

$linkRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("cvlink-" + [guid]::NewGuid().ToString('N'))
$outside = Join-Path ([System.IO.Path]::GetTempPath()) ("cvout-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $linkRoot | Out-Null
New-Item -ItemType Directory -Path $outside | Out-Null
try {
    $junction = Join-Path $linkRoot 'escape'
    $made = $false
    try {
        New-Item -ItemType Junction -Path $junction -Target $outside -ErrorAction Stop | Out-Null
        $made = $true
    } catch {
        # Creating a reparse point can require privileges this account lacks.
    }
    if ($made) {
        Assert-That 'a junction pointing outside the root is outside it' (
            -not (Test-PathInsideRepository -Candidate (Join-Path $junction 'x.txt') -RepoRoot $linkRoot)
        )
        Assert-That 'the junction itself resolves to its target' (
            (Resolve-RealPath $junction) -eq (Get-NormalizedPath $outside)
        )
    } else {
        Write-Host '  SKIP  junction containment (no privilege to create a reparse point)' -ForegroundColor DarkYellow
    }
} finally {
    Remove-Item $linkRoot -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item $outside -Recurse -Force -ErrorAction SilentlyContinue
}

# --- service endpoint -------------------------------------------------------
#
# Ownership proves a process is this checkout's. It does not prove it is the
# *main* service: a temporary uvicorn on 8001 and a second Vite on 5174 are from
# the same checkout and must be neither adopted nor stopped as the real ones.
Write-Host ''
Write-Host ' service endpoint' -ForegroundColor DarkGray

# Whether a process listens is a question about the machine, so it is answered
# here from a list instead of from the network stack. Defined after the module is
# loaded, which is what makes this definition the one the rules call.
$script:FakeListeners = @()
function Test-ProcessListensOn {
    param([int]$ProcessId, [int]$Port)
    return ($script:FakeListeners -contains "${ProcessId}:${Port}")
}

$uvicorn = "`"$REPO\backend\.venv\Scripts\python.exe`" -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
$vite = "`"node`"   `"$REPO\frontend\node_modules\.bin\..\vite\bin\vite.js`""

function Test-BackendEndpoint {
    param([string]$CommandLine, [string]$Port = '8000')
    return [bool](Test-ExpectedEndpoint -Process (New-FakeProcess -CommandLine $CommandLine) -Role 'backend' -BackendPort $Port)
}

function Test-FrontendEndpoint {
    param([string]$CommandLine, [int]$ProcessId = 5100)
    return [bool](Test-ExpectedEndpoint -Process (New-FakeProcess -ProcessId $ProcessId -Name 'node.exe' -CommandLine $CommandLine) `
        -Role 'frontend' -BackendPort '8000')
}

Assert-That 'the backend on the configured port is the endpoint' (Test-BackendEndpoint $uvicorn)
Assert-That 'a backend on another port is a temporary one' (-not (Test-BackendEndpoint ($uvicorn -replace '--port 8000', '--port 8001')))
Assert-That '--port=VALUE is read like --port VALUE' (Test-BackendEndpoint ($uvicorn -replace '--port 8000', '--port=8000'))
Assert-That 'the configured port is compared, not assumed to be 8000' (Test-BackendEndpoint ($uvicorn -replace '--port 8000', '--port 8123') -Port '8123')
Assert-That 'a backend with no explicit port is not adoptable' (-not (Test-BackendEndpoint ($uvicorn -replace ' --port 8000', '')))
Assert-That 'a --port with no value is refused' (-not (Test-BackendEndpoint ($uvicorn -replace ' --port 8000', ' --port')))

Assert-That 'the scheduler has no endpoint to compare' (
    [bool](Test-ExpectedEndpoint -Process (New-FakeProcess) -Role 'scheduler' -BackendPort '8000')
)
Assert-That 'an unknown role is never an endpoint' (
    -not [bool](Test-ExpectedEndpoint -Process (New-FakeProcess) -Role 'database' -BackendPort '8000')
)

$script:FakeListeners = @()
Assert-That 'Vite pinned to 5173 with --strictPort is the frontend' (Test-FrontendEndpoint "$vite --port 5173 --strictPort")
Assert-That 'Vite on 5174 is a temporary one' (-not (Test-FrontendEndpoint "$vite --port 5174 --strictPort"))
Assert-That '--port=5173 with --strictPort is read too' (Test-FrontendEndpoint "$vite --port=5173 --strictPort")
Assert-That 'Vite told 5173 but not strict could land elsewhere, so the listener decides' (
    -not (Test-FrontendEndpoint "$vite --port 5173")
)
Assert-That 'Vite with no port that is not listening is not adoptable' (-not (Test-FrontendEndpoint $vite))

$script:FakeListeners = @('5100:5173')
Assert-That 'Vite with no port that listens on 5173 is the frontend' (Test-FrontendEndpoint $vite)
Assert-That 'a non-strict Vite that does listen on 5173 is the frontend' (Test-FrontendEndpoint "$vite --port 5173")
Assert-That 'another process holding 5173 does not make this one the frontend' (-not (Test-FrontendEndpoint $vite -ProcessId 5200))

# --- who answers on a port ---------------------------------------------------
#
# "Backend READY" used to mean "something answered /api/health". A stranger
# already holding the port answers it just as well, and our own server exits.
Write-Host ''
Write-Host ' who answers on a port' -ForegroundColor DarkGray

$script:FakeOwned = @()
function Find-OwnedProcess {
    param([string]$Role, [string]$RepoRoot)
    return $script:FakeOwned
}

$ours = New-FakeProcess -ProcessId 6100 -CommandLine $uvicorn
$script:FakeOwned = @($ours)

$script:FakeListeners = @('6100:8000')
Assert-That 'the port is served by our own backend' (Test-ServedByOwnedProcess -Role 'backend' -Port 8000 -RepoRoot $REPO)

$script:FakeListeners = @('9999:8000')
Assert-That 'a stranger on the port is not our backend answering' (
    -not (Test-ServedByOwnedProcess -Role 'backend' -Port 8000 -RepoRoot $REPO)
)

$script:FakeListeners = @()
Assert-That 'our backend not listening yet is not served' (
    -not (Test-ServedByOwnedProcess -Role 'backend' -Port 8000 -RepoRoot $REPO)
)

$script:FakeOwned = @()
$script:FakeListeners = @('9999:8000')
Assert-That 'with no backend of ours at all, nothing is served by it' (
    -not (Test-ServedByOwnedProcess -Role 'backend' -Port 8000 -RepoRoot $REPO)
)

# The venv launcher and its worker are one component; either may be the listener.
$worker = New-FakeProcess -ProcessId 6101 -CommandLine $uvicorn
$script:FakeOwned = @($ours, $worker)
$script:FakeListeners = @('6101:8000')
Assert-That 'the worker behind the launcher may be the one listening' (
    Test-ServedByOwnedProcess -Role 'backend' -Port 8000 -RepoRoot $REPO
)

# --- reading .env ------------------------------------------------------------
#
# The start and the stop script read APP_PORT through this one function. If they
# read it differently, stop would compare against a port start never used.
Write-Host ''
Write-Host ' reading .env' -ForegroundColor DarkGray

$envFile = Join-Path ([System.IO.Path]::GetTempPath()) ("cvenv-" + [guid]::NewGuid().ToString('N'))
try {
    Assert-That 'a missing file gives the default' ((Get-EnvValue -Name 'APP_PORT' -Default '8000' -EnvFile $envFile) -eq '8000')

    $lines = @(
        '# APP_PORT=1111',
        '  #APP_PORT=2222',
        'XAPP_PORT=3333',
        'APP_PORT = 8001',
        'QUOTED="8002"',
        "SINGLE='8003'",
        'COMMENTED=8004   # the api',
        'HASH_IN_VALUE=https://host/path#fragment',
        'EMPTY=',
        'BLANK=   ',
        'URL=https://host/path?a=b&c=d',
        'REPEATED=first',
        'REPEATED=second',
        'KEPT=real',
        'KEPT='
    )
    Set-Content -Path $envFile -Value $lines -Encoding ascii

    Assert-That 'a plain value is read, spaces around = ignored' ((Get-EnvValue -Name 'APP_PORT' -EnvFile $envFile) -eq '8001')
    Assert-That 'commented-out lines and longer names do not match' ((Get-EnvValue -Name 'XAPP_PORT' -EnvFile $envFile) -eq '3333')
    Assert-That 'double quotes are removed' ((Get-EnvValue -Name 'QUOTED' -EnvFile $envFile) -eq '8002')
    Assert-That 'single quotes are removed' ((Get-EnvValue -Name 'SINGLE' -EnvFile $envFile) -eq '8003')
    Assert-That 'a trailing comment is not part of the value' ((Get-EnvValue -Name 'COMMENTED' -EnvFile $envFile) -eq '8004')
    Assert-That 'a # with no space before it is part of the value' (
        (Get-EnvValue -Name 'HASH_IN_VALUE' -EnvFile $envFile) -eq 'https://host/path#fragment'
    )
    Assert-That 'an empty value is not set' ((Get-EnvValue -Name 'EMPTY' -Default 'fallback' -EnvFile $envFile) -eq 'fallback')
    Assert-That 'a blank value is not set' ((Get-EnvValue -Name 'BLANK' -Default 'fallback' -EnvFile $envFile) -eq 'fallback')
    Assert-That 'later = signs belong to the value' ((Get-EnvValue -Name 'URL' -EnvFile $envFile) -eq 'https://host/path?a=b&c=d')
    Assert-That 'a repeated key takes the last line' ((Get-EnvValue -Name 'REPEATED' -EnvFile $envFile) -eq 'second')
    Assert-That 'a later empty line does not erase an earlier value' ((Get-EnvValue -Name 'KEPT' -EnvFile $envFile) -eq 'real')
    Assert-That 'an absent key gives the default' ((Get-EnvValue -Name 'NOT_THERE' -Default 'd' -EnvFile $envFile) -eq 'd')
} finally {
    Remove-Item $envFile -Force -ErrorAction SilentlyContinue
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
