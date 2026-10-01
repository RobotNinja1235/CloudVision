<#
.SYNOPSIS
    Deciding which processes belong to this CloudVision checkout.

.DESCRIPTION
    Dot-sourced by start-cloudvision.ps1 and stop-cloudvision.ps1 so both apply
    exactly the same rules. Two copies of a safety check is one copy too many:
    the version that adopts and the version that terminates must never be able
    to disagree about what "ours" means.

    **Substring matching is not ownership, and this file has now learned that
    twice.** The first version looked for `*vite*` anywhere in a command line.
    The second added "and the repository path must also appear somewhere in the
    command line", which sounds like a different rule and is not: an independent
    review pointed `notepad.exe "C:\...\CloudVision\notes-vite.txt"` at it and
    the predicate claimed Notepad as this repository's frontend. Both halves
    matched on *text that happened to be in a filename*. Had the stop script run
    against that, it would have killed the owner's editor.

    So ownership is no longer decided by looking at a command line as a string.
    The command line is **parsed into an argument vector** using Windows' own
    quoting rules, and each role declares what its argument vector must actually
    look like:

      * the process image must be the executable that role really runs
        (`python.exe` for the backend and the scheduler, `node.exe` for the
        frontend) - Notepad fails here before anything else is considered;
      * the program must be *this checkout's* program - the backend and the
        scheduler must be running this repository's virtualenv interpreter, and
        the frontend must be running this repository's own Vite launcher, each
        compared as a resolved filesystem path rather than as text;
      * the argument vector must have the role's exact shape, and "shape" means
        the invocation rather than the tokens in it. The interpreter's arguments
        are parsed the way the interpreter parses them, so the module is the one
        `-m` actually selects; and where a module has arguments of its own those
        are parsed too, so the backend is identified by the application uvicorn
        is *serving* rather than by `app.main:app` appearing somewhere. A file
        whose *name* contains "vite" is not an argument that launches Vite, and
        `--root-path app.main:app` is not an argument that serves it.

    A tracked process additionally has to still be the process that was
    recorded: same id, same creation time, same image, same role identity. That
    is what makes a reused process id detectable rather than fatal.

    **Every termination signal revalidates.** `Assert-StillOwned` is called
    immediately before the graceful signal *and again* before the forced one.
    The window between them is fifteen seconds of a process exiting, which is
    precisely when the operating system is free to hand its number to something
    else; a forced kill sent on the strength of a check made before the wait is
    a forced kill sent at whatever now holds the number.

    When ownership cannot be proven the answer is "not ours", and nothing is
    adopted and nothing is stopped. That direction is deliberate: failing to
    stop our own process is a visible annoyance, while stopping somebody else's
    is data loss in another program.
#>

Set-StrictMode -Version Latest

function ConvertTo-CommandArgv {
    <#
      Split a Win32 command line into its argument vector.

      Implements the rules `CommandLineToArgvW` documents, because that is what
      actually produced the arguments the process is running with:

        * a run of 2n backslashes before `"` is n backslashes, and the quote
          toggles quoting;
        * 2n+1 backslashes before `"` is n backslashes and a literal `"`;
        * backslashes not followed by `"` are literal;
        * unquoted whitespace separates arguments.

      argv[0] is special-cased the way Windows special-cases it: if the line
      starts with a quote, the program name runs to the next quote; otherwise it
      runs to the first whitespace. Without that, a quoted program path ending
      in a backslash - `"C:\dir\"` - would swallow the argument after it.

      Returns an array of strings; an empty array for an empty command line.
    #>
    param([string]$CommandLine)

    if ([string]::IsNullOrWhiteSpace($CommandLine)) { return @() }

    $text = $CommandLine
    $length = $text.Length
    $argv = New-Object System.Collections.Generic.List[string]
    $index = 0

    # argv[0].
    while ($index -lt $length -and ($text[$index] -eq ' ' -or $text[$index] -eq "`t")) { $index++ }
    if ($index -lt $length) {
        $first = New-Object System.Text.StringBuilder
        if ($text[$index] -eq '"') {
            $index++
            while ($index -lt $length -and $text[$index] -ne '"') {
                [void]$first.Append($text[$index]); $index++
            }
            if ($index -lt $length) { $index++ }
        } else {
            while ($index -lt $length -and $text[$index] -ne ' ' -and $text[$index] -ne "`t") {
                [void]$first.Append($text[$index]); $index++
            }
        }
        [void]$argv.Add($first.ToString())
    }

    # The rest, under the documented backslash/quote rules.
    $current = New-Object System.Text.StringBuilder
    $inQuotes = $false
    $started = $false

    while ($index -lt $length) {
        $char = $text[$index]

        if ($char -eq '\') {
            $slashes = 0
            while ($index -lt $length -and $text[$index] -eq '\') { $slashes++; $index++ }
            if ($index -lt $length -and $text[$index] -eq '"') {
                [void]$current.Append('\' * [int][math]::Floor($slashes / 2))
                if ($slashes % 2 -eq 1) {
                    [void]$current.Append('"'); $index++
                } else {
                    $inQuotes = -not $inQuotes; $index++
                }
                $started = $true
            } else {
                [void]$current.Append('\' * $slashes)
                $started = $true
            }
            continue
        }

        if ($char -eq '"') {
            $inQuotes = -not $inQuotes
            $started = $true
            $index++
            continue
        }

        if (-not $inQuotes -and ($char -eq ' ' -or $char -eq "`t")) {
            if ($started) { [void]$argv.Add($current.ToString()) }
            [void]$current.Clear()
            $started = $false
            while ($index -lt $length -and ($text[$index] -eq ' ' -or $text[$index] -eq "`t")) { $index++ }
            continue
        }

        [void]$current.Append($char)
        $started = $true
        $index++
    }
    if ($started) { [void]$argv.Add($current.ToString()) }

    return $argv.ToArray()
}

function Get-NormalizedPath {
    <#
      A path as comparable text: forward slashes folded to backslashes, `.` and
      `..` segments collapsed, no trailing separator, lower-cased.

      `GetFullPath` is what collapses the real frontend command line -
      `node_modules\.bin\..\vite\bin\vite.js` is the same file as
      `node_modules\vite\bin\vite.js`, and only one of those spellings would
      ever match a literal comparison.
    #>
    param([string]$Path)

    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    $candidate = ($Path -replace '/', '\').Trim()
    if (-not $candidate) { return '' }
    try {
        if ([System.IO.Path]::IsPathRooted($candidate)) {
            $candidate = [System.IO.Path]::GetFullPath($candidate)
        }
    } catch {
        # An unrooted or malformed path stays as written; it will simply fail
        # the containment test below, which is the safe direction.
    }
    return $candidate.TrimEnd('\').ToLowerInvariant()
}

function Resolve-RealPath {
    <#
      The normalized path with reparse points followed - including reparse
      points part-way along it, and including paths that do not exist yet.

      A junction or symlink inside the repository that points outside it is
      still outside it, and `…\repo\escape\x.txt` where `escape` is a junction
      to `C:\Windows` must not read as a repository path. Resolving only the
      leaf misses exactly that case, because the leaf is an ordinary name and
      the link is its parent.

      So each component is resolved from the leaf upwards: an existing link
      becomes its target (recursively, with a loop guard), a component that
      does not exist is re-joined onto whatever its parent resolved to. A
      staged upload destination that has not been created yet is therefore
      still checked against the real directory it would land in.
    #>
    param([string]$Path, [int]$Depth = 0)

    $normalized = Get-NormalizedPath $Path
    if (-not $normalized) { return '' }
    # A link cycle would otherwise recurse for ever; at that point the honest
    # answer is "this is not a path we can vouch for".
    if ($Depth -gt 24) { return $normalized }

    $parent = ''
    $leaf = ''
    try {
        $parent = Split-Path -Parent $normalized
        $leaf = Split-Path -Leaf $normalized
    } catch {
        return $normalized
    }

    try {
        $item = Get-Item -LiteralPath $normalized -Force -ErrorAction Stop
        $target = $null
        if ($item.PSObject.Properties.Name -contains 'Target') { $target = $item.Target }
        if ($target) {
            $first = @($target)[0]
            if ($first) {
                if (-not [System.IO.Path]::IsPathRooted($first)) {
                    $first = Join-Path $parent $first
                }
                return Resolve-RealPath -Path $first -Depth ($Depth + 1)
            }
        }
    } catch {
        # Not on disk. The parent chain still decides where it would be.
    }

    if (-not $parent -or $parent -eq $normalized) { return $normalized }
    $resolvedParent = Resolve-RealPath -Path $parent -Depth ($Depth + 1)
    if (-not $resolvedParent -or $resolvedParent -eq (Get-NormalizedPath $parent)) {
        return $normalized
    }
    return Get-NormalizedPath (Join-Path $resolvedParent $leaf)
}

function Test-PathInsideRepository {
    <#
      Whether a path lies inside the repository root.

      Both sides are normalized and the root is compared with a trailing
      separator, so `C:\Repo2` is never mistaken for a child of `C:\Repo`.

      Two passes, and the order is a deliberate cost decision. The cheap text
      comparison runs first and, when it says "outside", that is the answer: a
      path that does not even *look* inside cannot be let in by resolving links,
      and this is the branch that every unrelated process on the machine takes.
      Only a path that looks inside is then resolved through its reparse points,
      because that is the branch where a junction could be lying.
    #>
    param([string]$Candidate, [string]$RepoRoot)

    $root = Get-NormalizedPath $RepoRoot
    $text = Get-NormalizedPath $Candidate
    if (-not $root -or -not $text) { return $false }
    if (-not ($text -eq $root -or $text.StartsWith($root + '\'))) { return $false }

    $real = Resolve-RealPath $Candidate
    if (-not $real) { return $false }
    return $real -eq $root -or $real.StartsWith($root + '\')
}

#: The roles this repository owns, and what proves each one.
#:
#: Each role is an executable identity plus an argument-vector shape. Nothing
#: here is a substring test against the raw command line, and nothing here
#: accepts "the repository path appears somewhere in the text" as evidence.
#:
#: The scheduler lists both entry points because they are one logical
#: scheduler: the compatibility wrapper delegates to the canonical module, so a
#: process started either way is the same ownership class (R10).
$script:CloudVisionRoles = @{
    backend   = @{
        Images       = @('python.exe', 'pythonw.exe')
        ProgramPaths = @('backend\.venv\Scripts\python.exe')
        Modules      = @('uvicorn')
        # Uvicorn's APP *positional*, parsed from its own argument vector - not
        # "this string appears somewhere in argv". See `Get-UvicornApp`.
        UvicornApps  = @('app.main:app')
    }
    scheduler = @{
        Images       = @('python.exe', 'pythonw.exe')
        ProgramPaths = @('backend\.venv\Scripts\python.exe')
        Modules      = @('app.jobs.cloudvision_scheduler', 'app.jobs.servicenow_sync_scheduler')
    }
    frontend  = @{
        Images       = @('node.exe')
        # Node itself is the machine's, not ours; what must be ours is the
        # script it is running.
        ProgramPaths = @()
        ScriptPaths  = @(
            'frontend\node_modules\vite\bin\vite.js',
            'frontend\node_modules\.bin\vite',
            'frontend\node_modules\.bin\vite.cmd'
        )
    }
}

#: Images that are never a component, whatever their arguments say. A shell
#: whose command text mentions a module is a caller, not the server.
$script:NeverAComponent = '^(powershell|pwsh|cmd|conhost|wt|windowsterminal|notepad|explorer|code|codium)\.exe$'

#: Python interpreter options that consume the following argument.
$script:PythonValueOptions = @('-W', '-X', '--check-hash-based-pycs')

#: Node options that consume the following argument.
$script:NodeValueOptions = @(
    '-r', '--require', '--import', '--loader', '--experimental-loader',
    '--conditions', '-C', '--inspect-port', '--title', '--redirect-warnings'
)

#: Node options that mean "there is no script": the code is inline.
$script:NodeInlineOptions = @('-e', '--eval', '-p', '--print')

function Get-PythonInvocation {
    <#
      What this Python command line actually executes.

      Returns a hashtable: `Mode` is 'module', 'command', 'script' or 'none',
      and `Target` is the module name for 'module' and the script path for
      'script'.

      Parsed the way CPython parses it. Interpreter options come first; the
      **first non-option token ends them**, and from that point everything
      belongs to the program being run. So:

          python -m uvicorn app.main:app      -> module 'uvicorn'
          python worker.py -- -m uvicorn ...  -> script 'worker.py'

      The second is the case an independent review supplied, and the whole
      reason this function exists rather than a search for `-m` somewhere in the
      vector: `-m` after a script path is the *script's* argument.
    #>
    param([string[]]$Argv)

    $result = @{ Mode = 'none'; Target = '' }
    if (-not $Argv -or $Argv.Count -lt 2) { return $result }

    for ($i = 1; $i -lt $Argv.Count; $i++) {
        $token = $Argv[$i]
        if ([string]::IsNullOrEmpty($token)) { continue }

        if ($token -eq '--') {
            # Everything after is the program's; the next token is the script.
            if ($i + 1 -lt $Argv.Count) {
                $result.Mode = 'script'; $result.Target = $Argv[$i + 1]
            }
            return $result
        }

        if ($token[0] -ne '-') {
            # The first non-option token is the script being run.
            $result.Mode = 'script'; $result.Target = $token
            return $result
        }

        if ($token -eq '-m') {
            if ($i + 1 -lt $Argv.Count) {
                $result.Mode = 'module'; $result.Target = $Argv[$i + 1]
            }
            return $result
        }

        if ($token -eq '-c') { $result.Mode = 'command'; return $result }

        if ($script:PythonValueOptions -contains $token) { $i++; continue }

        # A flag or a bundle of flags (-u, -OO, -Xfoo=bar). Keep scanning.
    }

    return $result
}

function Get-NodeInvocation {
    <#
      What this Node command line actually executes.

      Same shape and the same reasoning as `Get-PythonInvocation`. Node's
      options come first and the first non-option token is the script; anything
      after it is the script's own argv, however much it may look like a path
      this repository owns.

          node ...\vite\bin\vite.js               -> script, ours
          node worker.js --input ...\vite.js      -> script 'worker.js', not ours
    #>
    param([string[]]$Argv)

    $result = @{ Mode = 'none'; Target = '' }
    if (-not $Argv -or $Argv.Count -lt 2) { return $result }

    for ($i = 1; $i -lt $Argv.Count; $i++) {
        $token = $Argv[$i]
        if ([string]::IsNullOrEmpty($token)) { continue }

        if ($token -eq '--') {
            if ($i + 1 -lt $Argv.Count) {
                $result.Mode = 'script'; $result.Target = $Argv[$i + 1]
            }
            return $result
        }

        if ($token[0] -ne '-') {
            $result.Mode = 'script'; $result.Target = $token
            return $result
        }

        if ($script:NodeInlineOptions -contains $token) { $result.Mode = 'command'; return $result }

        # `--opt=value` carries its own value.
        if ($token.Contains('=')) { continue }

        if ($script:NodeValueOptions -contains $token) { $i++; continue }
    }

    return $result
}

#: Uvicorn options that consume the following argument, read from the CLI this
#: repository's virtualenv actually installs (uvicorn 0.52.3,
#: `click.Option` where `is_flag` is false).
#:
#: This list exists because of one command line:
#:
#:     python -m uvicorn other.main:app --root-path app.main:app
#:
#: `app.main:app` is there - as the *value of an option* - and a check that
#: asked whether argv contained it claimed a process serving a different
#: application. What identifies the backend is uvicorn's `APP` positional, and
#: finding that means parsing uvicorn's arguments rather than searching them.
$script:UvicornValueOptions = @(
    '--app-dir', '--backlog', '--env-file', '--fd', '--forwarded-allow-ips',
    '--h11-max-incomplete-event-size', '--header', '--host', '--http', '--interface',
    '--lifespan', '--limit-concurrency', '--limit-max-requests',
    '--limit-max-requests-jitter', '--log-config', '--log-level', '--loop', '--port',
    '--reload-delay', '--reload-dir', '--reload-exclude', '--reload-include',
    '--root-path', '--ssl-ca-certs', '--ssl-cert-reqs', '--ssl-certfile',
    '--ssl-ciphers', '--ssl-keyfile', '--ssl-keyfile-password', '--ssl-version',
    '--timeout-graceful-shutdown', '--timeout-keep-alive',
    '--timeout-worker-healthcheck', '--uds', '--workers', '--ws', '--ws-max-queue',
    '--ws-max-size', '--ws-per-message-deflate', '--ws-ping-interval',
    '--ws-ping-timeout'
)

#: Uvicorn options that stand alone, including click's implicit `--help`.
$script:UvicornFlagOptions = @(
    '--access-log', '--date-header', '--factory', '--help', '--no-access-log',
    '--no-date-header', '--no-proxy-headers', '--no-server-header',
    '--no-use-colors', '--proxy-headers', '--reload', '--reset-contextvars',
    '--server-header', '--use-colors', '--version'
)

function Get-UvicornApp {
    <#
      Uvicorn's `APP` positional, or '' when this command line cannot be parsed.

      `$Argv` is uvicorn's *own* argument vector - everything after
      `-m uvicorn` - which `Get-PythonInvocation` has already established.

      Click puts no constraint on order, so the positional can sit before, after
      or between options. What decides it is which tokens are consumed as option
      values, and that is a property of uvicorn's option table rather than of
      how the token looks.

      **An option this function does not recognise makes the answer ''**, and
      ownership is then refused. That is the only safe default: guessing that an
      unknown `--something` is a flag would hand its value to the next check as
      the application name, which is exactly the defect being fixed; guessing
      that it takes a value would swallow a real `APP`. Refusing costs a manual
      stop, and the alternative signals somebody else's process.
    #>
    param([string[]]$Argv)

    if (-not $Argv) { return '' }

    for ($i = 0; $i -lt $Argv.Count; $i++) {
        $token = $Argv[$i]
        if ([string]::IsNullOrEmpty($token)) { continue }

        if ($token -eq '--') {
            if ($i + 1 -lt $Argv.Count) { return $Argv[$i + 1] }
            return ''
        }

        if ($token[0] -ne '-') { return $token }

        # `--opt=value` carries its own value, so the next token is untouched.
        if ($token.Contains('=')) {
            $name = $token.Substring(0, $token.IndexOf('='))
            if (($script:UvicornValueOptions -contains $name) -or
                ($script:UvicornFlagOptions -contains $name)) { continue }
            return ''
        }

        if ($script:UvicornValueOptions -contains $token) { $i++; continue }
        if ($script:UvicornFlagOptions -contains $token) { continue }

        # Unrecognised. Say so rather than assume.
        return ''
    }

    return ''
}

function Get-ModuleArguments {
    <#
      The arguments belonging to the module, with `python -m <module>` removed.

      Separate from `Get-PythonInvocation` because that function answers "what
      does this run", and this one answers "with what" - and only the second is
      allowed to look past the module name.
    #>
    param([string[]]$Argv)

    if (-not $Argv) { return @() }

    for ($i = 1; $i -lt $Argv.Count; $i++) {
        $token = $Argv[$i]
        if ([string]::IsNullOrEmpty($token)) { continue }

        if ($token -eq '-m') {
            if ($i + 2 -le $Argv.Count - 1) { return @($Argv[($i + 2)..($Argv.Count - 1)]) }
            return @()
        }
        if ($token -eq '--') { return @() }
        if ($token[0] -ne '-') { return @() }

        # An interpreter option that takes a value, so the token after it is not
        # the start of anything. `python -X utf8 -m uvicorn …` must still find
        # the module, which it does not if `utf8` is read as a script path.
        if ($script:PythonValueOptions -contains $token) { $i++; continue }
    }
    return @()
}

function Test-ModuleInvocation {
    <#
      Whether this command line actually runs `python -m <module>` for one of
      `$Modules`.

      Thin now, and deliberately: the judgement is in `Get-PythonInvocation`,
      which knows where the interpreter's arguments stop and the program's
      begin. The previous version walked the whole vector looking for `-m`
      followed by a known module name, which accepts
      `python worker.py -- -m uvicorn app.main:app` - a command that runs
      `worker.py`.
    #>
    param([string[]]$Argv, [string[]]$Modules)

    if (-not $Modules -or $Modules.Count -eq 0) { return $false }
    $invocation = Get-PythonInvocation -Argv $Argv
    return $invocation.Mode -eq 'module' -and ($Modules -contains $invocation.Target)
}

function Test-ProcessOwnedByRepository {
    <#
      Whether this process belongs to this checkout, in this role.

      Four things must agree, and the first three are about identity rather
      than about text:

        1. the process image is the executable the role actually runs;
        2. the program is this checkout's - this repository's virtualenv
           interpreter, or this repository's own Vite launcher, compared as a
           resolved path;
        3. the argument vector has the role's shape;
        4. the image is not a shell or an editor that merely has the words on
           its command line.
    #>
    param($Process, [string]$Role, [string]$RepoRoot)

    if (-not $Process) { return $false }
    if (-not $script:CloudVisionRoles.ContainsKey($Role)) { return $false }

    $commandLine = ''
    $executable = ''
    $image = ''
    try { $commandLine = [string]$Process.CommandLine } catch { $commandLine = '' }
    try { $executable = [string]$Process.ExecutablePath } catch { $executable = '' }
    try { $image = [string]$Process.Name } catch { $image = '' }
    if (-not $commandLine) { return $false }

    # 4, first, because it is the cheapest and the most categorical.
    if ($image -match $script:NeverAComponent) { return $false }

    $spec = $script:CloudVisionRoles[$Role]

    # 1. The image this role runs. Notepad is rejected here even before its
    #    arguments are looked at.
    if ($spec.Images -and $spec.Images.Count -gt 0) {
        if (-not ($spec.Images -contains $image.ToLowerInvariant())) { return $false }
    }

    $argv = ConvertTo-CommandArgv -CommandLine $commandLine
    if (-not $argv -or $argv.Count -eq 0) { return $false }

    $root = Get-NormalizedPath $RepoRoot

    # 2a. The program must be this checkout's, where the role runs one of ours.
    if ($spec.ProgramPaths -and $spec.ProgramPaths.Count -gt 0) {
        $expected = @($spec.ProgramPaths | ForEach-Object { Get-NormalizedPath (Join-Path $root $_) })
        $candidates = @()
        if ($executable) { $candidates += (Resolve-RealPath $executable) }
        if ($argv[0]) { $candidates += (Resolve-RealPath $argv[0]) }
        $ours = @($candidates | Where-Object { $_ -and ($expected -contains $_) })
        if ($ours.Count -eq 0) { return $false }
    }

    # 2b. Or the program is the machine's and the *script it runs* must be ours.
    #
    #     The script Node is executing - not "some argument that happens to be
    #     one of our paths". `node worker.js --input <our vite.js>` runs
    #     `worker.js`; the path it was handed is data. The previous version
    #     scanned every non-option argument for a match and accepted exactly
    #     that command line.
    if ($spec.Keys -contains 'ScriptPaths' -and $spec.ScriptPaths.Count -gt 0) {
        $expected = @($spec.ScriptPaths | ForEach-Object { Get-NormalizedPath (Join-Path $root $_) })
        $invocation = Get-NodeInvocation -Argv $argv
        if ($invocation.Mode -ne 'script') { return $false }
        $script = Resolve-RealPath $invocation.Target
        if (-not ($expected -contains $script)) { return $false }
        # Belt and braces: the script must also genuinely be inside this
        # checkout, so a junction pointing elsewhere cannot satisfy the list.
        if (-not (Test-PathInsideRepository -Candidate $script -RepoRoot $RepoRoot)) { return $false }
    }

    # 3. The argument vector's shape.
    if ($spec.Keys -contains 'Modules' -and $spec.Modules.Count -gt 0) {
        if (-not (Test-ModuleInvocation -Argv $argv -Modules $spec.Modules)) { return $false }
    }
    if ($spec.Keys -contains 'UvicornApps' -and $spec.UvicornApps.Count -gt 0) {
        # Which application this server is actually serving.
        #
        # Only reached once the module check above has established that this
        # really is `-m uvicorn`. Then uvicorn's own arguments are parsed for
        # its `APP` positional, because the string is not evidence wherever it
        # appears: `--root-path app.main:app` puts it in argv while the server
        # runs something else entirely, and an ownership check that accepted
        # that would stop a process belonging to somebody else.
        $moduleArgs = Get-ModuleArguments -Argv $argv
        $app = Get-UvicornApp -Argv $moduleArgs
        if (-not $app) { return $false }
        if (-not ($spec.UvicornApps -contains $app)) { return $false }
    }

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

      `CreationDate` is the field that matters most: process ids are reused, and
      a record holding only a number is how a cleanup script comes to terminate
      an unrelated program that inherited it. `Image` and `ExecutablePath` are
      recorded alongside it so a revalidation can compare what the process *is*,
      not only when it started.
    #>
    param([string]$Name, $Process, [string]$Role, [string]$RuntimeDir)

    if (-not (Test-Path $RuntimeDir)) {
        New-Item -ItemType Directory -Path $RuntimeDir | Out-Null
    }
    $created = $null
    try { $created = ([datetime]$Process.CreationDate).ToString('o') } catch { $created = $null }
    $image = ''
    try { $image = [string]$Process.Name } catch { $image = '' }
    $executable = ''
    try { $executable = [string]$Process.ExecutablePath } catch { $executable = '' }

    @{
        ProcessId      = [int]$Process.ProcessId
        Role           = $Role
        CreationDate   = $created
        Image          = $image
        ExecutablePath = $executable
        CommandLine    = [string]$Process.CommandLine
        RecordedAt     = (Get-Date).ToString('o')
    } | ConvertTo-Json | Set-Content -Path (Get-RecordPath -Name $Name -RuntimeDir $RuntimeDir) -Encoding utf8
}

function Get-TrackedProcess {
    <#
      The recorded process, but only if it is still that process.

      Returns `$null` for a missing record, a stale record, a process that has
      exited, a process id that has been reused, a process whose image or
      executable no longer matches what was recorded, and a process that no
      longer satisfies the ownership rules. Every one of those means "do not
      touch it".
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

    # What it *is*, not only when it started. A record naming `python.exe` must
    # not be satisfied by whatever now holds that number.
    $recordedImage = & $field $record 'Image'
    if ($recordedImage) {
        $liveImage = ''
        try { $liveImage = [string]$proc.Name } catch { $liveImage = '' }
        if ($liveImage.ToLowerInvariant() -ne ([string]$recordedImage).ToLowerInvariant()) { return $null }
    }
    $recordedExecutable = & $field $record 'ExecutablePath'
    if ($recordedExecutable) {
        $liveExecutable = ''
        try { $liveExecutable = [string]$proc.ExecutablePath } catch { $liveExecutable = '' }
        if ((Get-NormalizedPath $liveExecutable) -ne (Get-NormalizedPath ([string]$recordedExecutable))) {
            return $null
        }
    }

    $recordedRole = & $field $record 'Role'
    $role = if ($recordedRole) { [string]$recordedRole } else { $Name }
    if (-not (Test-ProcessOwnedByRepository -Process $proc -Role $role -RepoRoot $RepoRoot)) {
        return $null
    }

    return $proc
}

function Assert-StillOwned {
    <#
      Re-read this exact process and prove it is still ours, right now.

      Called immediately before **every** signal, including the forced
      escalation. The graceful wait between the two signals is up to fifteen
      seconds of a process exiting, which is exactly the window in which the
      operating system is free to give its number to something else; a `/F`
      sent on the strength of a check made before that wait is a `/F` sent at
      whatever now holds the number.

      Returns the live process when it is still ours, and `$null` otherwise -
      including when it has already exited, which is the ordinary happy path
      between the two signals.
    #>
    param([string]$Name, [string]$RepoRoot, [string]$RuntimeDir = $null)

    return Get-TrackedProcess -Name $Name -RepoRoot $RepoRoot -RuntimeDir $RuntimeDir
}

function Get-EnvValue {
    <#
      One key out of the repository .env, without importing the whole file into
      the session's environment and without ever returning it to the console.

      Read the way the application's own loader reads it: a quoted value is the
      text between its quotes, an unquoted one ends at ` #`, and when a key is
      repeated the last line wins. An empty value counts as not set, so the
      default applies. Both scripts share this one reader, because the port the
      stop script treats as "the backend" has to be the port the start script
      launched it on.
    #>
    param(
        [string]$Name,
        [string]$Default = $null,
        [string]$EnvFile = (Join-Path $RepoRoot '.env')
    )

    if (-not (Test-Path $EnvFile)) { return $Default }

    $found = $null
    foreach ($line in Get-Content $EnvFile) {
        if ($line -notmatch "^\s*$([regex]::Escape($Name))\s*=\s*(.*?)\s*$") { continue }
        $value = $Matches[1]
        if ($value -match '^"(.*)"$' -or $value -match "^'(.*)'$") {
            $value = $Matches[1]
        } else {
            $value = ($value -replace '\s+#.*$', '')
        }
        if ($value) { $found = $value }
    }
    if ($found) { return $found }
    return $Default
}

function Test-ProcessListensOn {
    <#
      Whether this exact process holds a listening socket on the port.

      A function of its own so that a test can say "this process listens" or
      "nothing does" without binding a real port.
    #>
    param([int]$ProcessId, [int]$Port)

    $listening = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Where-Object { [int]$_.OwningProcess -eq $ProcessId })
    return $listening.Count -gt 0
}

function Test-ExpectedEndpoint {
    <#
      Repository ownership alone does not identify the *main* service. A
      temporary uvicorn on 8001 and Vite on 5174 are from this same checkout.
      Never adopt or stop those as the services on APP_PORT and 5173.

      The ownership rules above prove image, interpreter, application and
      checkout first. This second gate checks only the service endpoint. A Vite
      command without an explicit port is accepted only if its *own process*
      currently listens on 5173; Vite may otherwise choose the next free port.

      Shared by the start and the stop script. It used to be pasted into both,
      which is how a safety rule ends up different in the two places that must
      agree on it.
    #>
    param($Process, [string]$Role, [string]$BackendPort)

    if ($Role -eq 'scheduler') { return $true }
    if ($Role -ne 'backend' -and $Role -ne 'frontend') { return $false }

    $arguments = @(ConvertTo-CommandArgv -CommandLine ([string]$Process.CommandLine))
    $declaredPort = $null
    for ($index = 1; $index -lt $arguments.Count; $index++) {
        if ($arguments[$index] -eq '--port') {
            if ($index + 1 -ge $arguments.Count) { return $false }
            $declaredPort = $arguments[$index + 1]
            $index++
        } elseif ($arguments[$index] -match '^--port=(.+)$') {
            $declaredPort = $Matches[1]
        }
    }

    if ($Role -eq 'backend') {
        # Our launcher always supplies --port. An unrelated uvicorn invocation
        # with the same app but no explicit endpoint is not adoptable.
        return $null -ne $declaredPort -and "$declaredPort" -eq "$BackendPort"
    }

    if ($null -ne $declaredPort) {
        if ("$declaredPort" -ne '5173') { return $false }
        # Strict port prevents Vite from silently shifting to 5174.
        if ($arguments -contains '--strictPort') { return $true }
    }
    # Older/manual Vite commands often omit --port. Check the actual listener,
    # not the port Vite would have preferred before falling back to 5174.
    return (Test-ProcessListensOn -ProcessId ([int]$Process.ProcessId) -Port 5173)
}

function Test-ServedByOwnedProcess {
    <#
      Whether the answer on a port comes from a process this repository owns.

      A health check proves that *something* answers. When a stranger already
      holds the port our own server exits at once, and the stranger's answer
      would be reported as ours: "Backend READY" for a process that is not the
      backend. The listening socket has to belong to a process the ownership
      rules accept.
    #>
    param([string]$Role, [int]$Port, [string]$RepoRoot)

    foreach ($candidate in @(Find-OwnedProcess -Role $Role -RepoRoot $RepoRoot)) {
        if (Test-ProcessListensOn -ProcessId ([int]$candidate.ProcessId) -Port $Port) { return $true }
    }
    return $false
}
