# AI Team

[Español](README.es.md)

Desktop bar panel that makes your selected AI agents work as one team. It configures the tools you already use and adds no agent, orchestrator or memory engine of its own.

- **Agents:** Claude Code, Codex, Codex-2, Pi, Muse Code and Antigravity, through their own CLIs, logins and permissions.
- **Team:** assign a model and effort to Plan, Code, Review and Simple tasks, with allowed alternatives if a model does not respond.
- **Quality:** Superpowers as the working method.
- **Shared memory:** ECC Memory Vault, local and open source, with one memory per project.
- **Tokens and security:** a catalog of local tools that agents use before inference.
- **Design:** three skills for web interfaces, off by default and available on Claude, Codex and Pi (not Muse or Antigravity): `frontend-design` from `anthropics/skills` (Apache-2.0), Impeccable from `pbakaus/impeccable` (Apache-2.0) and the web interface guidelines from `vercel-labs/web-interface-guidelines` (MIT). Downloads pinned versions only when enabled (requires `git` and network); disabling removes the connection and keeps the files. When used, Impeccable downloads its own engine from its releases with checksum verification, asks about telemetry and checks for updates. AI Team connects no hooks, although Impeccable ships a command that would install them if you ask; the startup instruction asks not to share usage data even if Impeccable asks.
- **Maintenance:** updates, memory backups, export and restore from the panel.

## Requirements

Omarchy shell, Python 3 and mise. Node is reused or prepared with mise when memory is enabled. The Nous OAuth login needs `secret-tool` and an unlocked keyring.

mise installs and updates of agent CLIs and helper tools keep your own `MISE_MINIMUM_RELEASE_AGE` (supply-chain protection). If a brand-new release is blocked by it, opt out explicitly for that run with `AI_TEAM_ALLOW_FRESH_RELEASES=1`; AI Team then sets `MISE_MINIMUM_RELEASE_AGE=0` for its own mise calls only.

## Install

```sh
omarchy plugin add https://github.com/gsus67/omarchy-ai-team.git --enable
```

Update with `omarchy plugin update gsus67.ai-team`. The plugin then restarts the Omarchy shell once so no old code stays loaded; your windows stay open.

Remove it with `omarchy plugin remove gsus67.ai-team`. Disable each objective in the panel first to withdraw what it configured.

### Swayshell

Build the module directory and install it with `swayshellctl`:

```sh
python3 tools/swayshell_module.py build --out /tmp/ai-team
swayshellctl module install /tmp/ai-team --enable --yes
```

## Standalone install (no desktop)

On Fedora, Debian, Ubuntu or WSL2 you need no Omarchy or Swayshell: clone the repository and use the CLI and the local web UI. Requires Python 3.11+ (Node and mise only when you enable memory; mise also if AI Team is to install the agent CLIs, otherwise install them with their official method, and to install or update catalog utilities) and a modern browser for the web UI (Internet Explorer 11 is not supported: the UI uses ES6).

```sh
git clone https://github.com/gsus67/omarchy-ai-team.git
cd omarchy-ai-team
bin/ai-team setup        # terminal wizard, see below
bin/ai-team web open     # local web UI, see below
```

Optional: link `bin/ai-team` into a directory of your `PATH`. Without Omarchy or Swayshell the panel and "open terminal" are unavailable; the CLI, memory, backups and the web UI keep working. Exception: on WSL2, **Open** in the web UI does open a Windows terminal through `cmd.exe`/`wsl.exe` (**not verified** on real Windows). `make check-core` runs the validator (skipped without `omarchy`) and the tests, with no QML lint or Wayland smoke.

## Terminal setup (no panel)

On Linux without a supported desktop bar, configure AI Team from the terminal without adding another agent or service:

```sh
python3 backend/harness.py setup
```

In an interactive terminal, press Enter to keep any current value; the wizard shows the exact `backend/harness.py` commands and asks for confirmation before writing. For non-interactive use, pass flags with `--dry-run` to preview or `--yes` to apply (add `--json` for structured output):

```sh
python3 backend/harness.py setup --agents claude,codex --default claude \
  --goals superpowers,memory,team,local-tools,design --usage-guard 90 --dry-run
```

Available flags: `--agents`, `--default`, `--goals`, `--team recommended|keep`, `--role role=agent:model[:effort]`, `--github-flow on|off`, `--second-coder on|off`, `--usage-guard 90|off`, `--language system|es|en`, `--launcher-menu on|off` (only when a panel host is detected), `--dry-run`, `--json` and `--yes`.

The wizard only reports missing CLIs or profiles; it never installs CLIs or creates accounts. Sign in with each CLI or `python3 backend/harness.py authenticate-profile <id>`, and configure backups or advanced context settings with `memory-configure` and `context-set`. Changes take effect in new sessions.

## Local web UI (optional)

```sh
bin/ai-team web start     # prints the local address and a single-use access code
bin/ai-team web status
bin/ai-team web open      # also opens the default browser
bin/ai-team web stop      # revokes every session; no process is left
```

Off by default and not a resident service: `start` launches one process that listens only on `127.0.0.1` on a free port and closes itself after 30 minutes without use (or if the code expires unused). The code is shown once in the terminal and goes through the child's stdin, never argv, URLs or logs; it works once, has 5 attempts and lasts 10 minutes. The session is random, kept in memory, in an `HttpOnly; SameSite=Strict` cookie, with a CSRF token on every POST made with a session (`/api/login` has no session yet and requires Host, Origin and the single-use code instead). Host and Origin are checked against an exact list, there is no CORS, and the page ships with a strict CSP (no inline code, no CDN, no telemetry). It is a thin client of `harness.py`: every change is written by the same subcommands the CLI and the panel use, so all three show the same state. It shows each agent's session state and can sign in Codex with its device-auth flow (you approve in your own browser; only the link and the one-time code reach the page, in memory, for the session that asked); for the other agents it shows the command to run in your terminal. The only terminal it opens is **Open** on an installed, selected agent; it takes no free paths and does not change the backup destination; restoring needs the preview token and an explicit confirmation. No sudo or firewall changes.

## Windows (WSL2)

The easiest way to use `ai-team web` on Windows is WSL2 plus the launcher [`windows/ai-team-web.cmd`](windows/ai-team-web.cmd): **double-click it** and it does the rest. There is no native Windows Python build: the backend needs Linux (`fcntl`). Internet Explorer 11 is not supported (the UI uses ES6).

### Install from scratch

1. Download the [repository ZIP](https://github.com/gsus67/omarchy-ai-team/archive/refs/heads/main.zip), extract it and keep `windows\ai-team-web.cmd`.
2. Double-click it (if Windows warns about a downloaded file, you have to allow it). If WSL is missing it asks whether to install WSL with Ubuntu 24.04: answer `S` (yes) and accept the Windows administrator prompt. Restart Windows if asked, open Ubuntu once and create your Linux user (not root).
3. Double-click it again.

This from-scratch path is **not verified** yet.

One-time requirements:

1. Windows 10 version 2004 (build 19041) or later, or Windows 11, with WSL2 and a distro. In PowerShell **as administrator**: `wsl --install` (Ubuntu by default), restart Windows, open Ubuntu once and create your Linux user. The launcher offers to run `wsl --install -d Ubuntu-24.04` for you, only after you answer `S` (Windows then asks for administrator permission). The distro's default user must not be root: if it is, the launcher warns and exits with code 3 without installing anything (set a normal default user, for example with a `default=` line under `[user]` in `/etc/wsl.conf`, then `wsl --shutdown`).
2. `python3` 3.11 or newer and `curl` inside the distro. Ubuntu 24.04 ships Python 3.12; Ubuntu 22.04 ships 3.10 and is not enough, and `apt install python3` does not fix that (check with `python3 --version`): use Ubuntu 24.04 (the launcher offers `wsl --install -d Ubuntu-24.04` and runs it if you answer `S`; then make it the default with `wsl --set-default Ubuntu-24.04` or pass it as the argument) or install Python 3.11+ yourself. If `curl` is missing the launcher prints the exact `sudo apt ...` command: run it yourself in Ubuntu; the launcher never runs `sudo`.
3. Microsoft Edge (included in Windows 10/11) or Google Chrome.

Get `ai-team-web.cmd` with **Code → Download ZIP** on the GitHub page of the repository (not the «raw» view, and not by copy-pasting its text: it must keep its CRLF line endings, which `.gitattributes` requests for `*.cmd`; that the GitHub ZIP keeps them is **not verified**), extract it, put `windows\ai-team-web.cmd` in any folder or on the Desktop and double-click it. It:

- checks that `wsl.exe` and a distro exist; otherwise it explains what to do and, except with `stop` or when `wsl.exe` is missing, offers to install WSL with Ubuntu 24.04;
- on every start, if `~/.local/share/ai-team` is a tarball install (no `.git` folder, not a link), refreshes it from `main` before starting the server; if the download or the swap fails (for example offline) it warns and continues with the installed version;
- if `ai-team` is not in the `PATH` inside WSL, installs it without root: downloads the `main` branch tarball of this repository with `curl` (no git, so the repository must be public; timeouts of 15 s to connect and 300 s in total; no checksum, only TLS) into a temporary folder and moves it to `~/.local/share/ai-team`, plus a symlink `~/.local/bin/ai-team`;
- starts the server with `ai-team web start`, not `web open` (which would use the default Windows browser, possibly Internet Explorer 11). If a server was already running it restarts it, because the single-use code is only shown at startup;
- opens the UI as an **application window**: `msedge.exe --app=<address>`, or `chrome.exe --app=<address>` if Edge is missing (looked up in `Program Files`, `Program Files (x86)` and `%LOCALAPPDATA%\Google\Chrome\Application`), or the default browser as a last resort (with a warning that Internet Explorer 11 does not work). It always passes its own browser profile, one folder per browser (`--user-data-dir=%LOCALAPPDATA%\ai-team-web\msedge` or `...\chrome`, created on first run), so the app window opens even if Edge is already running and your own profile and cookies are not used;
- shows the single-use code in the console and **copies it to the clipboard** (`clip.exe`, run from WSL so the code is not placed in any Windows command line): paste it (Ctrl+V) in the sign-in page; if the copy fails it says so and you type the code. The code works once, has 5 attempts and lasts 10 minutes; it never goes in the URL, a file or a log. It stays in the clipboard until something else overwrites it (it is only good for one sign-in and 10 minutes, but do not paste it elsewhere). If nobody signs in within 10 minutes (the code expires) the server shuts itself down: run the launcher again;
- stays open and offers to stop the server (press Enter). If you just close the console, the server keeps running and stops by itself after 30 minutes without use. Stop it later with `ai-team-web.cmd stop`.

Pass a distro name as the argument (`ai-team-web.cmd Ubuntu-24.04`, `ai-team-web.cmd stop Ubuntu-24.04`) or none for the default distro. It never elevates itself, never uses `sudo` and edits neither Windows Firewall nor `.wslconfig`. The only step the launcher requests as administrator is `wsl --install -d Ubuntu-24.04` when WSL does not respond, after you answer `S`, through the Windows prompt; if the other one (the same command, offered for an old Python) fails for lack of permissions, run it yourself in PowerShell as administrator. If you accept the UAC prompt with another administrator's credentials, Ubuntu may end up registered in that other account. Apart from what that command installs, the only things it creates are the install in WSL (if missing, or its update) and the browser profile folders above.

A tarball installation **updates itself** when you open the launcher (your data and settings live elsewhere; anything you edit inside `~/.local/share/ai-team` is overwritten). A git clone or a link is never touched: update it yourself. The launcher itself (`.cmd`) is not updated by this: download it again. This automatic update is **not verified** on real Windows.

Manual alternative, without the launcher: inside the distro, in your Linux home (not under `/mnt/c`), clone as in [Standalone install](#standalone-install-no-desktop), link `bin/ai-team` into `~/.local/bin` (`mkdir -p ~/.local/bin && ln -s "$PWD/omarchy-ai-team/bin/ai-team" ~/.local/bin/ai-team`), run `ai-team web open`, open the printed address in a modern browser, enter the code and finish with `ai-team web stop`.

The web UI listens only on `127.0.0.1` (Windows reaches WSL's loopback through localhost forwarding). WSL2 may shut the distro down when idle (`instanceIdleTimeout`, about 15 s); the launcher keeps its `wsl.exe` session open while the console waits, which is meant to keep the distro alive (not verified). If the web UI stops responding, run the launcher again.

**Verified** in a Windows 10 LTSC 2021 (build 19044) VM with WSL2 and Ubuntu 22.04 with Python 3.11 linked: the launcher installs `ai-team` from the tarball, starts the server, extracts the address and the code, copies the code to the clipboard (`clip.exe`), opens the `msedge --app` window, signs in and the UI works; with Python older than 3.11 it prints its error message and stops. On Linux, the bash snippets of the launcher (syntax, `shellcheck`, and `start`/`stop` with a simulated `ai-team`). An earlier shortcut that only ran `ai-team web open` showed its address and code, and 90 s after closing it the server still answered.

**Not verified:** `stop`, the distro argument, Chrome (including the per-user `%LOCALAPPDATA%` path), Windows 11, Windows 10 other than LTSC, `wsl --install` from scratch, Ubuntu 24.04, the from-scratch guide and both install offers (`choice`, the administrator prompt, the Python one), a distro whose default user is root (the new refusal), the missing `curl`/WSL messages, the Internet Explorer fallback, whether `--no-first-run` has any effect in Edge, whether the server survives closing the console for long periods, Firefox and full use of every feature. The changes made after the VM test (root refusal, `curl` timeouts, one profile folder per browser, the per-user Chrome path) were checked only on Linux (syntax and `shellcheck` of the snippets; the file is ASCII with CRLF). `status` always reports `verified: false` on WSL2. It only detects and reports, it never changes anything: WSL kernel or `WSL_DISTRO_NAME`/`WSL_INTEROP`, active systemd (`/run/systemd/system`), session D-Bus, keyring (`secret-tool`/`gnome-keyring`), a browser (`wslview`, then `cmd.exe`, then `xdg-open`) and data under `/mnt/c`.

- The web UI can now open the AI: **Open** on an installed, selected agent starts a Windows terminal (`cmd.exe` and `wsl.exe` must be available) running that agent in the same distro. It opens in the web server's folder, or in your `$HOME` if that folder is on a Windows drive (`/mnt/<letter>`). In the opened terminal only the server's folder and `PATH` are restored, plus the profile variables AI Team sets; not XDG paths, proxies or the rest of the environment. It was tested only with simulated `cmd.exe`/`wsl.exe`: **not verified** on real Windows.
- `ai-team web open` opens the Windows browser with `wslview` or `cmd.exe` if present; otherwise, or if the launcher fails to run, it prints the address.
- Scheduled backups need systemd (`systemd=true` in `/etc/wsl.conf`); the Nous login needs D-Bus and a keyring.

## Platforms

| Platform | Interface | Status |
| --- | --- | --- |
| Fedora + SwayShell | Native QML panel (main) + CLI + web | Not verified here |
| Arch + Omarchy | Native QML panel + CLI + web | Compatible |
| Fedora / Debian / Ubuntu | Web + CLI | `make check-core` in CI (skipped while the repository is private; no green run recorded yet) |
| Windows 10/11 + WSL2 | Web + CLI | Windows 10 LTSC 2021 (VM) + Ubuntu 22.04: `.cmd` launcher install, sign-in and UI from Edge verified; Windows 11, Chrome, Ubuntu 24.04 and `stop` not verified |

## Limits

- No orchestrator, router or memory of its own: agents keep their own permissions, models and logins.
- The web UI is local only (`127.0.0.1`), off by default and closes after 30 minutes without use; it takes no free paths, opens a terminal only to run the agent you choose and signs in no accounts except Codex's device-auth flow.
- Pi has no system sandbox or per-tool approval; AI Team does not simulate them.
- CI covers the core only; qmllint and the Wayland smoke test run locally.
- Changes apply to new sessions, never to open ones. See [SECURITY.md](SECURITY.md).

## Use

1. Click the bar icon and select your agents. Finish each login in **Settings** if needed.
2. Turn on the objectives you want. In **Settings → Team**, adjust the models.
3. Open your agent from the panel and ask in natural language: "let's work on project X". It loads that project's memory, and several projects in one session stay separate.

**Antigravity (`agy`)** uses `--mode plan` for Review, Simple tasks and Plan, and `--mode accept-edits` for Code without an OS sandbox. In plan mode, `agy` stores artifacts in its internal directory. The panel reads the Google AI Pro account quota from `agy usage`. Use **Settings** to sign in.

**Prepare an agent in one step:** in **Settings**, open the agent and press **Prepare and use as default**. On a new install this turns on every goal; if you already have preferences, it keeps them. It only touches that profile and never changes your session, your model or payments. Codex-2 must already exist: no other account is created.

**Repair on opening:** each time you open the panel, what you marked is checked and anything missing is repaired, once. It installs nothing, queries no provider and leaves unmarked profiles alone. If a dependency is missing or there is a conflict, the agent says so in **Settings** and you can retry. An agent being **Ready** means its CLI loaded the configuration; it does not check your login or that the model answers. **Check with AI** is for that.

**New or restored machine:** restore the backup in **Shared memory** before choosing agents; reviewing the file prepares ECC if needed and restoring connects no agent. If your projects moved to another folder, give the new folder of each one before confirming; otherwise their memories stay tied to the original path. `compartido` depends on no folder. Then mark your agents.

**Only Pi:** with Pi and Nous as the only CLI, the free models cover every role, with Code and Review on different models when there is more than one. Turn on Nous in the Pi page first. **These models have no sandbox or per-tool approval: they can change files or run commands without asking.** Asking Review to only read is an instruction, not isolation. Work in a worktree and check the diff. They are used in catalog order: there is no data that would rank them by quality.

Common rules live in a project called `compartido`. Only repositories directly under `~/Work` can be named from another folder.

**Save and stop:** at 90 % of the 5-hour or weekly usage of Claude or Codex, sessions are told to stop and leave a detailed handoff in the project memory. Change the limit or turn it off in **Settings → Team**. Codex asks you to approve this once with `/hooks`.

**Code 2:** optional and off by default in **Settings → Team**, it adds a second coder in parallel with one Git worktree per writer and handoff at 95 % quota. That 95 % (5-hour) or 98 % (weekly) handoff applies to the coders, while the 90 % **Save and stop** notice applies to the leading session. The handoff is not automatic: the leading session (the Chief) applies it when it sees the warning, and the plugin runs nothing. The "Antigravity" quota is the one from `agy usage`, agy's own, not the Gemini app's, which is a separate counter.

Pi with Nous only offers free models. Grok through xAI is paid and needs your explicit consent. Only account errors pause Nous for every session. Nous does not publish an OAuth client for third parties, so that login uses the Hermes client and may stop working; API keys entered with `/login nous` are stored by Pi in plain text.

## Per-launch context

Panel launches and Team recipes read the plugin JSON's `context` section (`$XDG_CONFIG_HOME/omarchy-ai-team/settings.json`, default `~/.config/omarchy-ai-team/settings.json`). They affect new processes only, preserving native model, permissions and sandbox. They never write CLI global settings or modify existing sessions.

```json
{
  "context": {
    "enabled": true,
    "apply": "launch",
    "compact_at_tokens": 150000,
    "compact_floor_tokens": 70000,
    "roles": {"jefe": {"compact_at_tokens": 100000}},
    "dump_state_before": true,
    "chief_brief": "memory_index",
    "worker_report_max_tokens": 800,
    "worker_report_on": ["milestone", "blocked"]
  }
}
```

All numbers are adjustable recommendations. Each role (`jefe`, `plan`, `code`, `review`, `simple`) can override threshold, floor and report budget. Pass `--context-override '{"compact_at_tokens":180000,"reason":"finish a debugging boundary"}'` for an explicit, reasoned invocation exception: invocation > role > settings > defaults, without saving it. `apply=launch` and global configuration isolation are fixed. Claude's native threshold range is 100000–1000000. `enabled=false` preserves native arguments, environment and output, including the absence of report filtering; it also supports reasoned invocation exceptions. Authentication is excluded.

Each invocation gets a UUID and frozen cwd, using ECC's existing project/worktree identity. Agents submit explicit JSON on stdin with lists `plan`, `decisions`, `files`, `errors`, `pending`, and optional booleans `safe_boundary`, `debug`, to the checkpoint command shown in their instructions (`python3 backend/context_state.py checkpoint`, or `python3 backend/harness.py context-checkpoint`). ECC saves and reads back the handoff; no conversation or tool-log extraction occurs. PreCompact saves a pointer to that invocation's checkpoint. Missing, invalid, previously consumed state and ECC errors are explicitly incomplete/failed; there is no fabricated summary or guaranteed compaction veto. `dump_state_before=false` omits this hook and its retention assurance. The chief gets only bounded ECC titles and IDs for the current project and `compartido`, with untrusted metadata and pending/error status, without bodies or excerpts. No project means no silent lookup of another project's memory.

Claude receives per-process hooks and appended instructions. Active inherited `DISABLE_AUTO_COMPACT`/`DISABLE_COMPACT` switches stop launch with an error; resolve them or explicitly disable the policy. Codex receives per-process overrides and SessionStart/PreCompact hooks while preserving developer instructions and native hook trust review: instructions/index remain pending until approved. A new UUID can require fresh approval. Native global settings and controls may still prevent compaction: parser acceptance does not prove effective session values.

Recipes such as `python3 backend/context_run.py --agent codex-2 --role review --cwd '<dir>' -- codex exec -s read-only -m '<model>' '<task>'` use the same resolver and accept `--settings` and `--context-override`. They do not choose tasks or models. With policy enabled, they consume native structured output and discard tool events and stderr, returning only JSON fields `status`, `references`, `tests`, `error`, `pending`. The transport budget approximates four UTF-8 bytes per token, with a minimum 256-byte envelope; this is not a tokenizer. Oversized reports are saved/read back in ECC and returned by reference; rejection never forwards their body. Structured native fatal errors are bounded or referenced; stderr-only failures report the exit code and discarded stderr. No transcript copy is retained locally.

Floor, safe phases, debugging, irreversible operations and chief-only delegation are cooperative wherever native guards are unavailable. Workers report at milestones or blocks without raw logs. Justified threshold exceptions are allowed; no hard cap or deterministic phase/token detection is promised. Pi uses a per-process extension for threshold compaction and ECC precompact checks; no Pi settings are changed. Synthetic tests and parser probes do not establish hook trust, real compaction or effective session windows.

### Savings settings

Goal: fewer accumulated input tokens per accepted task, cache reads included. A stable prefix can improve cache use; by itself it does not reduce what is re-read. All keys live in `context`, accept the same role overrides and reasoned invocation exceptions, and take effect in new sessions.

| Key | Default / range | Kind |
|---|---|---|
| `task_plan_with_pointers` | `true` | Cooperative: briefs carry goal, `file:line` references, acceptance and a do-not-reread list; reread when files changed, a failure appears or evidence is insufficient |
| `fresh_worker_per_subtask` | `true` | Native recipe (`codex exec --ephemeral`, `claude -p --no-session-persistence`; `resume`/`fork`, `--resume`/`--continue`/`-c` are rejected for Claude, while Codex `-c key=value` stays valid); opening one worker per subtask is cooperative |
| `bounded_reads` / `read_window_lines` | `true` / `120` (1–2000) | Cooperative: read windows, not whole files |
| `stable_prompt_prefix` | `true` | Plugin text puts the instance UUID and checkpoint command last; Claude also gets `--system-prompt-snapshot on`; Codex has no equivalent control |
| `measure_task_tokens` | `true` | Native counters of the events the wrapper already reads; private numeric snapshots in `$XDG_STATE_HOME/omarchy-ai-team/context-usage/<uuid>/` |
| `clear_between_tasks_below_floor` | `true` | Cooperative: suggests `/clear` after saving the handoff; never sent automatically |
| `group_related_subtasks` | `true` | Cooperative: Chief/Plan ask to group related subtasks (same files) in ONE worker and open another only on a phase change; a new worker per step raised new tokens ~40% in the pilot A/B |
| `explore_with_simple_role` | `true` | Cooperative: exploration, reading and searches go to the Simple tasks role, which returns only `file:line` pointers, no content |
| `handoff_on_pause` | `true` | Cooperative: at the end of a block or when waiting for you, the session saves a structured handoff with the existing ECC checkpoint (saved and re-read) |
| `suggest_resume_after_idle` / `idle_cache_ttl_minutes` | `true` / `55` (1–1440) | Native `UserPromptSubmit` hook per instance (same trust as the other hooks); stores only the last-turn time in `$XDG_STATE_HOME/omarchy-ai-team/context-usage/<uuid>/` (0600). After the idle time it adds ONE line of context about the cold cache; it recommends `/clear` + brief only if a saved, re-read and identical ECC handoff exists, otherwise it says there is none and not to clear. It never blocks or clears; the native hook gives no token count, so it reports them as unknown |

Edit them in **Settings → Context** or with `python3 backend/harness.py context-set <key> <json> [--role <role>]` and `context-reset [--role <role>]` (64-bit integers travel as decimal text). Only the plugin's `settings.json` changes; no profile is touched. Per-task counters: `python3 tools/session_usage.py --task-tokens --before before.json --after after.json` (Codex `input_tokens` already include cached ones; Claude's new, cache-read and cache-creation inputs add up). Cost appears only if a CLI reports it. The synthetic benchmark `python3 tools/context_benchmark.py` is arithmetic on invented fixtures and does **not** prove real savings; the real A/B protocol is in `docs/RENDIMIENTO.md` (local).

The CLI that the main **Open default** button launches is chosen in the **Chief** row of **Settings → Team**; the saved preference is unchanged.

## Optional: tested role and specialty prompts

Both are off by default.

- **`tested` role**: N Claude Haiku agents (1–50, default 2; more than 5 asks for `--yes`) try the product as users, instructed not to read code. Test commands run inside a `bwrap` sandbox with no network (the Claude CLI itself and its file reads stay outside it); without `bwrap` it falls back to a "cooperative" mode enforced by instruction only. Claude only; needs the context policy active and a known quota. Enable with `python3 backend/tested.py enable|disable` or in the panel/local web UI; launch with `python3 backend/tested.py run --parallel N`.
- **Specialty prompts**: detect the stack from file names and prepend a senior-engineer profile (brief/full mode; read-only for planning, review and simple tasks). They apply to team tasks while the context policy is active. Toggle in the panel and the local web UI.

Verified: two Haiku agents ran against this repo inside bwrap, reported without errors and left no processes or changes. Not verified: N above 2, non-Linux systems, bwrap-less cooperative mode on real projects, the specialty templates' effect on token use.

## Development

```sh
make check
```

Runs the plugin validator, tests, qmllint and the Wayland smoke test with temporary profiles and no inference. Rules for working on this repository are in [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE)
