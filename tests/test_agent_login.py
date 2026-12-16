import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tests'))

import agent_login
import state_confinement
from fake_codex import FakeCodex, alive


def script(directory, name, body):
    path = Path(directory) / name
    path.write_text(f'#!{sys.executable}\nimport sys, time\n{body}\n')
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


class UrlTests(unittest.TestCase):
    def test_only_the_exact_device_url_passes(self):
        self.assertEqual(agent_login.valid_url('https://auth.openai.com/codex/device'), 'https://auth.openai.com/codex/device')
        for bad in ('http://auth.openai.com/codex/device', 'https://auth.openai.com.evil.test/codex/device',
                    'https://evil.test/auth.openai.com/codex/device', 'https://user@auth.openai.com/codex/device',
                    'https://auth.openai.com@evil.test/codex/device', 'https://auth.openai.com:8443/codex/device',
                    'https://auth.openai.com:/codex/device', 'https://auth.openai.com/other', 'https://auth.openai.com/codex/device/',
                    'https://auth.openai.com/codex/device?x=1', 'https://auth.openai.com/codex/device#x', 'https://AUTH.openai.com/codex/device',
                    'https://auth.openai.com./codex/device', 'ftp://auth.openai.com/codex/device', 'https://auth.openai.com/codex/device ',
                    'https://auth.openai.com/codex/device\n', ' https://auth.openai.com/codex/device', 'HTTPS://auth.openai.com/codex/device',
                    'https://auth.openai.com/CODEX/device', 'https://auth.openai.com/codex/device?', 'https://auth.openai.com/codex/device#',
                    'https://auth.openai.com/codex/devicé', '', None, 5):
            self.assertIsNone(agent_login.valid_url(bad), bad)

    def test_ansi_sequences_are_stripped(self):
        self.assertEqual(agent_login.clean('\x1b[94m  ABCD-12345\x1b[0m\r\n'), 'ABCD-12345')
        self.assertEqual(agent_login.clean('\x1b]0;title\x07text\x1b[90m'), 'text')


class SessionStateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        state_confinement.isolate_env(self, self.root / 'env')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        agent_login.invalidate()
        self.addCleanup(agent_login.invalidate)

    def binary(self, body, name='cli'):
        return script(self.bin, name, body)

    def test_the_exit_code_decides_and_nothing_else(self):
        for code, expected in ((0, 'signed-in'), (1, 'signed-out'), (2, 'unknown'), (124, 'unknown')):
            path = self.binary(f'print("noisy output with secret-looking-text"); sys.exit({code})')
            for agent in ('codex', 'claude', 'antigravity'):
                self.assertEqual(agent_login.session_state(agent, path), expected, (agent, code))

    def test_the_exact_argv_of_every_status_command(self):
        log = self.root / 'argv.log'
        path = self.binary(f'open({str(log)!r}, "a").write(repr(sys.argv[1:]) + chr(10))')
        for agent in ('codex', 'claude', 'antigravity', 'muse'):
            agent_login.session_state(agent, path)
        self.assertEqual(log.read_text().splitlines(), ["['login', 'status']", "['auth', 'status']", "['login', '--status']", "['usage']"])

    def test_muse_exit_1_is_signed_out_only_with_its_not_logged_in_message(self):
        out = self.binary('sys.stderr.write("muse usage: not logged in: run `muse login` first"); sys.exit(1)')
        other = self.binary('sys.stderr.write("network down"); sys.exit(1)', 'other')
        self.assertEqual(agent_login.session_state('muse', out), 'signed-out')
        self.assertEqual(agent_login.session_state('muse', other), 'unknown')
        self.assertEqual(agent_login.session_state('muse', self.binary('sys.exit(0)', 'ok')), 'signed-in')

    def test_pi_is_unknown_and_its_binary_never_runs(self):
        marker = self.root / 'ran'
        path = self.binary(f'open({str(marker)!r}, "w").write("x")')
        self.assertEqual(agent_login.session_state('pi', path), 'unknown')
        self.assertEqual(agent_login.session_states([{'id': 'pi', 'installation': 'installed', 'binary': path}]), {})
        self.assertFalse(marker.exists())

    def test_a_slow_command_times_out_as_unknown_and_leaves_no_process(self):
        pids = self.root / 'pid'
        path = self.binary(f'import os; open({str(pids)!r}, "w").write(str(os.getpid())); time.sleep(60)')
        with patch.object(agent_login, 'STATUS_TIMEOUT', 0.5), patch.object(agent_login, 'TERM_WAIT', 0.5):
            started = time.monotonic()
            self.assertEqual(agent_login.session_state('codex', path), 'unknown')
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(alive(int(pids.read_text())))

    def test_a_hung_command_is_cached_as_unknown_and_not_asked_again(self):
        log = self.root / 'runs'
        path = self.binary(f'open({str(log)!r}, "a").write("x"); time.sleep(60)')
        rows = [{'id': 'codex', 'installation': 'installed', 'binary': path}]
        with patch.object(agent_login, 'STATUS_TIMEOUT', 0.3), patch.object(agent_login, 'TERM_WAIT', 0.3):
            self.assertEqual(agent_login.session_states(rows), {'codex': 'unknown'})
            started = time.monotonic()
            self.assertEqual(agent_login.session_states(rows), {'codex': 'unknown'})
        self.assertLess(time.monotonic() - started, 0.2)  # la segunda lectura no espera a la CLI colgada
        self.assertEqual(log.read_text(), 'x')

    def test_a_result_computed_before_invalidate_is_not_cached(self):
        path = self.binary('time.sleep(0.5); sys.exit(0)')
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(agent_login.session_state('codex', path)))
        thread.start()
        time.sleep(0.2)
        agent_login.invalidate()
        thread.join(10)
        self.assertEqual(outcome, ['signed-in'])
        self.assertEqual(agent_login._cache, {})  # se devolvió, pero no se guardó
        self.assertEqual(agent_login.session_state('codex', path), 'signed-in')
        self.assertEqual(len(agent_login._cache), 1)

    def test_invalidate_drops_the_inflight_reads_so_nobody_waits_for_a_result_that_will_not_be_stored(self):
        path = self.binary('time.sleep(0.6); sys.exit(0)')
        rows = [{'id': 'codex', 'installation': 'installed', 'binary': path}]
        outcomes = {}

        def read(name):
            outcomes[name] = agent_login.session_states(rows)
        first = threading.Thread(target=read, args=('first',))
        first.start()
        time.sleep(0.2)
        agent_login.invalidate()
        self.assertEqual(agent_login._inflight, {})
        second = threading.Thread(target=read, args=('second',))
        second.start()
        for thread in (first, second):
            thread.join(15)
        self.assertEqual(outcomes, {'first': {'codex': 'signed-in'}, 'second': {'codex': 'signed-in'}})  # ninguna se queda en «unknown»
        self.assertEqual(agent_login._inflight, {})

    def test_two_overlapping_fresh_reads_both_get_the_real_state(self):
        path = self.binary('time.sleep(0.6); sys.exit(1)')
        rows = [{'id': 'codex', 'installation': 'installed', 'binary': path}]
        outcomes = []

        def fresh():
            agent_login.invalidate()
            outcomes.append(agent_login.session_states(rows))
        threads = [threading.Thread(target=fresh), threading.Thread(target=fresh)]
        threads[0].start()
        time.sleep(0.25)
        threads[1].start()
        for thread in threads:
            thread.join(15)
        self.assertEqual(outcomes, [{'codex': 'signed-out'}] * 2)
        self.assertEqual(agent_login._inflight, {})

    def test_a_successful_status_command_leaves_no_grandchild(self):
        fake = FakeCodex(self.root / 'fake')
        fake.set('status_spawn', 1)
        fake.set('status_code', 0)
        self.assertEqual(agent_login.session_state('codex', str(fake.binary)), 'signed-in')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and any(alive(pid) for pid in fake.status_pids()):
            time.sleep(0.05)
        self.assertEqual(len(fake.status_pids()), 1)
        self.assertFalse(any(alive(pid) for pid in fake.status_pids()))

    def test_muse_stderr_is_capped_in_memory(self):
        big = self.binary(f'sys.stderr.write("x" * 200000 + " not logged in"); sys.exit(1)')
        self.assertEqual(agent_login.session_state('muse', big), 'unknown')  # el mensaje quedó más allá del límite
        early = self.binary(f'sys.stderr.write("not logged in" + "x" * 200000); sys.exit(1)', 'early')
        self.assertEqual(agent_login.session_state('muse', early), 'signed-out')  # y el resto se drenó sin colgar al hijo

    def test_status_commands_get_the_base_profile_environment(self):
        fake = FakeCodex(self.root / 'fake')
        base = str(self.root / 'env' / 'home' / '.codex')
        with patch.dict(os.environ, {'CODEX_HOME': str(self.root / 'other' / '.codex-2'), 'CLAUDE_CONFIG_DIR': str(self.root / 'other' / '.claude-2')}):
            agent_login.session_state('codex', str(fake.binary))
        os.environ.pop('CLAUDE_CONFIG_DIR', None)
        self.assertEqual(fake.envs(), [(base, None)])

    def test_missing_or_unrunnable_binaries_are_unknown(self):
        self.assertEqual(agent_login.session_state('codex', str(self.root / 'nope')), 'unknown')
        self.assertEqual(agent_login.session_state('codex', ''), 'unknown')
        self.assertEqual(agent_login.session_state('nobody', '/bin/true'), 'unknown')

    def test_states_are_cached_for_thirty_seconds_and_stale_ones_refresh_in_the_background(self):
        log = self.root / 'runs'
        path = self.binary(f'open({str(log)!r}, "a").write("x"); sys.exit(1)')
        rows = [{'id': 'codex', 'installation': 'installed', 'binary': path},
                {'id': 'claude', 'installation': 'missing', 'binary': path},
                {'id': 'pi', 'installation': 'installed', 'binary': path}]
        self.assertEqual(agent_login.session_states(rows), {'codex': 'signed-out'})
        self.assertEqual(agent_login.session_states(rows), {'codex': 'signed-out'})
        self.assertEqual(log.read_text(), 'x')  # una sola ejecución dentro de la caída
        with patch.object(agent_login, 'CACHE_SECONDS', -1):
            self.assertEqual(agent_login.session_states(rows), {'codex': 'signed-out'})  # sirve lo guardado
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and len(log.read_text()) < 2:
                time.sleep(0.05)
        self.assertEqual(len(log.read_text()), 2)  # y renueva aparte
        agent_login.invalidate()
        agent_login.session_states(rows)
        self.assertEqual(len(log.read_text()), 3)


class LoginJobTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        state_confinement.isolate_env(self, self.root / 'env')
        self.fake = FakeCodex(self.root / 'bin')
        agent_login.invalidate()
        self.addCleanup(agent_login.invalidate)

    def logins(self, **kwargs):
        logins = agent_login.Logins(resolve=lambda: str(self.fake.binary), **kwargs)
        self.addCleanup(logins.stop)
        return logins

    def wait(self, logins, owner, phases, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            view = logins.view(owner)
            if view and view['phase'] in phases:
                return view
            time.sleep(0.05)
        self.fail(f'fase {logins.view(owner)} no está en {phases}')

    def test_the_view_has_only_phase_url_and_code_and_the_argv_is_exact(self):
        logins = self.logins()
        self.assertEqual(logins.start('a', False)[0], 'ok')
        view = self.wait(logins, 'a', ('waiting',))
        self.assertEqual(view, {'agent': 'codex', 'phase': 'waiting', 'url': 'https://auth.openai.com/codex/device', 'code': 'ABCD-12345'})
        self.assertEqual(self.fake.argv(), ["['login', 'status']", "['login', '--device-auth']"])

    def test_every_final_view_has_a_message(self):
        logins = self.logins()
        logins.start('a', False)
        self.wait(logins, 'a', ('waiting',))
        logins.cancel('a')
        self.assertTrue(logins.view('a')['message'])

    def test_login_runs_with_the_base_profile_environment(self):
        base = str(self.root / 'env' / 'home' / '.codex')
        with patch.dict(os.environ, {'CODEX_HOME': str(self.root / 'other' / '.codex-2'), 'CLAUDE_CONFIG_DIR': str(self.root / 'other' / '.claude-2')}):
            logins = self.logins()
            logins.start('a', False)
            self.wait(logins, 'a', ('waiting',))
        self.assertEqual(self.fake.envs(), [(base, None), (base, None)])  # el estado y el login

    def test_the_final_phase_is_published_only_after_the_group_is_dead(self):
        logins = self.logins()
        logins.start('a', False)
        self.wait(logins, 'a', ('waiting',))
        seen = []
        real = agent_login._kill_group

        def spy(child):
            seen.append(logins.view('a'))  # mientras se mata, todavía no hay fase final ni URL ni código
            real(child)
        with patch.object(agent_login, '_kill_group', spy):
            logins.cancel('a')
        self.assertEqual(seen, [{'agent': 'codex', 'phase': 'starting'}])
        self.assertEqual(logins.view('a')['phase'], 'cancelled')
        self.assertFalse(any(alive(pid) for pid in self.fake.pids()))

    def test_a_closed_job_never_launches_its_process(self):
        job = agent_login.Job('a', str(self.fake.binary), 60, 60, lambda: None)
        self.assertTrue(job.cancel())
        self.assertFalse(job.begin())
        self.assertEqual(self.fake.argv(), [])
        self.assertEqual(job.view()['phase'], 'cancelled')

    def test_release_or_stop_before_start_refuses_it(self):
        logins = self.logins()
        logins.release('a')
        self.assertEqual(logins.start('a', False), ('revoked',))
        self.assertEqual(logins.start('b', False)[0], 'ok')  # solo esa sesión
        logins.stop()
        self.assertEqual(logins.start('c', False), ('revoked',))
        self.assertFalse(any(alive(pid) for pid in self.fake.pids()))

    def test_release_while_the_status_is_being_read_launches_nothing(self):
        self.fake.set('status_sleep', 0.6)
        logins = self.logins()
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(logins.start('a', False)))
        thread.start()
        time.sleep(0.25)  # start está dentro de `codex login status`
        started = time.monotonic()
        logins.release('a')
        self.assertLess(time.monotonic() - started, 0.4)  # el cierre no espera a la consulta de estado
        thread.join(10)
        self.assertEqual(outcome, [('revoked',)])
        self.assertEqual(self.fake.argv(), ["['login', 'status']"])
        self.assertIsNone(logins.view('a'))

    def test_stop_while_the_status_is_being_read_launches_nothing(self):
        self.fake.set('status_sleep', 0.6)
        logins = self.logins()
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(logins.start('a', False)))
        thread.start()
        time.sleep(0.25)
        logins.stop()
        thread.join(10)
        self.assertEqual(outcome, [('revoked',)])
        self.assertEqual(self.fake.pids(), [])

    def test_a_second_start_during_the_status_read_is_busy(self):
        self.fake.set('status_sleep', 0.6)
        logins = self.logins()
        thread = threading.Thread(target=lambda: logins.start('a', False))
        thread.start()
        time.sleep(0.25)
        self.assertEqual(logins.start('b', False), ('busy',))
        thread.join(10)

    def test_without_a_binary_nothing_starts(self):
        self.assertEqual(agent_login.Logins(resolve=lambda: '').start('a', False), ('missing',))
        self.assertEqual(agent_login.Logins(resolve=lambda: str(self.root / 'nope')).start('a', True), ('missing',))

    def test_the_manual_command_never_carries_forbidden_options(self):
        self.assertEqual(agent_login.MANUAL_COMMAND, 'codex login --device-auth')
        source = (ROOT / 'backend/agent_login.py').read_text()
        for forbidden in ('--with-api-key', '--with-access-token', '--console', '--api-key'):
            self.assertNotIn(forbidden, source)

    def test_expiry_kills_the_process_and_its_group(self):
        logins = self.logins(ttl=0.4)
        logins.start('a', False)
        self.wait(logins, 'a', ('waiting', 'expired'))
        view = self.wait(logins, 'a', ('expired',))
        self.assertEqual(set(view), {'agent', 'phase', 'message'})
        self.assertEqual(view['message'], 'El código caducó. Inicia sesión de nuevo.')  # nunca None: la web no queda en blanco
        self.assertFalse(any(alive(pid) for pid in self.fake.pids()))

    def test_a_stuck_parse_fails_without_waiting_for_the_process(self):
        self.fake.set('mode', 'nocode')
        logins = self.logins()
        logins.start('a', False)
        view = self.wait(logins, 'a', ('failed',))
        self.assertEqual(view['command'], 'codex login --device-auth')
        self.assertFalse(any(alive(pid) for pid in self.fake.pids()))

    def test_malformed_output_fails_without_echoing_it(self):
        for mode in ('badhost', 'badscheme', 'userinfo', 'badport', 'badpath', 'brokencode', 'nocode'):
            self.fake.set('mode', mode)
            logins = self.logins()
            logins.start('a', False)
            view = self.wait(logins, 'a', ('failed',))
            text = repr(view)
            for leaked in ('evil', 'LEAKME', 'lower-case', 'auth.openai.com', 'ABCD', 'user@', '8443', 'Welcome'):
                self.assertNotIn(leaked, text, (mode, leaked))
            self.assertEqual(set(view), {'agent', 'phase', 'message', 'command'}, mode)
            self.assertFalse(any(alive(pid) for pid in self.fake.pids()), mode)
            logins.cancel('a')

    def test_exit_zero_is_done_only_if_the_status_confirms_the_session(self):
        self.fake.set('mode', 'exit0')
        logins = self.logins()
        logins.start('a', False)
        self.assertEqual(self.wait(logins, 'a', ('failed', 'done'))['phase'], 'failed')  # estado sigue sin sesión
        self.fake.set('status_code', 0)
        logins.cancel('a')
        self.assertEqual(logins.start('a', True)[0], 'ok')
        view = self.wait(logins, 'a', ('failed', 'done'))
        self.assertEqual((view['phase'], set(view)), ('done', {'agent', 'phase', 'message'}))

    def test_an_approved_login_ends_done(self):
        logins = self.logins()
        logins.start('a', False)
        self.wait(logins, 'a', ('waiting',))
        self.fake.set('approve', 0)
        self.assertEqual(self.wait(logins, 'a', ('done', 'failed'))['phase'], 'done')
        self.assertEqual(agent_login.session_state('codex', str(self.fake.binary)), 'signed-in')

    def test_a_failing_process_ends_failed(self):
        logins = self.logins()
        logins.start('a', False)
        self.wait(logins, 'a', ('waiting',))
        self.fake.set('approve', 3)
        self.assertEqual(self.wait(logins, 'a', ('done', 'failed'))['phase'], 'failed')

    def test_one_job_at_a_time_and_only_for_its_owner(self):
        logins = self.logins()
        logins.start('a', False)
        self.wait(logins, 'a', ('waiting',))
        self.assertEqual(logins.start('b', False), ('busy',))
        self.assertEqual(logins.start('a', True), ('busy',))
        self.assertIsNone(logins.view('b'))
        logins.cancel('b')  # no es suyo
        self.assertEqual(logins.view('a')['phase'], 'waiting')
        logins.cancel('a')
        self.assertEqual(logins.view('a')['phase'], 'cancelled')
        self.assertFalse(any(alive(pid) for pid in self.fake.pids()))
        logins.cancel('a')  # al reconocerlo, se olvida
        self.assertIsNone(logins.view('a'))

    def test_release_and_stop_kill_the_process(self):
        logins = self.logins()
        logins.start('a', False)
        self.wait(logins, 'a', ('waiting',))
        logins.release('a')
        self.assertIsNone(logins.view('a'))
        self.assertFalse(any(alive(pid) for pid in self.fake.pids()))
        before = len(self.fake.pids())
        logins.start('b', False)
        self.wait(logins, 'b', ('waiting',))
        logins.stop()
        self.assertGreater(len(self.fake.pids()), before)
        self.assertFalse(any(alive(pid) for pid in self.fake.pids()))

    def test_stop_waits_for_a_close_that_release_already_started(self):
        pidfile = self.root / 'stubborn.pid'
        stubborn = script(self.root, 'codex', f'import os, signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); open({str(pidfile)!r}, "w").write(str(os.getpid())); time.sleep(300)')
        logins = agent_login.Logins(resolve=lambda: stubborn)
        self.addCleanup(logins.stop)
        with patch.object(agent_login, 'TERM_WAIT', 1.0), patch.object(agent_login, 'KILL_WAIT', 2.0):
            self.assertEqual(logins.start('a', True)[0], 'ok')
            deadline = time.monotonic() + 10
            while not pidfile.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(pidfile.exists())
            time.sleep(0.2)  # que el hijo ya haya instalado su manejador de SIGTERM
            pid = int(pidfile.read_text())
            releasing = threading.Thread(target=logins.release, args=('a',))
            releasing.start()
            time.sleep(0.4)  # release está en la espera tras SIGTERM; el hijo la ignora
            self.assertTrue(alive(pid))
            logins.stop()
            self.assertFalse(alive(pid), 'stop() solo vuelve cuando el cierre en curso ha terminado')
            releasing.join(10)

    def test_confirmation_is_needed_when_a_session_exists(self):
        self.fake.set('status_code', 0)
        logins = self.logins()
        self.assertEqual(logins.start('a', False), ('confirm',))
        self.assertEqual(self.fake.argv(), ["['login', 'status']"])  # no se lanzó device-auth
        self.assertEqual(logins.start('a', True)[0], 'ok')
        self.wait(logins, 'a', ('waiting',))
        self.assertEqual(self.fake.argv()[-1], "['login', '--device-auth']")

    def test_nothing_is_written_to_disk_or_printed(self):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            logins = self.logins()
            logins.start('a', False)
            self.wait(logins, 'a', ('waiting',))
            logins.cancel('a')
        self.assertNotIn('ABCD-12345', out.getvalue() + err.getvalue())
        for path in (self.root / 'env').rglob('*'):
            if path.is_file():
                self.assertNotIn(b'ABCD-12345', path.read_bytes(), path)
                self.assertNotIn(b'auth.openai.com', path.read_bytes(), path)


if __name__ == '__main__':
    unittest.main()
