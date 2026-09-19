<#
.SYNOPSIS
    Tests for the host-wide teardown veto. Shuts nothing down.

.DESCRIPTION
    `docker desktop stop` and `wsl --shutdown` affect the whole machine, so the
    cases worth testing are precisely the ones no test may perform. Every
    inventory here is fabricated: nothing inspects Docker, nothing calls
    `wsl.exe`, and no host-wide command is reachable from this file.

    The defect under test is the one an independent review found: the inventory
    helpers returned an empty array both when nothing was running and when the
    command that would have told them had failed. An unreachable daemon looked
    exactly like an idle machine, and an idle machine is the one condition that
    authorises shutting the workstation's WSL down.

.EXAMPLE
    pwsh -File scripts\Test-CloudVisionLifecycleSafety.ps1
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'cloudvision-lifecycle.ps1')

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

function Empty-Inventory { New-InventoryResult -State 'SUCCESS_EMPTY' }
function Busy-Inventory { param([string[]]$Items) New-InventoryResult -State 'SUCCESS_WITH_ITEMS' -Items $Items }
function Unknown-Inventory { param([string]$Reason = 'command failed') New-InventoryResult -State 'FAILED_OR_UNKNOWN' -Reason $Reason }

Write-Host ''
Write-Host 'CloudVision host-wide teardown safety' -ForegroundColor Cyan
Write-Host ''

# --- classification --------------------------------------------------------
Write-Host ' a failed command is not an empty machine' -ForegroundColor DarkGray

$dockerFailed = New-CommandInventory -Description 'docker ps' -ExitCode 1 -Output ''
Assert-That 'a non-zero exit is unknown, not empty' (
    $dockerFailed.State -eq 'FAILED_OR_UNKNOWN'
)
Assert-That 'the unknown says which command could not be believed' (
    $dockerFailed.Reason -match 'docker ps'
)

$neverRan = New-CommandInventory -Description 'wsl --list --running' -ExitCode $null
Assert-That 'a command that never ran is unknown' (
    $neverRan.State -eq 'FAILED_OR_UNKNOWN'
)

$reallyEmpty = New-CommandInventory -Description 'docker ps' -ExitCode 0 -Output ''
Assert-That 'exit zero with no output is genuinely empty' (
    $reallyEmpty.State -eq 'SUCCESS_EMPTY'
)

$busy = New-CommandInventory -Description 'docker ps' -ExitCode 0 -Output "cloudvision-db`nsomeone-elses-redis"
Assert-That 'exit zero with names is occupied' (
    $busy.State -eq 'SUCCESS_WITH_ITEMS' -and $busy.Items.Count -eq 2
)

$dockerOwn = New-CommandInventory -Description 'wsl --list --running' -ExitCode 0 `
    -Output "docker-desktop`ndocker-desktop-data" -IgnorePattern @('^docker-desktop(?:-data)?$')
Assert-That "Docker Desktop's own distros are not somebody else's WSL" (
    $dockerOwn.State -eq 'SUCCESS_EMPTY'
)

$nulPadded = New-CommandInventory -Description 'wsl --list --running' -ExitCode 0 `
    -Output "U`0b`0u`0n`0t`0u`0" -IgnorePattern @('^docker-desktop(?:-data)?$')
Assert-That 'NUL-padded wsl output still names the distro' (
    $nulPadded.State -eq 'SUCCESS_WITH_ITEMS' -and $nulPadded.Items[0] -eq 'Ubuntu'
)

# --- the veto --------------------------------------------------------------
Write-Host ''
Write-Host ' what may shut the host down' -ForegroundColor DarkGray

$allowed = Test-HostTeardownAllowed -DockerInventory (Empty-Inventory) -WslInventory (Empty-Inventory)
Assert-That 'a verified-empty host may be torn down' ($allowed.Allowed)

$dockerUnknown = Test-HostTeardownAllowed `
    -DockerInventory (Unknown-Inventory 'docker ps exited 1') -WslInventory (Empty-Inventory)
Assert-That 'a failed Docker inventory vetoes' (-not $dockerUnknown.Allowed)
Assert-That 'and says so as its outcome' ($dockerUnknown.Outcome -eq 'SKIPPED_DOCKER_UNKNOWN')
Assert-That 'and tells the operator CloudVision stopped anyway' (
    $dockerUnknown.Message -match 'CloudVision is stopped'
)

$wslUnknown = Test-HostTeardownAllowed `
    -DockerInventory (Empty-Inventory) -WslInventory (Unknown-Inventory 'wsl exited 4294967295')
Assert-That 'Docker empty but WSL unknown still vetoes' (-not $wslUnknown.Allowed)
Assert-That 'and names the WSL inventory as the reason' ($wslUnknown.Outcome -eq 'SKIPPED_WSL_UNKNOWN')

$otherContainer = Test-HostTeardownAllowed `
    -DockerInventory (Busy-Inventory @('someone-elses-redis')) -WslInventory (Empty-Inventory)
Assert-That 'an unrelated container vetoes' (-not $otherContainer.Allowed)
Assert-That 'and is named in the message' ($otherContainer.Message -match 'someone-elses-redis')

$otherDistro = Test-HostTeardownAllowed `
    -DockerInventory (Empty-Inventory) -WslInventory (Busy-Inventory @('Ubuntu'))
Assert-That 'an unrelated WSL distro vetoes' (-not $otherDistro.Allowed)
Assert-That 'and is named in the message' ($otherDistro.Message -match 'Ubuntu')

$bothUnknown = Test-HostTeardownAllowed `
    -DockerInventory (Unknown-Inventory) -WslInventory (Unknown-Inventory)
Assert-That 'two unknowns veto' (-not $bothUnknown.Allowed)

# The property that matters more than any single case: nothing but two proven
# emptinesses may return Allowed. Asserted over the whole cross product so a
# state added later cannot quietly default to permission.
Write-Host ''
Write-Host ' only proven emptiness authorises anything' -ForegroundColor DarkGray

$states = @('SUCCESS_WITH_ITEMS', 'SUCCESS_EMPTY', 'FAILED_OR_UNKNOWN')
$unexpectedlyAllowed = @()
foreach ($dockerState in $states) {
    foreach ($wslState in $states) {
        $decision = Test-HostTeardownAllowed `
            -DockerInventory (New-InventoryResult -State $dockerState -Items @('x') -Reason 'r') `
            -WslInventory (New-InventoryResult -State $wslState -Items @('x') -Reason 'r')
        $shouldAllow = ($dockerState -eq 'SUCCESS_EMPTY' -and $wslState -eq 'SUCCESS_EMPTY')
        if ($decision.Allowed -ne $shouldAllow) {
            $unexpectedlyAllowed += "$dockerState/$wslState"
        }
    }
}
Assert-That 'every combination decides correctly' ($unexpectedlyAllowed.Count -eq 0)

# --- the real readers, with the command failing ----------------------------
#
# The classification tests above use fabricated results. These drive the actual
# `Get-DockerInventory` / `Get-WslInventory` the stop script calls, with the
# external command replaced - because the dangerous path is the integration,
# and until these functions moved into this module no test could reach them
# without performing a stop.
Write-Host ''
Write-Host ' the real readers, with the command failing' -ForegroundColor DarkGray

function Invoke-NativeText {
    param([string]$FilePath, [string[]]$Arguments)
    return $script:FakeNative
}

function Invoke-Native {
    param([string]$FilePath, [string[]]$Arguments)
    return $script:FakeDaemonExit
}

# `docker info` succeeds, so the daemon is reachable and `docker ps` failing is
# genuinely unknown rather than "the daemon is down, nothing is running".
$script:FakeDaemonExit = 0
$script:FakeNative = @{ ExitCode = 1; Output = '' }
$dockerReal = Get-DockerInventory
Assert-That 'a reachable daemon whose docker ps fails is unknown' (
    $dockerReal.State -eq 'FAILED_OR_UNKNOWN'
)

$script:FakeNative = @{ ExitCode = 0; Output = "cloudvision-db`nsomeone-elses-redis" }
$dockerBusy = Get-DockerInventory
Assert-That 'a reachable daemon lists what is running' (
    $dockerBusy.State -eq 'SUCCESS_WITH_ITEMS' -and $dockerBusy.Items.Count -eq 2
)

$script:FakeNative = @{ ExitCode = 0; Output = '' }
Assert-That 'a reachable daemon with nothing running is empty' (
    (Get-DockerInventory).State -eq 'SUCCESS_EMPTY'
)

# A stopped daemon runs no containers, which is a real emptiness rather than
# ignorance - this is the ordinary second-stop case.
$script:FakeDaemonExit = 1
Assert-That 'an unreachable daemon is empty rather than unknown' (
    (Get-DockerInventory).State -eq 'SUCCESS_EMPTY'
)

$script:FakeNative = @{ ExitCode = 4294967295; Output = '' }
$wslReal = Get-WslInventory
Assert-That 'a failed wsl --list is unknown, not empty' (
    $wslReal.State -eq 'FAILED_OR_UNKNOWN'
)
Assert-That 'and it vetoes a teardown' (
    -not (Test-HostTeardownAllowed -DockerInventory (Empty-Inventory) -WslInventory $wslReal).Allowed
)

$script:FakeNative = @{ ExitCode = 0; Output = "docker-desktop`0" }
Assert-That "only Docker's own distro is a verified-empty WSL" (
    (Get-WslInventory).State -eq 'SUCCESS_EMPTY'
)

$script:FakeNative = @{ ExitCode = 0; Output = "docker-desktop`nUbuntu" }
Assert-That 'somebody else present is a veto' (
    (Get-WslInventory).State -eq 'SUCCESS_WITH_ITEMS'
)

Write-Host ''
if ($script:Failures -gt 0) {
    Write-Host ("  $script:Failures of $script:Ran checks failed") -ForegroundColor Red
    exit 1
}
Write-Host ("  all $script:Ran checks passed") -ForegroundColor Green
Write-Host ''
