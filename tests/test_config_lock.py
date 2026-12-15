import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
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

    def test_mutating_command_takes_the_lock_only_to_save(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        observed = {}
        real_load, real_dump = harness.load_config, harness.json.dump

        def load():
            observed['load'] = lock.exists() and lock_is_held_elsewhere(lock)
            return real_load()

        def dump(*args, **kwargs):
            observed['save'] = lock_is_held_elsewhere(lock)
            return real_dump(*args, **kwargs)

        output = io.StringIO()
        with patch.object(harness, 'load_config', load), patch.object(harness.json, 'dump', dump), \
                contextlib.redirect_stdout(output):
            code = harness.main(['set-language', 'en'])
        self.assertEqual(code, 0, output.getvalue())
        self.assertEqual(observed['load'], False)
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

    def test_two_processes_changing_different_settings_keep_both(self):
        import harness
        harness.save_config(harness.load_config())
        directory = Path(self.temp.name) / 'barrier'
        directory.mkdir()
        script = (
            "import sys,time,os;from pathlib import Path\n"
            "sys.path.insert(0,%r);import harness\n"
            "name,other,key,value=sys.argv[1:5];d=Path(%r)\n"
            "config=harness.load_config();(d/name).touch()\n"
            "end=time.time()+20\n"
            "while not (d/other).exists() and time.time()<end:time.sleep(0.02)\n"
            "config[key]=value;harness.save_config(config)\n"
        ) % (str(ROOT / 'backend'), str(directory))
        environment = {**os.environ}
        first = subprocess.Popen([sys.executable, '-B', '-c', script, 'a', 'b', 'language', 'en'], env=environment)
        second = subprocess.Popen([sys.executable, '-B', '-c', script, 'b', 'a', 'defaultAgent', 'claude'], env=environment)
        self.assertEqual((first.wait(timeout=60), second.wait(timeout=60)), (0, 0))
        saved = json.loads(harness.config_path().read_text())
        self.assertEqual((saved.get('language'), saved.get('defaultAgent')), ('en', 'claude'))

    def test_threads_changing_different_settings_keep_every_change(self):
        import harness
        harness.save_config(harness.load_config())
        keys = ['threadKey%d' % number for number in range(6)]
        barrier = threading.Barrier(len(keys))
        errors = []

        def work(key):
            try:
                config = harness.load_config()
                barrier.wait(timeout=20)
                config[key] = True
                harness.save_config(config)
            except Exception as error:  # reported below
                errors.append(error)

        threads = [threading.Thread(target=work, args=(key,)) for key in keys]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(errors, [])
        saved = json.loads(harness.config_path().read_text())
        self.assertTrue(all(saved.get(key) is True for key in keys), saved)

    def test_lock_is_released_when_saving_fails_or_the_command_errors(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        config = harness.load_config()
        config['language'] = 'en'
        with patch.object(harness.json, 'dump', side_effect=OSError('disco lleno')):
            with self.assertRaises(OSError):
                harness.save_config(config)
        self.assertFalse(lock_is_held_elsewhere(lock))
        with patch.object(harness, 'save_config', side_effect=harness.HarnessError('fallo')), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['set-language', 'en']), 1)
        self.assertFalse(lock_is_held_elsewhere(lock))
        self.assertFalse(list(lock.parent.glob('.settings-*')))

    def test_long_commands_do_not_hold_the_settings_lock(self):
        import harness
        lock = harness.config_path().with_name('settings.lock')
        observed = []

        def check(*args, **kwargs):
            observed.append(lock.exists() and lock_is_held_elsewhere(lock))
            return {'filled': [], 'error': ''}

        with patch.object(harness.price_autofill, 'run', check), contextlib.redirect_stdout(io.StringIO()):
            harness.main(['price-autofill'])
        self.assertEqual(observed, [False])

    def test_scheduled_backup_does_not_wait_for_the_settings_lock(self):
        import harness
        harness.save_config(harness.load_config())
        lock = harness.config_path().with_name('settings.lock')
        holder = os.open(lock, os.O_CREAT | os.O_WRONLY, 0o600)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX)
        output = io.StringIO()
        with patch.object(harness, 'CONFIG_LOCK_TIMEOUT', 0.3), \
                patch.object(harness.memory_backups, 'run', return_value={'skipped': 'disabled'}) as run, \
                contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['memory-backup', '--scheduled']), 0)
        run.assert_called_once()

    def test_waiting_after_update_bar_does_not_hold_the_settings_lock(self):
        import harness
        harness.save_config(harness.load_config())
        update = harness.config_path().with_name('after-update.lock')
        lock = harness.config_path().with_name('settings.lock')
        holder = os.open(update, os.O_CREAT | os.O_WRONLY, 0o600)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX)
        real = harness.after_update_lock
        observed = []

        def short(*args, **kwargs):
            @contextlib.contextmanager
            def waiting():
                with real(timeout=1.0, interval=0.05) as locked:
                    observed.append(lock.exists() and lock_is_held_elsewhere(lock))
                    yield locked
            return waiting()

        output = io.StringIO()
        with patch.object(harness, 'after_update_lock', short), contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['after-update']), 0)
            self.assertEqual(harness.main(['reconcile-selected']), 1)
        self.assertEqual(observed, [False, False])
        self.assertIn('Otra actualización sigue en curso', output.getvalue())

    def test_save_config_is_reentrant_inside_the_command_lock(self):
        import harness
        with harness.config_lock():
            harness.save_config(harness.load_config())
            harness.save_config(harness.load_config())
        self.assertTrue(harness.config_path().exists())


    def test_two_processes_creating_the_same_section_keep_both_records(self):
        import harness
        harness.save_config(harness.load_config())
        first, second = harness.load_config(), harness.load_config()
        first['catalogInstalls'] = {'rg': {'deps': []}}
        second['catalogInstalls'] = {'jq': {'deps': []}}
        harness.save_config(first)
        harness.save_config(second)
        saved = json.loads(harness.config_path().read_text())
        self.assertEqual(set(saved['catalogInstalls']), {'rg', 'jq'})

    def test_merge_creates_missing_sections_recursively(self):
        import harness
        merged = harness._merge_changes({}, {'catalogInstalls': {'jq': {'deps': []}}}, {'catalogInstalls': {'rg': {'deps': []}}})
        self.assertEqual(set(merged['catalogInstalls']), {'rg', 'jq'})
        self.assertEqual(harness._merge_changes({}, {'team': {}}, {}), {'team': {}})

    def test_team_roles_and_receipts_are_replaced_as_a_whole(self):
        import harness
        base = {'team': {'roles': {'code': {'agent': 'claude', 'model': 'opus', 'effort': 'high', 'manual': True}}},
                'memory': {'codex': {'id': 'a', 'version': '1', 'digest': 'x', 'home': '/h', 'checkedAt': '1'}}}
        fresh = json.loads(json.dumps(base))
        fresh['team']['roles']['code'] = {'agent': 'codex', 'model': 'gpt', 'effort': 'low', 'manual': True}
        fresh['memory']['codex'] = {'id': 'b', 'version': '2', 'digest': 'y', 'home': '/h', 'checkedAt': '2'}
        new = json.loads(json.dumps(base))
        new['team']['roles']['code']['model'] = 'sonnet'
        new['memory']['codex']['checkedAt'] = '3'
        import harness as h
        merged = h._merge_changes(base, new, fresh)
        self.assertEqual(merged['team']['roles']['code'], {'agent': 'claude', 'model': 'sonnet', 'effort': 'high', 'manual': True})
        self.assertEqual(merged['memory']['codex'], new['memory']['codex'])
        untouched = h._merge_changes(base, base, fresh)
        self.assertEqual(untouched['team']['roles']['code']['agent'], 'codex')

    def test_set_agents_does_not_reconnect_what_another_process_disabled_during_install(self):
        import harness
        config = harness.load_config()
        config['memoryEnabled'] = True
        harness.save_config(config)
        config = harness.load_config()
        seen = []

        def install(agent, action):
            other = harness.load_config()
            other['memoryEnabled'] = False
            harness.save_config(other)
            return {'changed': True}

        def manage(config, key, action, **kwargs):
            seen.append((key, config.get(key + 'Enabled')))

        with patch.object(harness, 'mise_inventory', return_value=({}, '')), \
                patch.object(harness, 'agent_tool', return_value={'installation': 'missing'}), \
                patch.object(harness, 'manage_agent_runtime', side_effect=install), \
                patch.object(harness, 'manage_component', side_effect=manage), \
                patch.object(harness, 'sync_launcher_menu'):
            harness.select_agents(config, {'codex'})
        self.assertIn(('memory', False), seen)
        self.assertNotIn(('memory', True), seen)
        self.assertIs(json.loads(harness.config_path().read_text())['memoryEnabled'], False)


if __name__ == '__main__':
    unittest.main()
