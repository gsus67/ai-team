import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))


def lock_is_held_elsewhere(path):
    """True if another open file description holds the exclusive flock on `path`."""
    descriptor = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(descriptor)


class ConfigLockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        environment = {'HOME': self.temp.name, 'XDG_CONFIG_HOME': self.temp.name + '/config', 'PATH': '', 'LANG': 'en_US'}
        patcher = patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_mutating_command_holds_the_lock_from_load_to_save(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        observed = {}
        real_load, real_save = harness.load_config, harness.save_config

        def load():
            observed['load'] = lock.exists() and lock_is_held_elsewhere(lock)
            return real_load()

        def save(value):
            observed['save'] = lock_is_held_elsewhere(lock)
            return real_save(value)

        with patch.object(harness, 'load_config', load), patch.object(harness, 'save_config', save), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['set-language', 'en']), 0)
        self.assertEqual(observed['load'], True)
        self.assertEqual(observed['save'], True)
        self.assertFalse(lock_is_held_elsewhere(lock), 'the lock is released after the command')

    def test_status_does_not_take_the_lock(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        observed = []
        real_load = harness.load_config

        def load():
            observed.append(lock.exists() and lock_is_held_elsewhere(lock))
            return real_load()

        with patch.object(harness, 'load_config', load), contextlib.redirect_stdout(io.StringIO()):
            harness.main(['status'])
        self.assertTrue(observed)
        self.assertNotIn(True, observed)

    def test_contended_lock_fails_cleanly_without_touching_settings(self):
        import harness
        harness.save_config(harness.load_config())
        before = harness.config_path().read_text()
        lock = harness.config_path().with_name('settings.lock')
        holder = os.open(lock, os.O_CREAT | os.O_WRONLY, 0o600)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX)
        output = io.StringIO()
        with patch.object(harness, 'CONFIG_LOCK_TIMEOUT', 0.3), contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['set-language', 'es']), 1)
        self.assertIn('"ok": false', output.getvalue())
        self.assertEqual(harness.config_path().read_text(), before)

    def test_save_config_is_reentrant_inside_the_command_lock(self):
        import harness
        with harness.config_lock():
            harness.save_config(harness.load_config())
            harness.save_config(harness.load_config())
        self.assertTrue(harness.config_path().exists())

    def hold(self, name):
        path = Path(os.environ['XDG_CONFIG_HOME']) / 'omarchy-ai-team' / name
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        descriptor = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
        self.addCleanup(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX)

    def test_read_only_commands_do_not_wait_for_the_lock(self):
        import harness
        self.hold('settings.lock')
        for argv, target in ((['launch', 'codex'], 'launch_agent'), (['memory-backup'], None)):
            with self.subTest(argv=argv), patch.object(harness, 'CONFIG_LOCK_TIMEOUT', 0.3), \
                    contextlib.redirect_stdout(io.StringIO()):
                started = time.monotonic()
                if target:
                    with patch.object(harness, target):
                        code = harness.main(argv)
                else:
                    with patch.object(harness.memory_backups, 'run', return_value={'skipped': True}):
                        code = harness.main(argv)
                self.assertEqual(code, 0)

    def test_long_computation_runs_without_the_lock_and_keeps_concurrent_changes(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        for command, module, saved in (('ai-check', harness.ai_check, 'aiCheck'), ('price-autofill', harness.price_autofill, 'priceAutofill')):
            with self.subTest(command=command):
                seen = {}

                def run(config, snapshot, guard=None):
                    seen['held'] = lock.exists() and lock_is_held_elsewhere(lock)
                    with patch.object(harness, 'launch_agent'), contextlib.redirect_stdout(io.StringIO()):
                        seen['launch'] = harness.main(['launch', 'codex'])  # must not wait for this command
                    with contextlib.redirect_stdout(io.StringIO()):
                        seen['other'] = harness.main(['set-default-agent', 'none'])
                        harness.main(['set-language', 'en'])
                    return {'error': '', 'filled': [], 'checkedAt': 'x'}

                with patch.object(module, 'run', run), patch.object(harness, 'CONFIG_LOCK_TIMEOUT', 0.5), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(harness.main([command]), 0)
                self.assertEqual((seen['held'], seen['launch'], seen['other']), (False, 0, 0))
                config = harness.load_config()
                self.assertEqual(config['language'], 'en')
                self.assertEqual(config[saved]['checkedAt'], 'x')
                self.assertFalse(lock_is_held_elsewhere(lock))

    def test_price_autofill_applies_its_proposals_under_the_lock_and_keeps_a_concurrent_price_save(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        seen = {}
        original = harness.price_table.apply_proposals

        def apply_proposals(proposals):
            seen['held'] = lock.exists() and lock_is_held_elsewhere(lock)
            return original(proposals)

        def run_chief(*args, **kwargs):
            # A price-save lands while the chief model is still answering (no lock is held then).
            with contextlib.redirect_stdout(io.StringIO()):
                seen['save'] = harness.main(['price-save', json.dumps({'gpt-6.1-sol': {'input': '7'}})])
            return subprocess.CompletedProcess(args, 0, stdout='{}', stderr='')

        with patch.object(harness.price_autofill, 'chief', return_value={'id': 'codex'}), \
                patch.object(harness.price_autofill, 'command', return_value=['x']), \
                patch.object(harness.price_autofill.subprocess, 'run', run_chief), \
                patch.object(harness.price_autofill, 'extract', return_value={'gpt-6-luna': {'input': 1, 'source': 's'}}), \
                patch.object(harness.price_table, 'apply_proposals', apply_proposals), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['price-autofill']), 0)
        self.assertEqual(seen['save'], 0)
        self.assertIs(seen['held'], True)
        table = {row['model']: row for row in harness.price_table.rows()}
        self.assertEqual(table['gpt-6.1-sol']['input'], 7.0)
        self.assertEqual(table['gpt-6-luna']['input'], 1.0)

    def test_restore_preview_installs_ecc_under_the_lock_only_when_it_is_missing(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        lock.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        lock.touch()
        absent = {'installed': False, 'path': '', 'version': '', 'node': '', 'digest': ''}
        present = {**absent, 'installed': True, 'path': '/x', 'node': '/usr/bin/node'}
        for command in ('memory-preview', 'memory-restore'):
            for runtime, expected in ((absent, True), (present, False)):
                with self.subTest(command=command, installed=runtime['installed']):
                    seen = {}

                    def ensure():
                        seen['held'] = lock_is_held_elsewhere(lock)
                        raise harness.HarnessError('stop here')

                    with patch.object(harness.shared_memory, 'inspect_runtime', return_value=runtime), \
                            patch.object(harness.shared_memory, 'ensure_runtime', ensure), \
                            contextlib.redirect_stdout(io.StringIO()):
                        harness.main([command, '/nonexistent.zip'] + (['token'] if command == 'memory-restore' else []))
                    self.assertIs(seen['held'], expected)
                    self.assertFalse(lock_is_held_elsewhere(lock))

    def test_two_processes_with_different_keys_keep_both(self):
        import harness
        script = str(ROOT / 'backend' / 'harness.py')
        env = {**os.environ, 'PATH': os.defpath}
        for round_ in range(3):
            language = ('en', 'es', 'en')[round_]
            default = ''
            processes = [subprocess.Popen([sys.executable, '-B', script, *argv], env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                         for argv in (['set-language', language], ['set-default-agent', 'none'])]
            self.assertEqual([process.wait(timeout=60) for process in processes], [0, 0])
            config = json.loads(harness.config_path().read_text())
            self.assertEqual((config['language'], config['defaultAgent']), (language, default))

    def test_lock_is_released_after_a_failing_command(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['set-default-agent', 'codex']), 1)  # profile not selected
        self.assertFalse(lock_is_held_elsewhere(lock))

    def test_default_wait_is_120_seconds_and_error_names_the_holder(self):
        import harness
        self.assertEqual(harness.CONFIG_LOCK_TIMEOUT, 120.0)
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import harness\n"
                "with harness.config_lock(owner='ai-check'):\n    print('ready', flush=True); time.sleep(30)")
        holder = subprocess.Popen([sys.executable, '-B', '-c', code, str(ROOT / 'backend')], env=dict(os.environ),
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), 'ready')
        output = io.StringIO()
        with patch.object(harness, 'CONFIG_LOCK_TIMEOUT', 0.3), contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['set-language', 'es']), 1)
        self.assertIn('ai-check', json.loads(output.getvalue())['error'])

    def test_after_update_and_reconcile_take_their_lock_before_the_config_lock(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        real = harness.after_update_lock
        for command in ('after-update', 'reconcile-selected'):
            with self.subTest(command=command):
                seen = []

                def ordered(*args, **kwargs):
                    seen.append(lock.exists() and lock_is_held_elsewhere(lock))
                    return real(*args, **kwargs)

                with patch.object(harness, 'after_update_lock', ordered), \
                        patch.object(harness, 'reconcile_selected', return_value={'errors': [], 'repaired': []}), \
                        patch.object(harness, 'refresh_connections', return_value=[]), \
                        contextlib.redirect_stdout(io.StringIO()):
                    harness.main([command])
                self.assertEqual(seen, [False])

    def test_after_update_stays_silent_when_other_bars_run_or_a_long_command_holds_the_lock(self):
        import harness
        self.hold('after-update.lock')
        self.hold('settings.lock')
        real = harness.after_update_lock
        output = io.StringIO()
        started = time.monotonic()
        with patch.object(harness, 'after_update_lock', lambda: real(timeout=0.2, interval=0.05)), \
                patch.object(harness, 'CONFIG_LOCK_TIMEOUT', 2), contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['after-update']), 0)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertIs(json.loads(output.getvalue())['ok'], True)


if __name__ == '__main__':
    unittest.main()
