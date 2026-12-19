"""Optional «tested» role: limits, confirmation, quota batches, isolation and report merge; agents are mocks."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import context_policy
import context_run
import harness
import role_usage
import state_confinement
import team
import tested

ON = {'testedEnabled': True}
REPORT = {'status': 'ok', 'references': 'a.py:1', 'tests': '1 passed', 'error': '', 'pending': ''}


def limits(*percents):
    calls = iter(percents)
    return lambda agent, home: [{'label': 'Session (5h)', 'percent': next(calls)}]


class TestedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        state_confinement.guard_writes(self, self.root)
        state_confinement.isolate_env(self, self.root)
        patcher = patch('tempfile.tempdir', str(self.root))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.project = self.root / 'project'
        self.project.mkdir()
        self.calls = []
        self.scripts = []

    def spawn(self, report=REPORT):
        def spawn(command, **kwargs):
            self.calls.append((command, kwargs))
            rule = command[command.index('--allowedTools') + 1]
            script = Path(rule[len('Bash('):-len(':*)')])
            self.scripts.append((script, script.read_text(), script.stat().st_mode & 0o777))
            return subprocess.CompletedProcess(command, 0, 'noise\n' + json.dumps(report), '')
        return spawn

    def run_tested(self, parallel=2, config=ON, **kwargs):
        kwargs.setdefault('spawn', self.spawn())
        kwargs.setdefault('limits', limits(*[0.1] * 20))
        return tested.run(config, self.project, parallel, **kwargs)

    def test_off_by_default_and_old_configs_stay_valid(self):
        with self.assertRaises(tested.TestedError):
            self.run_tested(config={})
        self.assertEqual(self.calls, [])
        self.assertNotIn(team.TESTED, team.ROLES + (team.SECOND_CODER,))
        self.assertNotIn(team.TESTED, team.ALL_ROLES)
        config = {'schemaVersion': 1, 'agents': {}, 'team': {'enabled': True, 'roles': {'code': dict(
            agent='claude', model='opus', effort='high', manual=True)}}}
        path = harness.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config))
        self.assertEqual(harness.load_config()['team']['roles']['code']['model'], 'opus')

    def test_role_is_accepted_by_context_run_and_accounted(self):
        self.assertIn(team.TESTED, context_policy.RUNNABLE)
        self.assertNotIn(team.TESTED, context_policy.ROLES)
        self.assertEqual(context_policy.resolve({}, team.TESTED)['enabled'], True)
        self.assertIn(team.TESTED, role_usage.ACCOUNT_ROWS)
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            context_run.main(['--agent', 'claude', '--role', 'nope', '--cwd', '.', '--', 'x'])

    def test_parallelism_bounds_and_confirmation(self):
        for bad in (0, 51, True, '2'):
            with self.assertRaises(tested.TestedError):
                self.run_tested(bad)
        with self.assertRaises(tested.TestedError):
            self.run_tested(6)
        self.assertEqual(self.calls, [])
        self.run_tested(5)
        self.assertEqual(len(self.calls), 5)
        self.calls.clear()
        self.run_tested(6, confirm=True)
        self.assertEqual(len(self.calls), 6)
        self.calls.clear()
        self.run_tested(50, confirm=True)
        self.assertEqual(len(self.calls), 50)
        self.assertEqual(tested.DEFAULT, 2)

    def test_foci_are_distinct_and_recipe_is_haiku_medium(self):
        self.assertEqual(len({tested.focus(index) for index in range(50)}), 50)
        self.run_tested(3)
        command = self.calls[0][0]
        self.assertEqual(command[command.index('--model') + 1:command.index('--model') + 4:2], ['haiku', 'medium'])
        self.assertEqual(command[command.index('--role') + 1], 'tested')
        self.assertEqual(len({call[0][call[0].index('-p') + 1] for call in self.calls}), 3)
        self.assertIs(self.calls[0][1]['stdin'], subprocess.DEVNULL)

    def test_quota_stops_between_batches_and_unknown_never_launches(self):
        result = self.run_tested(12, confirm=True, limits=limits(0.5, 0.95))
        self.assertEqual(len(self.calls), tested.BATCH)
        self.assertIn('Session (5h)', result['error'])
        self.assertIn('5 de 12', result['status'])
        self.calls.clear()
        result = self.run_tested(2, limits=lambda agent, home: [])
        self.assertEqual(self.calls, [])
        self.assertIn('0 de 2', result['status'])
        self.run_tested(2, limits=lambda agent, home: 1 / 0)
        self.assertEqual(self.calls, [])

    def test_isolation_mode_is_declared_and_prefix_has_no_network(self):
        with patch('shutil.which', return_value='/usr/bin/bwrap'):
            result = self.run_tested(1)
            prefix = tested.prefix('bwrap', self.project, Path('/home/tester'))
        self.assertIn('Aislamiento: bwrap.', result['status'])
        self.assertIn('CLI y lecturas fuera del sandbox; solo los comandos con prefijo van aislados.', result['status'])
        self.assertIn('--unshare-all', prefix)
        self.assertNotIn('--share-net', prefix)
        self.assertEqual(prefix[prefix.index('--ro-bind'):prefix.index('--ro-bind') + 3], ['--ro-bind', '/', '/'])
        self.assertIn('--tmpfs', prefix)
        with patch('shutil.which', return_value=None):
            result = self.run_tested(1)
        self.assertIn('cooperativo', result['status'])
        self.assertIn('HOME=', self.scripts[-1][1])
        self.assertIn('Cooperativo', result['status'])

    def test_temporary_home_per_agent_is_removed(self):
        with patch('shutil.which', return_value=None):
            self.run_tested(2)
        homes = {next(part for part in text.split() if part.startswith('HOME=')) for _, text, _ in self.scripts}
        self.assertEqual(len(homes), 2)
        for home in homes:
            self.assertFalse(Path(home[5:]).exists())
            self.assertNotIn(str(Path.home()), home)
        for script, _, _ in self.scripts:
            self.assertFalse(script.exists())

    def test_bad_agent_output_is_a_failed_report_and_reports_merge_deduped(self):
        result = self.run_tested(2, spawn=lambda command, **kwargs: subprocess.CompletedProcess(command, 0, 'not json', ''))
        self.assertIn('2 fallidos', result['status'])
        self.assertEqual(set(result), set(tested.FIELDS))
        report = {**REPORT, 'error': 'Falla  X.', 'pending': 'repetir'}
        result = self.run_tested(3, spawn=self.spawn(report))
        self.assertEqual(result['error'], 'Falla  X.')
        self.assertEqual(result['tests'], '1 passed')
        self.assertEqual(tested.merge(['A b.\nc', 'a   B\n', 'C;']), 'A b.\nc')

    def test_no_credentials_in_the_command(self):
        with patch.dict('os.environ', {'ANTHROPIC_API_KEY': 'sk-synthetic-secret'}):
            self.run_tested(2)
        self.assertNotIn('sk-synthetic-secret', json.dumps(self.calls, default=str))

    def test_prefix_hides_host_runtime_and_clears_environment(self):
        argv = tested.prefix('bwrap', self.project, Path('/home/tester'))
        for mount in ('/run', '/var/tmp'):
            self.assertEqual(argv[argv.index(mount) - 1], '--tmpfs')
        self.assertLess(argv.index('--clearenv'), argv.index('--setenv'))
        self.assertEqual({argv[i + 1] for i, arg in enumerate(argv) if arg == '--setenv'},
                         {'PATH', 'LANG', 'HOME', *tested.XDG})
        cooperative = tested.prefix('cooperativo', self.project, Path(self.root))
        self.assertEqual(cooperative[:2], ['env', '-i'])
        self.assertEqual({item.split('=')[0] for item in cooperative[2:]}, {'PATH', 'LANG', 'HOME', *tested.XDG})

    def test_permissions_limit_bash_to_the_script_and_never_edit(self):
        with patch('shutil.which', return_value='/usr/bin/bwrap'):
            self.run_tested(1)
        command = self.calls[0][0]
        self.assertEqual(command[:3], ['env', '-u', 'CLAUDE_CONFIG_DIR'])
        for flag in ('--restricted', '--strict-mcp-config'):
            self.assertIn(flag, command)
        self.assertEqual(command[command.index('--tools') + 1], 'Bash,Read,Glob,Grep')
        self.assertNotIn('acceptEdits', command)
        self.assertEqual(command[command.index('--permission-mode') + 1], 'manual')
        allowed = command[command.index('--allowedTools') + 1:command.index('--disallowedTools')]
        self.assertEqual(allowed[1:], ['Read', 'Glob', 'Grep'])
        script, text, mode = self.scripts[0]
        self.assertEqual(allowed[0], f'Bash({script}:*)')
        self.assertEqual(mode, 0o700)
        self.assertTrue(text.startswith('#!/bin/sh\nexec bwrap --unshare-all ') and text.endswith(' "$@"\n'))
        self.assertEqual(command[command.index('--disallowedTools') + 1:], ['Edit', 'Write', 'NotebookEdit'])
        task = command[command.index('-p') + 1]
        self.assertIn(f"{script} bash -c '...'", task)
        self.assertLess(len(task), 600)
        self.assertNotIn('--unshare-all', task)
        self.assertFalse(script.exists())

    def test_host_data_dirs_are_hidden_when_they_exist(self):
        with patch('os.path.isdir', side_effect=lambda path: path != '/srv'):
            argv = tested.prefix('bwrap', self.project, Path('/home/tester'))
        for path, hidden in (('/mnt', True), ('/root', True), ('/srv', False)):
            self.assertEqual(path in argv, hidden)
            if hidden:
                self.assertEqual(argv[argv.index(path) - 1], '--tmpfs')

    def test_inherited_claude_config_dir_is_dropped_from_the_agent_env(self):
        if not shutil.which('env'):
            self.skipTest('env missing')
        with patch.dict('os.environ', {'CLAUDE_CONFIG_DIR': '/synthetic/profile'}):
            self.run_tested(1)
            done = subprocess.run([*self.calls[0][0][:3], 'sh', '-c', 'echo "[${CLAUDE_CONFIG_DIR-unset}]"'],
                                  capture_output=True, text=True, check=False)
        self.assertEqual(done.stdout.strip(), '[unset]')

    def test_dangerous_cwd_is_refused_before_launching(self):
        home = Path(os.environ['HOME'])
        home.mkdir(parents=True, exist_ok=True)
        for cwd in (home, self.root, Path('/')):
            with self.subTest(cwd=str(cwd)), self.assertRaises(tested.TestedError):
                tested.run(ON, cwd, 1, spawn=self.spawn(), limits=limits(0.1))
        self.assertEqual(self.calls, [])
        nested = home / 'work'
        nested.mkdir()
        tested.run(ON, nested, 1, spawn=self.spawn(), limits=limits(0.1))
        self.assertEqual(len(self.calls), 1)

    def test_context_policy_off_is_refused_before_launching(self):
        with self.assertRaises(tested.TestedError) as caught:
            self.run_tested(1, config={**ON, 'context': {'enabled': False}})
        self.assertIn('política de contexto', str(caught.exception))
        self.assertEqual(self.calls, [])

    def test_exit_code_is_nonzero_when_all_fail_or_quota_blocks(self):
        config = {'schemaVersion': 1, 'agents': {}, **ON}
        with patch('harness.load_config', return_value=config), patch('sys.stdout'):
            with patch('tested.spawn_group', self.spawn()), patch('usage_guard.read_limits', limits(*[0.1] * 5)):
                self.assertEqual(tested.main(['run', '--parallel', '2', '--cwd', str(self.project)]), 0)
            bad = lambda command, **kwargs: subprocess.CompletedProcess(command, 0, 'x', '')
            with patch('tested.spawn_group', bad), patch('usage_guard.read_limits', limits(*[0.1] * 5)):
                self.assertEqual(tested.main(['run', '--parallel', '2', '--cwd', str(self.project)]), 1)
            with patch('usage_guard.read_limits', lambda agent, home: []):
                self.assertEqual(tested.main(['run', '--parallel', '2', '--cwd', str(self.project)]), 1)
        self.assertEqual(len(self.calls), 2)

    def gone(self, pid):
        for _ in range(100):
            if not tested.alive(pid):
                return True
            time.sleep(0.1)
        return False

    def test_timeout_kills_the_whole_process_group(self):
        pidfile = self.root / 'pid'
        script = f'sleep 300 & echo $! > {pidfile}; wait'
        with self.assertRaises(subprocess.TimeoutExpired):
            tested.spawn_group(['sh', '-c', script], timeout=1, stdin=subprocess.DEVNULL, text=True, cwd=self.project)
        self.assertTrue(self.gone(int(pidfile.read_text())))
        done = tested.spawn_group(['sh', '-c', 'echo ok'], timeout=5, stdin=subprocess.DEVNULL, text=True, check=False,
                                  capture_output=True, cwd=self.project)
        self.assertEqual(done.stdout.strip(), 'ok')

    def test_timeout_reaches_setsid_descendants_that_ignore_sigterm(self):
        if not (shutil.which('setsid') and Path('/proc/self/stat').exists()):
            self.skipTest('setsid or /proc missing')
        pidfile, childfile = self.root / 'pid', self.root / 'child'
        inner = f"echo \\$$ > {childfile}; trap '' TERM; sleep 300 & wait"
        script = f'setsid sh -c "{inner}" & echo $! > {pidfile}; wait'
        with patch.object(tested, 'GRACE', 0.3), self.assertRaises(subprocess.TimeoutExpired):
            tested.spawn_group(['sh', '-c', script], timeout=1, stdin=subprocess.DEVNULL, text=True, cwd=self.project)
        pids = [int(pidfile.read_text()), int(childfile.read_text())]
        self.assertTrue(all(self.gone(pid) for pid in pids), pids)

    def test_signal_terminates_live_agents_and_launches_no_more_batches(self):
        pids = []

        def agent(command, **kwargs):
            process = subprocess.Popen(['sleep', '300'], start_new_session=True)
            pids.append(process.pid)
            tested.LIVE.add(process.pid)
            try:
                process.wait()
            finally:
                tested.LIVE.discard(process.pid)
            return subprocess.CompletedProcess(command, process.returncode, '', '')

        def fire():
            for _ in range(100):
                if len(tested.LIVE) == 2:
                    break
                time.sleep(0.05)
            os.kill(os.getpid(), signal.SIGTERM)

        before = [signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)]
        threading.Thread(target=fire).start()
        with patch.object(tested, 'GRACE', 0.3), patch.object(tested, 'BATCH', 2), self.assertRaises(tested.TestedError):
            tested.execute(ON, self.project, 4, confirm=True, spawn=agent, limits=limits(*[0.1] * 20))
        self.assertEqual(len(pids), 2)  # the second batch never started
        self.assertTrue(all(self.gone(pid) for pid in pids), pids)
        self.assertEqual(before, [signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)])

    def test_stop_before_launch_starts_no_batch(self):
        def cancelling(agent, home):
            tested.interrupt(signal.SIGTERM, None)  # the signal lands while the quota is being read
            return [{'label': 'Session (5h)', 'percent': 0.1}]

        with self.assertRaises(tested.TestedError):
            self.run_tested(2, limits=cancelling)
        self.assertEqual(self.calls, [])

    def test_cancel_is_bounded_and_kills_an_orphan_holding_the_output(self):
        if not (shutil.which('setsid') and Path('/proc/self/stat').exists()):
            self.skipTest('setsid or /proc missing')
        childfile = self.root / 'child'
        inner = f"echo \\$$ > {childfile}; trap '' TERM; exec sleep 300"
        # the parent outlives one 1 s poll (which records the child) and then exits, orphaning it
        script = f'trap "" TERM; setsid sh -c "{inner}" & sleep 1.5; exit 0'
        self.addCleanup(setattr, tested, 'STOP', False)
        tested.STOP = False  # an earlier test may have left it set

        def cancel_once_child_exists():
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if childfile.exists() and childfile.read_text().endswith('\n'):
                    break
                time.sleep(0.02)
            time.sleep(1.3)  # a poll has seen the child by now
            tested.STOP = True  # cancelled while the orphan holds the output

        canceller = threading.Thread(target=cancel_once_child_exists)
        started = time.monotonic()
        canceller.start()
        with patch.object(tested, 'GRACE', 1):
            tested.spawn_group(['sh', '-c', script], timeout=60, stdin=subprocess.DEVNULL, text=True, cwd=self.project)
        canceller.join()
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(self.gone(int(childfile.read_text())))

    def test_signal_while_waiting_kills_a_reparented_orphan_within_grace(self):
        if not (shutil.which('setsid') and Path('/proc/self/stat').exists()):
            self.skipTest('setsid or /proc missing')
        childfile = self.root / 'child'
        inner = f"echo \\$$ > {childfile}; trap '' TERM; exec sleep 300"
        # the parent exits (orphaning the setsid child) before the signal arrives, after one poll has seen the child
        script = f'setsid sh -c "{inner}" & sleep 1.8; exit 0'
        tested.STOP = False  # an earlier test may have left it set
        self.addCleanup(setattr, tested, 'STOP', False)
        timer = threading.Timer(3.0, setattr, (tested, 'STOP', True))
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        timer.start()
        with patch.object(tested, 'GRACE', 1):
            tested.spawn_group(['sh', '-c', script], timeout=15, stdin=subprocess.DEVNULL, text=True, cwd=self.project)
        self.assertLess(time.monotonic() - started, 3.0 + 2 * 1 + 0.5)
        self.assertTrue(self.gone(int(childfile.read_text())))

    def test_ignored_signals_stay_ignored_and_are_restored(self):
        numbers = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        before = [signal.getsignal(number) for number in numbers]
        self.addCleanup(lambda: [signal.signal(number, old) for number, old in zip(numbers, before)])
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        seen = []

        def agent(command, **kwargs):
            seen.append([signal.getsignal(number) for number in numbers])
            return subprocess.CompletedProcess(command, 0, json.dumps(REPORT), '')

        self.run_tested(1, spawn=agent)
        self.assertIs(seen[0][2], signal.SIG_IGN)
        self.assertIs(seen[0][1], tested.interrupt)
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)

    def test_interrupt_handler_sets_a_plain_bool(self):
        self.addCleanup(setattr, tested, 'STOP', False)
        tested.interrupt(signal.SIGTERM, None)
        self.assertIs(tested.STOP, True)

    def test_descendants_lists_children_across_sessions(self):
        process = subprocess.Popen(['sh', '-c', 'sleep 30 & wait'], start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        for _ in range(50):
            found = tested.descendants(process.pid)
            if found:
                break
            time.sleep(0.1)
        self.assertEqual(len(found), 1)
        tested.terminate(process.pid)
        self.assertTrue(self.gone(found[0]))

    def test_terminate_follows_descendants_of_known_pids(self):
        parent = subprocess.Popen(['sh', '-c', 'sleep 300 & wait'], start_new_session=True)
        self.addCleanup(parent.wait)
        self.addCleanup(parent.kill)
        for _ in range(50):
            found = tested.descendants(parent.pid)
            if found:
                break
            time.sleep(0.1)
        other = subprocess.Popen(['sleep', '1'], start_new_session=True)  # unrelated root: only ``known`` links to the child
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        with patch.object(tested, 'GRACE', 0.3):
            tested.terminate(other.pid, known={parent.pid})
        self.assertTrue(self.gone(found[0]))


def bwrap_works():
    if not shutil.which('bwrap'):
        return False
    try:
        return subprocess.run(['bwrap', '--unshare-all', '--ro-bind', '/', '/', 'true'], capture_output=True,
                              check=False, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(bwrap_works(), 'bwrap unavailable or user namespaces disabled')
class RealSandboxTests(unittest.TestCase):
    """Real bwrap with synthetic data: what the agent's test commands can actually see."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / 'project'
        self.project.mkdir()

    def sandbox(self, script, **env):
        argv = tested.prefix('bwrap', self.project, Path('/home/tester'))
        done = subprocess.run([*argv, '/bin/sh', '-c', script], capture_output=True, text=True, check=False, timeout=30,
                              cwd=self.project, env={**os.environ, **env})
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_no_host_bus_or_runtime_in_run_and_var_tmp(self):
        self.assertEqual(self.sandbox('ls -A /run; echo --; ls -A /var/tmp').split(), ['--'])
        self.assertEqual(self.sandbox('test -e /run/dbus/system_bus_socket || echo absent').strip(), 'absent')

    def test_environment_is_clean(self):
        out = self.sandbox('env', SYNTHETIC_SECRET='sk-synthetic', DBUS_SESSION_BUS_ADDRESS='unix:path=/x')
        names = {line.split('=')[0] for line in out.splitlines()}
        self.assertNotIn('SYNTHETIC_SECRET', names)
        self.assertNotIn('DBUS_SESSION_BUS_ADDRESS', names)
        self.assertLessEqual(names - {'PWD', 'OLDPWD', '_', 'SHLVL'}, {'PATH', 'LANG', 'HOME', *tested.XDG})
        self.assertIn('HOME=/home/tester', out.splitlines())

    def test_no_network_only_loopback(self):
        interfaces = [line.split(':')[0].strip() for line in self.sandbox('cat /proc/net/dev').splitlines()[2:]]
        self.assertEqual(interfaces, ['lo'])

    def test_home_is_empty_apart_from_the_throwaway_one(self):
        self.assertEqual(self.sandbox('ls -A /home').split(), ['tester'])
        self.assertEqual(sorted(self.sandbox('ls -A /home/tester').split()),
                         sorted(name.lower() for name in tested.XDG))
        self.assertNotIn(Path(os.environ.get('HOME', '/nonexistent')).name or 'x', self.sandbox('ls -A /home').split())

    def test_mnt_srv_root_are_empty(self):
        for path in tested.HIDDEN:
            if os.path.isdir(path):
                self.assertEqual(self.sandbox(f'ls -A {path}').split(), [], path)

    def test_project_is_read_only(self):
        done = subprocess.run([*tested.prefix('bwrap', self.project, Path('/home/tester')), '/bin/sh', '-c',
                               f'touch {self.project}/x'], capture_output=True, text=True, check=False, timeout=30)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse((self.project / 'x').exists())


if __name__ == '__main__':
    unittest.main()
