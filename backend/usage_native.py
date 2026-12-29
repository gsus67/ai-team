"""Usage limits from the CLIs themselves, for hosts without Omarchy's collectors.

Claude answers ``/usage`` locally (no inference) and Codex through its local app-server.
Neither path reads a credential file or a token here.
"""

import sys
sys.dont_write_bytecode = True  # SwayShell revokes a module whose folder gains any file
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# account -> (cli, profile folder under HOME, variable that selects the profile)
ACCOUNTS = {'claude': ('claude', '.claude', 'CLAUDE_CONFIG_DIR'), 'claude-2': ('claude', '.claude-2', 'CLAUDE_CONFIG_DIR'),
            'codex': ('codex', '.codex', 'CODEX_HOME'), 'codex-2': ('codex', '.codex-2', 'CODEX_HOME')}
# Record names shared with the Omarchy collectors; the panel translates them when it draws them.
SESSION, WEEKLY = 'Session (5h)', 'Weekly (7-day)'
TIMEOUT = 20  # seconds for one CLI when the usage writer asks
COLLECTOR_TIMEOUT = 8  # under what usage_guard gives the whole collector, so no CLI is left behind
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
LINE = re.compile(r'^Current (session|week)(?: \(([^)]{1,30})\))?: ([0-9]{1,3}(?:\.[0-9]+)?)% used(.*)$')
RESET = re.compile(r'resets (?:([A-Z][a-z]{2}) ([0-9]{1,2})(?:, ([0-9]{4}))?(?:,| at) )?'
                   r'([0-9]{1,2})(?::([0-9]{2}))?(am|pm) \(([A-Za-z0-9_+/-]{1,64})\)')


class CliMissing(Exception):
    """The profile is there but its CLI was not found: nothing to report, and no reason to forget what was known."""


def find_binary(cli):
    """The CLI the panel would launch: the one on PATH or the version mise manages, never a shim or lazy wrapper."""
    import native_tools
    found = shutil.which(cli)
    if found and not native_tools.is_launcher(Path(found)):
        return str(Path(found).resolve())  # what detect_tool answers, without asking mise
    tool = native_tools.detect_tool(cli, native_tools.mise_inventory()[0])
    return tool['binary'] if tool['installation'] == 'installed' else None


def use_panel_path():
    """Look for CLIs, and for mise, where the panel's backend does. Changes this process's PATH."""
    from host_shell import Host, prepare_environment
    prepare_environment(Host('swayshell', None), os.environ, Path.home())


def reset_time(text, now):
    """ISO instant of the ``resets …`` part of a ``/usage`` line, or '' when it cannot be read."""
    match = RESET.search(text)
    if not match:
        return ''
    month, day, year, hour, minute, half, zone = match.groups()
    try:
        local = now.astimezone(ZoneInfo(zone))
        moment = local.replace(hour=int(hour) % 12 + (12 if half == 'pm' else 0), minute=int(minute or 0),
                               second=0, microsecond=0)
        if month:
            moment = moment.replace(year=int(year or local.year), month=MONTHS.index(month) + 1, day=int(day))
            if not year and moment < local - timedelta(days=180):
                moment = moment.replace(year=local.year + 1)
        elif moment <= local:
            moment += timedelta(days=1)
    except (KeyError, ValueError):
        return ''
    return moment.astimezone(timezone.utc).isoformat()


def claude_limits(text, now=None):
    now = now or datetime.now(timezone.utc)
    limits = []
    for line in text.splitlines():
        match = LINE.match(line.strip())
        if not match or float(match.group(3)) > 100:
            continue
        kind, scope, used, rest = match.groups()
        span = SESSION if kind == 'session' else WEEKLY if scope in (None, 'all models') else 'Weekly ' + scope
        limits.append({'label': span, 'percent': float(used) / 100, 'resetsAt': reset_time(rest, now)})
    return limits


def codex_limits(response):
    buckets = response.get('rateLimitsByLimitId') if isinstance(response, dict) else None
    bucket = (buckets or {}).get('codex') or (response or {}).get('rateLimits') or {}
    limits = []
    for key in ('primary', 'secondary'):
        row = bucket.get(key) or {}
        used, minutes, reset = row.get('usedPercent'), row.get('windowDurationMins'), row.get('resetsAt')
        if not isinstance(used, (int, float)) or not 0 <= used <= 100 or not isinstance(minutes, int):
            continue
        span = SESSION if minutes == 300 else WEEKLY if minutes == 10080 else f'{minutes}m'
        moment = datetime.fromtimestamp(reset, timezone.utc).isoformat() if isinstance(reset, (int, float)) else ''
        limits.append({'label': span, 'percent': used / 100, 'resetsAt': moment})
    return limits


def _ask_claude(binary, environment, timeout):
    with tempfile.TemporaryDirectory(prefix='ai-team-usage-') as folder:
        # Strict with no --mcp-config: none of the user's MCP servers is started just to read the quota.
        done = subprocess.run([binary, '-p', '/usage', '--output-format', 'json', '--no-session-persistence',  # noqa: S603
                               '--strict-mcp-config', '--settings', '{"disableAllHooks":true}'], cwd=folder, env=environment,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=True)
    reply = json.loads(done.stdout)
    # Only the local command counts: anything else would be a model answer that could invent figures.
    if reply.get('local_command') != 'usage' or reply.get('num_turns') != 0:
        raise ValueError(reply.get('local_command'))
    return claude_limits(reply['result'])


def _ask_codex(binary, home, timeout):
    import native_plugins
    # The profile goes to the child only: accounts are queried from several threads at once.
    return codex_limits(native_plugins.codex_request(binary, 'account/rateLimits/read', {},
                                                     env={**os.environ, 'CODEX_HOME': str(home)}, timeout=timeout))


def record(account, home=None, timeout=TIMEOUT):
    """Usage record of one account, or None when its profile is absent.

    A missing CLI, any error and an answer without limits raise: the caller keeps what it had before.
    ``timeout`` covers finding the CLI and asking it.
    """
    cli, folder, variable = ACCOUNTS[account]
    home = Path(home) if home else Path.home() / folder
    if not home.is_dir():
        return None
    started = time.monotonic()
    binary = find_binary(cli)
    if not binary:
        raise CliMissing
    timeout = max(0.5, timeout - (time.monotonic() - started))
    if cli == 'claude':
        environment = {**os.environ}
        environment.pop(variable, None)
        if home != Path.home() / '.claude':
            environment[variable] = str(home)
        limits = _ask_claude(binary, environment, timeout)
    else:
        limits = _ask_codex(binary, home, timeout)
    if not limits:
        raise ValueError  # no limit lines: the CLI did not say
    name = ('Claude Code' if cli == 'claude' else 'Codex') + (' · 2' if account.endswith('-2') else '')
    return {'id': account, 'name': name, 'tierLabel': '', 'limits': limits}


def main(cli):
    """Same contract as the Omarchy collector with ``--limits-only``: one JSON object on stdout."""
    home = os.environ.get(ACCOUNTS[cli][2]) or None
    use_panel_path()
    try:
        found = record(cli, home, timeout=COLLECTOR_TIMEOUT)
    except CliMissing:
        found = None
    except Exception as error:  # noqa: BLE001 - any failure is an unknown quota for the caller
        print('ai-team-usage: ' + cli + ' failed: ' + type(error).__name__, file=sys.stderr)
        return 1
    print(json.dumps({'limits': found['limits'] if found else []}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1]))
