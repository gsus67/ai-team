@echo off
rem AI Team local web UI on Windows: double-click this file.
rem It uses WSL2: installs ai-team there if missing (no root) or refreshes a
rem tarball install (not a git clone or a link), starts the server, opens
rem the UI as an app window (Edge, else Chrome) and copies the single-use
rem code to the clipboard.
rem If WSL is missing, or its python3 is too old, it offers to run wsl --install
rem and does it only after a yes. It never elevates itself: Windows shows UAC.
rem wsl -e runs bash directly (no default login shell expanding the snippets).
rem Usage: ai-team-web.cmd [stop] [distro]   (no distro = default WSL distro)
rem The bash snippets below use no double quotes and no percent signs because
rem they travel inside a cmd double-quoted argument to wsl.exe.
setlocal
set "WSLEXE=%SystemRoot%\System32\wsl.exe"
set "PSEXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "CHOICE=%SystemRoot%\System32\choice.exe"
set "MODE=start"
set "DISTRO=%~1"
if /i "%~1"=="stop" set "MODE=stop"
if /i "%~1"=="stop" set "DISTRO=%~2"
set "WSLARGS="
set "RC=0"
if not "%DISTRO%"=="" set WSLARGS=-d "%DISTRO%"

set "PB=export PATH=$HOME/.local/bin:$PATH;"
set "P1=%PB%"
set "P1=%P1% [ $(id -u) -ne 0 ] || { echo 'You are root in this distro (a fresh distro may default to root). AI Team is not installed as root: set a normal default user (a default= line under [user] in /etc/wsl.conf, then wsl --shutdown) and run this again.'; exit 3; }; python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || { echo 'AI Team needs python3 3.11 or newer. Use Ubuntu 24.04: in PowerShell run wsl --install -d Ubuntu-24.04 (a plain apt install python3 does not give 3.11 on Ubuntu 22.04), or install python 3.11+ in this distro yourself. This launcher never runs sudo.'; exit 7; };"
set "P1=%P1% d=$HOME/.local/share/ai-team; if [ -x $d/bin/ai-team ] && [ ! -L $d ] && [ ! -e $d/.git ]; then"
set "P1=%P1% if echo 'Checking for updates...'; t=$(mktemp -d $d.XXXXXX) && curl -fsSL --connect-timeout 15 --max-time 60 https://codeload.github.com/gsus67/omarchy-ai-team/tar.gz/refs/heads/main | tar xz --warning=no-timestamp --strip-components=1 -C $t && [ -x $t/bin/ai-team ]; then"
set "P1=%P1% if mv -T $d $d.old.$$ && { mv -T $t $d || { mv -T $d.old.$$ $d; false; }; }; then rm -rf $d.old.$$; else echo 'Warning: could not install the update; using the installed version.'; fi;"
set "P1=%P1% else echo 'Warning: could not check for updates; using the installed version.'; fi; rm -rf $t; fi;"
set "P1=%P1% command -v ai-team >/dev/null 2>&1 && exit 0;"
set "P1=%P1% command -v curl >/dev/null 2>&1 || { echo 'curl is missing. Run this yourself in Ubuntu: sudo apt update && sudo apt install -y curl'; exit 3; };"
set "P1=%P1% d=$HOME/.local/share/ai-team; echo 'Installing AI Team in ~/.local/share/ai-team (no root, no git)...';"
set "P1=%P1% { [ -x $d/bin/ai-team ] || { [ ! -e $d ] || { echo 'The folder ~/.local/share/ai-team exists but is incomplete: remove it and run this again'; exit 4; }; mkdir -p $HOME/.local/share && t=$(mktemp -d $HOME/.local/share/ai-team.XXXXXX) && curl -fsSL --connect-timeout 15 --max-time 300 https://codeload.github.com/gsus67/omarchy-ai-team/tar.gz/refs/heads/main | tar xz --warning=no-timestamp --strip-components=1 -C $t && mv $t $d || { rm -rf $t; exit 4; }; }; } && mkdir -p $HOME/.local/bin && ln -sf $d/bin/ai-team $HOME/.local/bin/ai-team || exit 4;"
set "P1=%P1% command -v ai-team >/dev/null 2>&1 || { echo 'ai-team was installed but is not in PATH'; exit 4; }"
set "P2=%PB% s() { o=$(ai-team web start 2>&1 </dev/null) || { cat <<<$o >&2; exit 5; }; c=$(LC_ALL=C grep -oE '[A-Z2-9]{4}-[A-Z2-9]{4}' <<<$o | head -n 1); };"
set "P2=%P2% s; [[ -n $c ]] || { ai-team web stop >/dev/null 2>&1; s; };"
set "P2=%P2% u=$(LC_ALL=C grep -o 'http://127[.]0[.]0[.]1:[0-9]*/' <<<$o | head -n 1);"
set "P2=%P2% [[ -n $u && -n $c ]] || { cat <<<$o >&2; ai-team web stop >/dev/null 2>&1; exit 6; };"
set "P2=%P2% k=0; echo -n $c | clip.exe 2>/dev/null && k=1; echo AITEAM $u $c $k"
set "P3=%PB% echo 'Press Enter here to stop the web server (closing this window leaves it running; it stops by itself after 30 min without use).'; read -r x || exit 0; ai-team web stop"
set "P4=%PB% ai-team web stop"

if not exist "%WSLEXE%" goto nowsl
"%WSLEXE%" %WSLARGS% -e bash -lc "exit 0" <nul >nul 2>&1
if not "%errorlevel%"=="0" goto nowsl
if "%MODE%"=="stop" goto dostop

"%WSLEXE%" %WSLARGS% -e bash -lc "%P1%"
if "%errorlevel%"=="7" goto oldpy
if not "%errorlevel%"=="0" goto fail

set "URL="
set "CODE="
set "COPIED="
rem The command inside for /f must not start with a quote (cmd would strip it).
for /f "tokens=1-4" %%a in ('%WSLEXE% %WSLARGS% -e bash -lc "%P2%"') do if "%%a"=="AITEAM" set "URL=%%b" & set "CODE=%%c" & set "COPIED=%%d"
if "%URL%"=="" goto fail
if "%CODE%"=="" goto fail

echo.
echo AI Team web UI: %URL%
echo Single-use sign-in code (valid 10 min): %CODE%
if "%COPIED%"=="1" (echo Code copied to the clipboard: paste it ^(Ctrl+V^) in the sign-in page.) else (echo Could not copy it to the clipboard: type it in the sign-in page.)
set "CODE="

set "BROWSER="
for %%p in ("%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe") do if not defined BROWSER if exist %%p set "BROWSER=%%~p"
if not defined BROWSER goto plain
rem --user-data-dir: separate profile (one folder per browser), so --app opens its own window even if the
rem browser is already running, and your own profile and cookies are not touched.
for %%f in ("%BROWSER%") do set "BNAME=%%~nf"
start "" "%BROWSER%" --app=%URL% --user-data-dir="%LOCALAPPDATA%\ai-team-web\%BNAME%" --no-first-run --window-size=640,680
goto wait
:plain
echo.
echo Neither Edge nor Chrome was found. Opening the default browser instead.
echo If that is Internet Explorer 11 it will NOT work: install Edge or Chrome.
start "" %URL%
:wait
echo.
"%WSLEXE%" %WSLARGS% -e bash -lc "%P3%"
if not "%errorlevel%"=="0" goto fail
goto end

:dostop
"%WSLEXE%" %WSLARGS% -e bash -lc "%P4%"
if not "%errorlevel%"=="0" goto fail
goto end

:nowsl
set "RC=1"
echo.
echo ERROR: WSL2 with a Linux distribution (and bash) did not respond. It is required (Windows 10 2004 or later, or Windows 11).
echo Open PowerShell as administrator and run: wsl --install
echo Then restart Windows, open Ubuntu once and create your Linux user. Run this file again afterwards.
echo If you passed a distro name, check it with: wsl -l -v
if "%MODE%"=="stop" goto end
if not exist "%WSLEXE%" goto end
echo.
"%CHOICE%" /c SN /m "Install WSL with Ubuntu 24.04 now (S = yes, N = no)"
if not "%errorlevel%"=="1" goto end
echo Windows now asks for administrator permission to run: wsl --install -d Ubuntu-24.04
echo Create your Linux user when Ubuntu asks, then type exit to continue here.
"%PSEXE%" -NoProfile -Command "$ErrorActionPreference = 'Stop'; $p = Start-Process -Verb RunAs -PassThru -Wait -FilePath '%WSLEXE%' -ArgumentList '--install','-d','Ubuntu-24.04'; exit $p.ExitCode"
set "PSRC=%errorlevel%"
if "%PSRC%"=="3010" echo Installed. Code 3010 means success: restart Windows to finish.
if "%PSRC%"=="3010" set "PSRC=0"
if not "%PSRC%"=="0" echo Not installed: the administrator step failed or was refused.
if not "%PSRC%"=="0" goto end
echo.
echo Next: restart Windows if it asks, open Ubuntu 24.04 once and create your Linux user, not root
echo (type exit if its prompt stays open). Then double-click this file again.
echo If the administrator window closed with an error, run that command there yourself to read it.
echo If another distro is your default, run: ai-team-web.cmd Ubuntu-24.04
goto end

:oldpy
set "RC=1"
echo.
"%CHOICE%" /c SN /m "Install Ubuntu 24.04 in WSL now (S = yes, N = no)"
if not "%errorlevel%"=="1" goto end
echo Create your Linux user when Ubuntu asks, then type exit to continue here.
"%WSLEXE%" --install -d Ubuntu-24.04
echo.
echo If that reported no error: create your Linux user if asked, and type exit if an Ubuntu prompt stays open.
echo Then run in PowerShell: wsl --set-default Ubuntu-24.04
echo and double-click this file again. Or keep your default and run: ai-team-web.cmd Ubuntu-24.04
goto end

:fail
set "RC=1"
echo.
echo ERROR: AI Team web could not start or stop (see the messages above).
echo Check that WSL, python3 3.11+ and curl are installed in the distro.
:end
pause
exit /b %RC%
