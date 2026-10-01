@echo off
rem Stops CloudVision's own processes and containers - and nothing else.
rem
rem   stop-cloudvision.cmd [-KeepContainers] [-KeepWsl]
rem
rem   -KeepContainers  stop only the host processes; PostgreSQL and the embedding
rem                    service keep running (and Docker Desktop / WSL stay up).
rem   -KeepWsl         stop CloudVision completely but leave Docker Desktop / WSL
rem                    running instead of releasing their memory.
rem
rem Runs stop-cloudvision.ps1 in a PowerShell process that ignores the machine's
rem execution policy for that one process only, and returns the script's exit code
rem (0 when everything it owns is stopped). Only the switches above are forwarded;
rem anything else is refused, not passed on.
setlocal
set "FORWARD="
:next
if "%~1"=="" goto run
if /I "%~1"=="-KeepContainers" goto accept
if /I "%~1"=="-KeepWsl" goto accept
echo Unsupported argument.
echo Usage: stop-cloudvision.cmd [-KeepContainers] [-KeepWsl]
exit /b 2
:accept
set "FORWARD=%FORWARD% %~1"
shift
goto next
:run
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-cloudvision.ps1"%FORWARD%
exit /b %ERRORLEVEL%
