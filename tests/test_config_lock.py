import contextlib
import fcntl
import io
import os
from pathlib import Path
import sys
import tempfile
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


if __name__ == '__main__':
    unittest.main()
