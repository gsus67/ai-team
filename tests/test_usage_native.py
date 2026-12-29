import contextlib
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tools/usage'))
import ai_team_usage
import harness
import host_shell
import native_plugins
import usage_guard
import usage_native

NOW = datetime(2026, 12, 29, 7, 0, tzinfo=timezone.utc)
TEXT = '''You are currently using your subscription

Current session: 1% used · 4h 20m of 5h · resets Dec 29, 3am (America/Chicago)
Current week (all models): 21% used · day 4 of 7 · resets Jan 1, 2027, 7pm (America/Chicago)
Current week (Fable): 0% used
  19%  Ask Read for less'''
SWAYSHELL = host_shell.Host('swayshell', None)


class UsageNativeTests(unittest.TestCase):
    def test_claude_lines_become_limits(self):
        self.assertEqual(usage_native.claude_limits(TEXT, NOW), [
            {'label': 'Session (5h)', 'percent': 0.01, 'resetsAt': '2026-12-29T09:00:00+00:00'},
            {'label': 'Weekly (7-day)', 'percent': 0.21, 'resetsAt': '2027-01-02T01:00:00+00:00'},
            {'label': 'Weekly Fable', 'percent': 0.0, 'resetsAt': ''}])

    def test_codex_windows_become_limits(self):
        reply = {'rateLimits': {'primary': {'usedPercent': 40, 'windowDurationMins': 300, 'resetsAt': 1798534800},
                                'secondary': None}}
        self.assertEqual(usage_native.codex_limits(reply),
                         [{'label': 'Session (5h)', 'percent': 0.4, 'resetsAt': '2026-12-29T09:00:00+00:00'}])

    def test_swayshell_uses_its_own_collectors(self):
        for agent in ('claude', 'codex'):
            self.assertTrue(Path(host_shell.usage_collector(SWAYSHELL, agent)).is_file())
        self.assertTrue(Path(host_shell.terminal_cwd_tool(SWAYSHELL)).is_file())


class Isolated(unittest.TestCase):
    """Temporary HOME and XDG folders, and a PATH that only holds the fake CLIs a test writes."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for folder in ('bin', 'home/.claude', 'home/.claude-2', 'home/.codex', 'config/omarchy-ai-team'):
            (self.root / folder).mkdir(parents=True)
        patcher = patch.dict(os.environ, {'HOME': str(self.root / 'home'), 'PATH': str(self.root / 'bin'),
                                          'XDG_STATE_HOME': str(self.root / 'state'),
                                          'XDG_CONFIG_HOME': str(self.root / 'config'),
                                          'XDG_CACHE_HOME': str(self.root / 'cache'),
                                          'XDG_DATA_HOME': str(self.root / 'data')}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, name, script):
        path = self.root / 'bin' / name
        path.write_text('#!/usr/bin/python3\n' + script)
        path.chmod(0o755)
        return str(path)


class NoLimitsTests(Isolated):
    def test_an_answer_without_limit_lines_is_an_error(self):
        self.cli('claude', 'import json\nprint(json.dumps({"local_command": "usage", "num_turns": 0, '
                           '"result": "Usage is unavailable"}))')
        with self.assertRaises(ValueError):
            usage_native.record('claude')
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(usage_native.main('claude'), 1)
        self.assertEqual(output.getvalue(), '')


class FindCliTests(Isolated):
    ANSWER = ('import json, pathlib, sys\n'
              'pathlib.Path(__file__).with_suffix(".argv").write_text(json.dumps(sys.argv[1:]))\n'
              'print(json.dumps({"local_command": "usage", "num_turns": 0, "result": "Current session: 3% used"}))')

    def test_claude_starts_without_the_users_mcp_servers(self):
        self.cli('claude', self.ANSWER)
        usage_native.record('claude')
        arguments = json.loads((self.root / 'bin/claude.argv').read_text())
        self.assertEqual(arguments[:2], ['-p', '/usage'])
        self.assertIn('--strict-mcp-config', arguments)
        self.assertNotIn('--mcp-config', arguments)

    def test_a_cli_that_only_mise_knows_is_found_as_the_panel_finds_it(self):
        install = self.root / 'installs/claude/1.0'
        (install / 'bin').mkdir(parents=True)
        tool = install / 'bin/claude'
        tool.write_text('#!/usr/bin/python3\n' + self.ANSWER)
        tool.chmod(0o755)
        rows = {'claude': [{'installed': True, 'active': True, 'version': '1.0', 'install_path': str(install)}]}
        self.cli('mise', f'print({json.dumps(json.dumps(rows))})')
        shims = self.root / 'mise/shims'
        shims.mkdir(parents=True)
        (shims / 'claude').write_text('#!/bin/sh\nexit 1\n')
        (shims / 'claude').chmod(0o755)
        os.environ['PATH'] = f'{shims}{os.pathsep}{self.root}/bin'  # the shim comes first and is not run
        self.assertEqual(usage_native.find_binary('claude'), str(tool))
        self.assertEqual(usage_native.record('claude')['limits'][0]['percent'], 0.03)

    def test_a_missing_cli_is_not_a_missing_profile(self):
        with self.assertRaises(usage_native.CliMissing):
            usage_native.record('claude')
        self.assertIsNone(usage_native.record('codex-2'))  # no profile folder: there is no account
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(usage_native.main('claude'), 0)
        self.assertEqual(json.loads(output.getvalue()), {'limits': []})


class NativeWriterTests(Isolated):
    def setUp(self):
        super().setUp()
        patcher = patch.object(ai_team_usage, 'native_host', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def select(self, *accounts):
        (self.root / 'config/omarchy-ai-team/settings.json').write_text(
            json.dumps({'agents': dict.fromkeys(accounts, True)}))

    def run_writer(self, record):
        errors = io.StringIO()
        with patch.object(usage_native, 'record', record), contextlib.redirect_stderr(errors):
            return ai_team_usage.main([])

    def saved(self, account):
        return json.loads((ai_team_usage.state_dir() / (account + '.json')).read_text())

    def test_only_the_selected_accounts_are_asked(self):
        asked = []
        self.assertEqual(self.run_writer(lambda account: asked.append(account)), 0)
        self.assertEqual(asked, [])
        self.select('codex', 'claude-2')
        self.run_writer(lambda account: asked.append(account))
        self.assertEqual(sorted(asked), ['claude-2', 'codex'])

    def test_accounts_are_asked_at_the_same_time(self):
        self.select('claude', 'codex')
        together = threading.Barrier(2, timeout=10)

        def record(account):
            together.wait()
            return {'id': account, 'limits': []}
        self.assertEqual(self.run_writer(record), 0)

    def test_a_failed_account_keeps_its_record_and_hides_nothing_else(self):
        self.select('claude', 'codex')
        ai_team_usage.write('claude', {'id': 'claude', 'limits': ['old']}, ai_team_usage.state_dir())
        self.cli('claude', 'import json\nprint(json.dumps({"local_command": "usage", "num_turns": 0, "result": ""}))')
        real = usage_native.record

        def record(account):
            return real(account) if account == 'claude' else {'id': account, 'limits': ['new']}
        with patch.object(ai_team_usage, 'write_breakdowns', return_value=[]) as breakdowns:
            self.assertEqual(self.run_writer(record), 1)
        self.assertEqual((self.saved('claude')['limits'], self.saved('codex')['limits']), (['old'], ['new']))
        breakdowns.assert_called_once()

    def test_a_missing_cli_keeps_the_record_and_a_missing_profile_removes_it(self):
        self.select('claude', 'codex-2')
        for account in ('claude', 'codex-2'):
            ai_team_usage.write(account, {'id': account, 'limits': ['old']}, ai_team_usage.state_dir())
        self.assertEqual(ai_team_usage.main([]), 0)
        self.assertEqual(self.saved('claude')['limits'], ['old'])
        self.assertFalse((ai_team_usage.state_dir() / 'codex-2.json').exists())

    def test_a_hung_cli_is_abandoned_and_the_breakdowns_are_still_written(self):
        self.select('claude')
        self.cli('claude', 'import time\ntime.sleep(60)')
        line = {'type': 'assistant', 'cwd': '/w', 'timestamp': datetime.now(timezone.utc).isoformat(), 'message': {
            'id': 'm', 'model': 'claude-opus-5-5', 'usage': {'input_tokens': 5}, 'content': []}}
        (self.root / 'home/.claude/projects/p').mkdir(parents=True)
        (self.root / 'home/.claude/projects/p/a.jsonl').write_text(json.dumps(line) + '\n')
        real = usage_native.record
        started = time.monotonic()
        self.assertEqual(self.run_writer(lambda account: real(account, timeout=0.5)), 1)
        self.assertLess(time.monotonic() - started, 20)
        self.assertTrue((ai_team_usage.breakdown_dir() / 'claude.json').exists())


class CodexRequestTests(Isolated):
    def test_the_profile_goes_to_the_child_and_the_process_environment_is_untouched(self):
        binary = self.cli('codex', '''import json, os, sys
for line in sys.stdin:
    request = json.loads(line)
    if "id" in request:
        window = {"usedPercent": 5, "windowDurationMins": 300 if os.environ["CODEX_HOME"].endswith("/x") else 1}
        print(json.dumps({"id": request["id"], "result": {"rateLimits": {"primary": window}}}), flush=True)
''')
        (self.root / 'home/x').mkdir()
        os.environ['CODEX_HOME'] = '/keep'
        self.assertEqual(usage_native._ask_codex(binary, self.root / 'home/x', 10)[0]['label'], 'Session (5h)')
        self.assertEqual(os.environ['CODEX_HOME'], '/keep')

    def test_the_timeout_bounds_the_whole_exchange(self):
        binary = self.cli('codex', 'import time\ntime.sleep(60)')
        started = time.monotonic()
        with self.assertRaises(native_plugins.PluginError):
            native_plugins.codex_request(binary, 'account/rateLimits/read', {}, timeout=0.5)
        self.assertLess(time.monotonic() - started, 5)


class GuardTests(Isolated):
    def read(self, run):
        with patch.object(usage_guard, 'detect', return_value=SWAYSHELL), \
             patch.object(usage_guard.subprocess, 'run', run):
            return usage_guard.read_limits('claude', '')

    def test_the_collector_gives_up_before_the_guard_does(self):
        seen = {}

        def run(command, **kwargs):
            seen.update(kwargs)
            return subprocess.CompletedProcess(command, 0, '{"limits": []}', '')
        self.read(run)
        self.assertLess(usage_native.COLLECTOR_TIMEOUT, seen['timeout'])

    def test_a_failure_is_remembered_briefly(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        for _ in range(2):
            with self.assertRaises((subprocess.TimeoutExpired, ValueError)):
                self.read(run)
        self.assertEqual(len(calls), 1)
        cache = self.root / 'state/omarchy-ai-team/usage-guard.json'
        past = time.time() - usage_guard.FAILURE_SECONDS - 1
        os.utime(cache, (past, past))
        with self.assertRaises(subprocess.TimeoutExpired):
            self.read(run)
        self.assertEqual(len(calls), 2)


class GuardRaceTests(Isolated):
    def test_a_failed_reading_keeps_the_figures_another_session_just_saved(self):
        cache = self.root / 'state/omarchy-ai-team/usage-guard.json'
        fresh = [{'label': 'Session (5h)', 'percent': 0.5}]

        def run(command, **kwargs):
            usage_guard.save_cache(cache, fresh)  # the other session, while this one waits for the CLI
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        with patch.object(usage_guard, 'detect', return_value=SWAYSHELL), \
             patch.object(usage_guard.subprocess, 'run', run):
            self.assertEqual(usage_guard.read_limits('claude', ''), fresh)
        self.assertEqual(json.loads(cache.read_text()), fresh)


class RefreshTests(Isolated):
    def refresh(self, host=SWAYSHELL):
        done = subprocess.CompletedProcess([], 0, '', '')
        with patch.object(harness, 'detect', return_value=host), \
             patch.object(harness.subprocess, 'run', return_value=done) as run:
            self.at_work = harness.refresh_native_usage()
        return run

    def test_the_writer_starts_in_its_own_unit_and_nothing_waits_for_it(self):
        run = self.refresh()
        command = run.call_args.args[0]
        self.assertEqual(command[0], '/usr/bin/systemd-run')
        self.assertNotIn('--wait', command)
        self.assertNotIn('--pipe', command)
        self.assertIn('--unit=ai-team-usage-refresh', command)
        self.assertIn('--setenv=HOME', command)
        self.assertEqual(command[-2:], ['-B', str(harness.USAGE_WRITER)])
        self.assertLessEqual(run.call_args.kwargs['timeout'], 5)

    def test_fresh_figures_and_other_hosts_start_nothing(self):
        self.assertEqual(self.refresh().call_count, 1)
        self.assertEqual(self.refresh().call_count, 0)
        os.utime(self.root / 'state/omarchy-ai-team/usage-refresh', (0, 0))
        self.assertEqual(self.refresh(host_shell.Host('omarchy', '/x/omarchy')).call_count, 0)
        self.assertEqual(self.refresh().call_count, 1)

    def test_it_says_while_the_writer_may_still_be_at_work(self):
        self.refresh()
        self.assertIs(self.at_work, True)
        self.refresh()
        self.assertIs(self.at_work, True)  # started a moment ago
        marker = self.root / 'state/omarchy-ai-team/usage-refresh'
        past = time.time() - harness.USAGE_REFRESH_WAIT - 1
        os.utime(marker, (past, past))
        self.refresh()
        self.assertIs(self.at_work, False)
        self.refresh(host_shell.Host('none', None))
        self.assertIs(self.at_work, False)

    def test_the_status_reply_carries_the_flag(self):
        for at_work in (True, False):
            output = io.StringIO()
            with patch.object(harness, 'refresh_native_usage', return_value=at_work), \
                 patch.object(harness, 'panel_snapshot', return_value={}), \
                 patch.object(harness, 'prepare_environment'), contextlib.redirect_stdout(output):
                harness.main(['status'])
            self.assertIs(json.loads(output.getvalue()).get('usageRefreshing', False), at_work)

    def run_command(self, *arguments):
        held = []
        with patch.object(harness, 'refresh_native_usage',
                          side_effect=lambda: bool(held.append(getattr(harness._config_lock_state, 'depth', 0)))), \
             patch.object(harness, 'panel_snapshot', return_value={}), \
             patch.object(harness, 'prepare_environment'), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(list(arguments)), 0)
        return held

    def test_only_the_status_command_refreshes_and_it_holds_no_lock(self):
        self.assertEqual(self.run_command('status'), [0])
        self.assertEqual(self.run_command('set-language', 'es'), [])

    def test_building_a_status_never_starts_the_writer(self):
        with patch.object(harness, 'detect', return_value=SWAYSHELL), \
             patch.object(harness, 'refresh_native_usage', side_effect=AssertionError('writer started')):
            harness.status()


if __name__ == '__main__':
    unittest.main()
