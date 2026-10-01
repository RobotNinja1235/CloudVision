@echo off
rem Starts CloudVision: containers, migrations, backend, frontend, scheduler.
rem
rem   start-cloudvision.cmd [-Restart] [-SkipFrontend] [-SkipScheduler] [-NoAutoStartDocker]
rem
rem Runs start-cloudvision.ps1 in a PowerShell process that ignores the machine's
rem execution policy for that one process only, so it works where local scripts are
rem blocked, and returns the script's exit code (0 when everything is up).
rem Only the switches above are forwarded; anything else is refused, not passed on.
setlocal
set "FORWARD="
:next
if "%~1"=="" goto run
if /I "%~1"=="-Restart" goto accept
if /I "%~1"=="-SkipFrontend" goto accept
if /I "%~1"=="-SkipScheduler" goto accept
if /I "%~1"=="-NoAutoStartDocker" goto accept
echo Unsupported argument.
echo Usage: start-cloudvision.cmd [-Restart] [-SkipFrontend] [-SkipScheduler] [-NoAutoStartDocker]
exit /b 2
:accept
set "FORWARD=%FORWARD% %~1"
shift
goto next
:run
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-cloudvision.ps1"%FORWARD%
exit /b %ERRORLEVEL%
