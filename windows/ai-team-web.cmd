@echo off
rem Opens the AI Team local web UI inside WSL2.
rem Usage: ai-team-web.cmd [distro]   (no argument = default WSL distro)
setlocal
if not "%~1"=="" goto named
wsl -- bash -lc "ai-team web open"
echo.
echo When you finish, close it with: wsl -- bash -lc "ai-team web stop"
goto end
:named
wsl -d "%~1" -- bash -lc "ai-team web open"
echo.
echo When you finish, close it with: wsl -d "%~1" -- bash -lc "ai-team web stop"
:end
pause
