@echo off
rem Start the Waypost local print agent (listens on 127.0.0.1:18100 only).
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 waypost_print_agent.py %*
) else (
    python waypost_print_agent.py %*
)
pause
