@echo off
rem Opens the AI Team local web UI inside WSL2.
rem Usage: ai-team-web.cmd [distro]   (no argument = default WSL distro)
setlocal
set "WSLEXE=%SystemRoot%\System32\wsl.exe"
if not "%~1"=="" goto named
"%WSLEXE%" -- bash -lc "ai-team web open"
if not "%errorlevel%"=="0" goto fail
echo.
echo When you finish, close it with: wsl -- bash -lc "ai-team web stop"
goto end
:named
"%WSLEXE%" -d "%~1" -- bash -lc "ai-team web open"
if not "%errorlevel%"=="0" goto fail
echo.
echo When you finish, close it with: wsl -d "%~1" -- bash -lc "ai-team web stop"
goto end
:fail
echo.
echo ERROR: "ai-team web open" failed. Check that WSL and ai-team are installed.
:end
pause
