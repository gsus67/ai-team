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

AI Team is a local configurator, not a service. It assumes a single trusted user on their own machine; it defends against other local processes and web pages, not against a compromised account or root.

- **Trusted:** your OS user, the agent CLIs you select (with their own permissions and sandboxes) and the official installers AI Team calls.
- **Untrusted:** web pages and other local users or processes that can reach loopback, text from third parties (memory, agent output, downloaded files), and network responses.
- **Boundaries:** AI Team writes only its own settings and the connections it manages, never real agent profiles without an explicit action; secrets stay in each CLI's store or the keyring and never in logs, QML or backups by default; no `sudo`, no firewall or `.wslconfig` changes; updates install only components you enabled.

## Local web UI

`ai-team web` is off by default and not resident: one process, closed after 30 minutes without use or on `web stop`.

- **Loopback only:** binds `127.0.0.1` on a free port; never `0.0.0.0`.
- **Authentication:** a single-use access code (5 attempts, 10 minutes) passed through the child's stdin, never argv, URLs or logs; then a random in-memory session in an `HttpOnly; SameSite=Strict` cookie.
- **CSRF:** every POST carries a per-session token.
- **Host and Origin:** checked against an exact list (defends against DNS rebinding and cross-site requests); no CORS.
- **CSP:** strict, no inline code, no CDN, no telemetry.
- **Actions:** a closed table of actions mapped to `harness.py` subcommands; no free paths, no terminals, no account sign-in; restore needs the preview token and explicit confirmation.

On WSL2 the Windows browser reaches the loopback through localhost forwarding; `status` reports WSL2 as **not verified** until it is tested on a real installation.

## Pi has no isolation

Pi has no system sandbox or per-tool approval. AI Team does not simulate them: a Pi session runs with your user permissions, so use paid or untrusted models only with consent and prefer Pi on projects you already trust. Claude Code and Codex keep their native permission modes and sandboxes.
