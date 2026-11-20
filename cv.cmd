@echo off
rem CloudVision, one entry for the daily commands - no environment to type.
rem
rem   cv status              where things stand
rem   cv start | restart | stop
rem   cv doctor
rem   cv first-sync          the first sync of the whole system on the present database
rem   cv first-sync -DryRun  only the count of every ServiceNow table
rem   cv fresh -Yes          back up, delete the database, build it again, first sync, start
rem   cv sync-now            the hourly ServiceNow round by hand
rem   cv psql ["SQL"]        psql on this environment's database
rem   cv run <job> [args]    python -m app.jobs.<job> [args] on this environment's database
rem   cv use 5273 | 5173     choose the environment (remembered)
rem   cv help
rem
rem The environment is the one start-cloudvision.cmd remembers (5273 = the fresh database).
rem Runs scripts\cv.ps1 in a PowerShell process that ignores the machine's execution policy for that
rem one process only, and returns its exit code.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\cv.ps1" %*
exit /b %ERRORLEVEL%
