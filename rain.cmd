@echo off
setlocal
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0obfuscation_rain.py" %*
) else (
    python "%~dp0obfuscation_rain.py" %*
)
