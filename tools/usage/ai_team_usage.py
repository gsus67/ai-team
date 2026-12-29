#!/usr/bin/python3
"""Write the usage records of the second Claude and Codex accounts.

The official agents panel draws every record found in
~/.local/state/omarchy/agents/usage/. Its collectors only read the main
accounts, so this runs the very same collectors against ~/.claude-2 and
~/.codex-2 and stores the result under the ids claude-2 and codex-2.
Sessions of pi and opencode stay with the main accounts: the collectors'
pi/opencode scans are switched off here so nothing is counted twice.

It also writes, for the four accounts, a token breakdown (by kind, project and tool,
with an estimated API cost) to ~/.local/state/omarchy/agents/breakdown/.
"""

import sys
sys.dont_write_bytecode = True  # SwayShell revokes a module whose folder gains any file
import contextlib
import importlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import breakdown
import prices

ACCOUNTS = {
    'claude-2': {'collector': 'omarchy-agent-usage-claude', 'name': 'Claude Code · 2', 'variable': 'CLAUDE_CONFIG_DIR',
                 'home': '.claude-2', 'silenced': (
                     (('scan_pi_sessions', lambda *_: ([], True)), ('scan_pi_usage', lambda *_: None)),
                     (('scan_opencode', lambda *_: ([], True)), ('scan_opencode_usage', lambda *_: None)),
                 ), 'registered_accounts_required_with': {'scan_pi_sessions'}},
    'codex-2': {'collector': 'omarchy-agent-usage-codex', 'name': 'Codex · 2', 'variable': 'CODEX_HOME',
                'home': '.codex-2', 'silenced': (
                    (('scan_pi_sessions_into_stats', lambda *_: True), ('scan_pi_sessions', lambda *_: None)),
                    (('scan_opencode_sessions', lambda *_: True),),
                ), 'registered_accounts_required_with': {'scan_pi_sessions_into_stats'}},
}

# Every account whose transcripts get a token breakdown: id -> (scanner, profile folder under HOME).
BREAKDOWN_ACCOUNTS = {
    'claude': ('claude', '.claude'), 'claude-2': ('claude', '.claude-2'),
    'codex': ('codex', '.codex'), 'codex-2': ('codex', '.codex-2'),
}
BREAKDOWN_DAYS = 30
MAX_SETTINGS_BYTES = 1 << 20


def usage_start():
    """The shared start module of the plugin (``backend/usage_start.py``), loaded by path like the price table."""
    path = Path(__file__).resolve().parents[2] / 'backend/usage_start.py'
    spec = importlib.util.spec_from_file_location('ai_team_usage_start', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def state_dir():
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'omarchy/agents/usage'


def collector_path(account):
    return Path(os.environ.get('OMARCHY_PATH') or '/usr/share/omarchy') / 'bin' / ACCOUNTS[account]['collector']


def backend(name):
    """A module of the plugin's backend, imported with its own folder on the path."""
    folder = str(Path(__file__).resolve().parents[2] / 'backend')
    if folder not in sys.path:
        sys.path.append(folder)
    return importlib.import_module(name)


def native_host():
    """True where no Omarchy panel or collector exists, so every account is read from its CLI."""
    return backend('host_shell').detect(which=shutil.which).name == 'swayshell'


def selected_accounts():
    """Accounts the user turned on: where the CLIs are asked, no other one is started."""
    agents = (read_settings() or {}).get('agents')
    return tuple(account for account in BREAKDOWN_ACCOUNTS if isinstance(agents, dict) and agents.get(account) is True)


def write_native_limits(accounts):
    """Ask the CLIs of ``accounts`` all at once and write each record as it arrives.

    Returns the ids that failed: their previous record stays.
    """
    if not accounts:
        return []
    native, failed = backend('usage_native'), []
    native.use_panel_path()  # before the threads: it changes this process's PATH
    with ThreadPoolExecutor(len(accounts)) as pool:
        pending = {pool.submit(native.record, account): account for account in accounts}
        for future in as_completed(pending):
            account = pending[future]
            try:
                write(account, future.result(), state_dir())
            except native.CliMissing:
                pass  # the CLI was moved or uninstalled: the last figures stay
            except Exception as error:  # one broken account must not hide the other
                print('ai-team-usage: ' + account + ' failed: ' + type(error).__name__, file=sys.stderr)
                failed.append(account)
    return failed


def collect(account, flags=()):
    """Run the official collector for one account and return its record, or None."""
    spec = ACCOUNTS[account]
    home = Path.home() / spec['home']
    if not home.is_dir():
        return None
    cache_home = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
    cache = cache_home / 'omarchy-ai-team/usage' / account
    cache.mkdir(parents=True, exist_ok=True)
    for private in (cache, cache.parent):  # the collectors write world-readable files: the directory keeps them private
        private.chmod(0o700)
    previous = {name: os.environ.get(name) for name in (spec['variable'], 'XDG_CACHE_HOME')}
    previous_argv = sys.argv
    os.environ[spec['variable']] = str(home)
    os.environ['XDG_CACHE_HOME'] = str(cache)  # limits and scan caches must never mix with the main account
    sys.argv = [spec['collector'], *flags]
    try:
        loader = importlib.machinery.SourceFileLoader('usage_' + account.replace('-', '_'), str(collector_path(account)))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        selected_silencers = set()
        for alternatives in spec['silenced']:
            for name, replacement in alternatives:
                if getattr(module, name, None) is not None:
                    setattr(module, name, replacement)
                    selected_silencers.add(name)
                    break
            else:
                raise RuntimeError('collector changed: ' + '/'.join(name for name, _ in alternatives) + ' is gone')
        if getattr(module, 'registered_accounts', None) is not None:
            module.registered_accounts = lambda *_: []
        elif selected_silencers & spec['registered_accounts_required_with']:
            raise RuntimeError(
                f"collector changed: registered_accounts is required to select {account} via {spec['variable']}; "
                'refusing to publish another account')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            module.main()
        record = json.loads(output.getvalue())
    finally:
        sys.argv = previous_argv
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    record['id'] = account
    record['name'] = spec['name']
    return record


def write(account, record, directory):
    """Atomic write; with no record (profile missing) a stale file is removed."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (account + '.json')
    if record is None:
        target.unlink(missing_ok=True)
        return
    descriptor, temporary = tempfile.mkstemp(prefix='.' + account + '.', dir=directory)
    try:
        with os.fdopen(descriptor, 'w') as handle:
            handle.write(json.dumps(record, separators=(',', ':'), sort_keys=True) + '\n')
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def breakdown_dir():
    return state_dir().parent / 'breakdown'


def prices_path():
    config = os.environ.get('XDG_CONFIG_HOME')
    return (Path(config) if config else Path.home() / '.config') / 'omarchy/agents/prices.json'


def read_settings():
    """The plugin settings: {} without a file, None when it is not a readable JSON object. Read-only, strict."""
    path = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'omarchy-ai-team/settings.json'
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        with os.fdopen(descriptor, 'rb') as handle:
            data = json.loads(handle.read(MAX_SETTINGS_BYTES + 1)[:MAX_SETTINGS_BYTES])
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def window_days_setting():
    """The selected measurement window (7 or 30 days) from the plugin settings: 7 when the file or key is absent,
    None when the file or the value is not valid (no measurement is published then). Read-only, strict."""
    module = usage_start()
    data = read_settings()
    if data is None:
        return None
    if 'usageWindowDays' not in data:
        return module.DEFAULT_WINDOW_DAYS
    try:
        return module.window_days(data['usageWindowDays'])
    except ValueError:
        return None


def write_breakdowns(now=None, *, window_days=7):
    """Write where each account's tokens went (and what they would cost); remove stale files.

    Returns the ids whose scan failed; one broken account never hides the others. One capture (start S,
    window N, instant T) is shared by the four scans; if S cannot be resolved nothing is scanned. Before
    publishing, S and N are read again: if either changed the attempt is discarded and nothing is written.
    ``window_days`` None (an invalid preference) publishes the detail without a measurement.
    """
    now = now or datetime.now(timezone.utc)
    module = usage_start()
    try:
        since = module.get_or_create_start(now=now)
    except Exception as error:  # an invalid start is never replaced: the previous snapshots stay as they are
        print('ai-team-usage: usage start failed: ' + type(error).__name__, file=sys.stderr)
        return list(BREAKDOWN_ACCOUNTS)
    engines, measured = frozenset(), window_days is not None
    if measured:
        try:
            cut = module.effective_since(since, now, window_days)
        except ValueError:  # a start after T, or unrepresentable arithmetic: unknown, the start is kept
            measured = False
        else:
            try:
                engines = module.managed_engines(cut, now)
            except OSError:
                engines = frozenset(('claude', 'codex'))  # an unreadable ledger: every engine counts as managed
    table = prices.load_prices(prices_path(), legacy=prices.legacy_path())
    folder = breakdown_dir()
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    failed, bodies = [], {}
    options = {'since': since if measured else None, 'total_days': window_days or module.DEFAULT_WINDOW_DAYS}
    for account, (kind, profile) in BREAKDOWN_ACCOUNTS.items():
        try:
            root = Path.home() / profile
            managed = kind in engines
            if kind == 'claude':
                body = breakdown.scan_claude(root / 'projects', table, BREAKDOWN_DAYS, now, managed_runs=managed, **options)
            else:
                body = breakdown.scan_codex(root / 'sessions', table, BREAKDOWN_DAYS, now, extra_dirs=(root / 'archived_sessions',),
                                            managed_runs=managed, **options)
            bodies[account] = None if body is None else {'schemaVersion': 1, 'id': account, 'generatedAt': now.isoformat(), **body}
        except Exception as error:
            print('ai-team-usage: breakdown ' + account + ' failed: ' + type(error).__name__, file=sys.stderr)
            failed.append(account)
    try:
        unchanged = module.get_or_create_start(now=now) == since and window_days_setting() == window_days
    except Exception:
        unchanged = False
    if not unchanged:  # the capture is stale: publishing it would mix two generations
        print('ai-team-usage: usage start or window changed; the attempt was discarded', file=sys.stderr)
        return list(BREAKDOWN_ACCOUNTS)
    for account, body in bodies.items():
        try:
            write(account, body, folder)
        except Exception as error:
            print('ai-team-usage: breakdown ' + account + ' failed: ' + type(error).__name__, file=sys.stderr)
            failed.append(account)
    return failed


def main(argv=None):
    arguments = argv if argv is not None else sys.argv[1:]
    flags = [flag for flag in arguments if flag in ('--force', '--limits-only')]
    status = 0
    accounts = () if '--breakdowns-only' in arguments else ACCOUNTS  # --breakdowns-only never asks for limits
    if accounts and native_host():
        status, accounts = int(bool(write_native_limits(selected_accounts()))), ()
    for account in accounts:
        try:
            write(account, collect(account, flags), state_dir())
        except Exception as error:  # one broken account must not hide the other
            print('ai-team-usage: ' + account + ' failed: ' + type(error).__name__, file=sys.stderr)
            status = 1
    if write_breakdowns(window_days=window_days_setting()):
        status = 1
    return status


if __name__ == '__main__':
    raise SystemExit(main())
