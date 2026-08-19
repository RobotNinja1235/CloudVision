<#
.SYNOPSIS
    CloudVision developer task runner for Windows hosts without `make`.

.DESCRIPTION
    Wraps the same commands as the root Makefile.

.EXAMPLE
    ./scripts/dev.ps1 setup
    ./scripts/dev.ps1 db-up
    ./scripts/dev.ps1 migrate
    ./scripts/dev.ps1 backend-dev
    ./scripts/dev.ps1 test
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet(
        'help', 'setup',
        'db-up', 'db-down', 'db-logs', 'db-reset',
        'backend-install', 'backend-dev', 'backend-test', 'backend-test-integration',
        'backend-lint', 'backend-format', 'backend-lock', 'migrate', 'migrate-status',
        'frontend-install', 'frontend-dev', 'frontend-build', 'frontend-test',
        'frontend-lint', 'frontend-format',
        'test', 'lint'
    )]
    [string]$Task = 'help'
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot 'backend'
$FrontendDir = Join-Path $RepoRoot 'frontend'
$VenvPython = Join-Path $BackendDir '.venv\Scripts\python.exe'

function Invoke-Step {
    param([string]$Directory, [string]$Command, [string[]]$CommandArgs)

    Push-Location $Directory
    try {
        Write-Host "> $Command $($CommandArgs -join ' ')" -ForegroundColor Cyan
        & $Command @CommandArgs
        if ($LASTEXITCODE -ne 0) { throw "'$Command' failed with exit code $LASTEXITCODE" }
    }
    finally {
        Pop-Location
    }
}

function Assert-Venv {
    if (-not (Test-Path $VenvPython)) {
        throw "Backend virtual environment not found. Run: ./scripts/dev.ps1 backend-install"
    }
}

function Invoke-Backend {
    param([string[]]$CommandArgs)
    Assert-Venv
    Invoke-Step -Directory $BackendDir -Command $VenvPython -CommandArgs $CommandArgs
}

function Invoke-Npm {
    param([string[]]$CommandArgs)
    Invoke-Step -Directory $FrontendDir -Command 'npm' -CommandArgs $CommandArgs
}

function Invoke-Compose {
    param([string[]]$CommandArgs)
    Invoke-Step -Directory $RepoRoot -Command 'docker' -CommandArgs (@('compose') + $CommandArgs)
}

switch ($Task) {
    'help' {
        Write-Host 'CloudVision developer tasks:' -ForegroundColor Green
        @(
            'setup                     Install backend and frontend dependencies',
            'db-up / db-down           Start or stop the PostgreSQL container',
            'db-logs / db-reset        Follow database logs / destroy the data volume',
            'backend-install           Create backend/.venv and install dependencies',
            'backend-dev               Run the API with reload on http://localhost:8000',
            'backend-test              Run backend unit tests',
            'backend-test-integration  Run backend tests marked `integration`',
            'backend-lint              Ruff check + format check',
            'backend-format            Ruff format',
            'backend-lock              Regenerate backend/requirements.lock.txt',
            'migrate / migrate-status  Apply migrations / show the current revision',
            'frontend-install          npm install',
            'frontend-dev              Run Vite on http://localhost:5173',
            'frontend-build            Production build',
            'frontend-test             Run frontend tests once',
            'frontend-lint             ESLint',
            'frontend-format           Prettier write',
            'test / lint               Run both backend and frontend tests / linters'
        ) | ForEach-Object { Write-Host "  $_" }
    }
    'setup' {
        & $PSCommandPath 'backend-install'
        & $PSCommandPath 'frontend-install'
    }

    'db-up' { Invoke-Compose @('up', '-d', 'db') }
    'db-down' { Invoke-Compose @('down') }
    'db-logs' { Invoke-Compose @('logs', '-f', 'db') }
    'db-reset' { Invoke-Compose @('down', '-v') }

    'backend-install' {
        Invoke-Step -Directory $BackendDir -Command 'python' -CommandArgs @('-m', 'venv', '.venv')
        Invoke-Step -Directory $BackendDir -Command $VenvPython -CommandArgs @('-m', 'pip', 'install', '--upgrade', 'pip')
        Invoke-Step -Directory $BackendDir -Command $VenvPython -CommandArgs @('-m', 'pip', 'install', '-e', '.[dev]')
    }
    'backend-dev' { Invoke-Backend @('-m', 'uvicorn', 'app.main:app', '--reload') }
    'backend-test' { Invoke-Backend @('-m', 'pytest') }
    'backend-test-integration' { Invoke-Backend @('-m', 'pytest', '-m', 'integration') }
    'backend-lint' {
        Invoke-Backend @('-m', 'ruff', 'check', '.')
        Invoke-Backend @('-m', 'ruff', 'format', '--check', '.')
    }
    'backend-format' { Invoke-Backend @('-m', 'ruff', 'format', '.') }
    'backend-lock' {
        Assert-Venv
        Invoke-Step -Directory $RepoRoot -Command $VenvPython `
            -CommandArgs @((Join-Path $PSScriptRoot 'lock_backend_deps.py'))
    }
    'migrate' { Invoke-Backend @('-m', 'alembic', 'upgrade', 'head') }
    'migrate-status' { Invoke-Backend @('-m', 'alembic', 'current') }

    'frontend-install' { Invoke-Npm @('install') }
    'frontend-dev' { Invoke-Npm @('run', 'dev') }
    'frontend-build' { Invoke-Npm @('run', 'build') }
    'frontend-test' { Invoke-Npm @('run', 'test:run') }
    'frontend-lint' { Invoke-Npm @('run', 'lint') }
    'frontend-format' { Invoke-Npm @('run', 'format') }

    'test' {
        & $PSCommandPath 'backend-test'
        & $PSCommandPath 'frontend-test'
    }
    'lint' {
        & $PSCommandPath 'backend-lint'
        & $PSCommandPath 'frontend-lint'
    }
}
