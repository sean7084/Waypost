@echo off
rem Start the Waypost local print agent in the system tray (127.0.0.1:18100 only).
rem Uses the windowed interpreter (pythonw) so no console window is left open.
cd /d "%~dp0"
where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" pyw -3 waypost_print_agent.py %*
) else (
    start "" pythonw waypost_print_agent.py %*
)
