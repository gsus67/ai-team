# Security

Report vulnerabilities privately through GitHub Security Advisories on this repository.

AI Team runs with your user permissions and configures the agent CLIs you select.
It stores settings and memory owner-only and keeps no credentials.
Agent logins stay in each CLI's own store. The Pi extension for Nous sends OAuth
tokens only to the fixed Nous Portal and keeps them in the encrypted keyring through
`secret-tool`, with no plain-text fallback; Pi's `auth.json` holds only placeholders.
Other Pi logins, such as an API key entered in `/login`, are written in plain text
by Pi itself.

## Threat model and boundaries

AI Team is a local configurator, not a service. It assumes a single trusted user on their own machine; it defends against web pages and, within the limits listed under residual risks, other local users; it does not defend against a compromised account, root or hostile processes running as your user.

- **Trusted:** your OS user, the agent CLIs you select (with their own permissions and sandboxes) and the official installers AI Team calls.
- **Untrusted:** web pages and other local users or processes that can reach loopback (see residual risks), text from third parties (memory, agent output, downloaded files), and network responses.
- **Boundaries:** AI Team writes only its own settings and the connections it manages, never real agent profiles without an explicit action; secrets stay in each CLI's store or the keyring and never in logs, QML or backups by default; no `sudo`, no firewall or `.wslconfig` changes; updates install only components you enabled.

## Local web UI

`ai-team web` is off by default and not resident: one process, closed after 30 minutes without use or on `web stop`.

- **Loopback only:** binds `127.0.0.1` on a free port; never `0.0.0.0`.
- **Authentication:** a single-use access code (5 attempts, 10 minutes) passed through the child's stdin, never argv, URLs or logs; then a random in-memory session in an `HttpOnly; SameSite=Strict` cookie.
- **CSRF:** every POST made with a session carries a per-session token. `/api/login` is the exception: there is no session yet, so it requires a valid Host, a valid Origin and the single-use access code instead.
- **Host and Origin:** checked against an exact list (defends against DNS rebinding and cross-site requests); no CORS.
- **CSP:** strict, no inline code, no CDN, no telemetry.
- **Actions:** a closed table of actions mapped to `harness.py` subcommands; no free paths or free text; `agent-open` can start a local terminal running the chosen installed and selected agent (an id from a fixed list); on WSL2 that Windows terminal gets back only the server's folder (`$HOME` instead of a `/mnt/<letter>` folder) and `PATH`, plus the profile variables AI Team sets, not XDG paths, proxies or the rest of the environment; the only account sign-in is Codex's device-auth flow (`agent-login-start`/`-cancel`, outside the command table, fixed argv `codex login --device-auth`, no API keys): the process lives in memory for at most 15 minutes, only the validated URL (`https://auth.openai.com/codex/device`) and the one-time code are kept, they are shown only to the web session that started it, never logged or written to disk, and the process is killed on cancel, expiry, web logout or server stop; the person approves in their own browser with their own account. Session state (`codex login status`, `claude auth status`, `agy login --status`, `muse usage`) is read from exit codes only and the output is discarded (for Muse only, stderr is read in memory, capped at 4 KiB, to recognise its "not logged in" message, and then discarded). The status commands run with the base profile's environment (`CODEX_HOME=~/.codex`, no `CLAUDE_CONFIG_DIR`). Restore needs the preview token and explicit confirmation.

### Residual risks

- **Cookies are not isolated by port.** Browsers scope cookies by host, not port, so another server open in the same browser on `127.0.0.1` (or `localhost`, whichever hostname you used) would receive the session cookie. Mitigations: `SameSite=Strict`, a session that expires after 30 minutes of inactivity and the closed table of actions. This is a residual risk, not full protection against other local processes or servers.
- **CI images use tags, not digests.** The container images in `.github/workflows/ci.yml` are pinned by tag, so a retagged image would be picked up on the next run.
- **The Windows launcher can start `wsl --install`.** Only when WSL does not respond (or the distro's Python is older than 3.11) and only after the user answers `S`. It never elevates itself: in the first case Windows shows its UAC prompt to the user, only for `wsl.exe --install -d Ubuntu-24.04`; in the second it runs that command without elevation. The first is the only step the launcher requests as administrator; if the other one fails for lack of permissions, run it yourself in PowerShell as administrator. If you accept the UAC prompt with another administrator's credentials, Ubuntu may end up registered in that other account. Not verified on Windows.
- **The Windows launcher downloads `refs/heads/main` without a checksum.** `windows/ai-team-web.cmd` installs AI Team in WSL from the `main` branch tarball (`codeload.github.com`), protected only by TLS: no pinned commit, signature or hash, and `main` can change at any time.
- **`ruff` is installed without `--require-hashes`.** Its integrity is not checked beyond what the package index provides.

On WSL2 the Windows browser reaches the loopback through localhost forwarding. It was tested only partially. In a Windows 10 LTSC 2021 VM with WSL2, Ubuntu 22.04 (Python 3.11 linked) and Edge, the `windows/ai-team-web.cmd` launcher (installs `ai-team` in WSL, opens an Edge/Chrome app window with its own profile folder per browser under `%LOCALAPPDATA%\ai-team-web` and copies the single-use code to the clipboard) was verified for tarball install, start, address and code extraction, clipboard copy, the `msedge --app` window, sign-in and UI, and the error path for Python older than 3.11. The changes made afterwards (root refusal, `curl` timeouts, per-browser profile folder, per-user Chrome path) were checked only on Linux (bash snippets, `shellcheck`). Everything else is **not verified** (`stop`, the distro argument, Chrome, Windows 11, Windows 10 non-LTSC, `wsl --install` from scratch, Ubuntu 24.04, a root default user, Firefox, longer idle periods), and `status` keeps reporting WSL2 as `verified: false`.

## Pi has no isolation

Pi has no system sandbox or per-tool approval. AI Team does not simulate them: a Pi session runs with your user permissions, so use paid or untrusted models only with consent and prefer Pi on projects you already trust. Claude Code and Codex keep their native permission modes and sandboxes.
