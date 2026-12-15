"""El núcleo y la CLI funcionan sin Omarchy, Hyprland ni Sway (Fedora/Debian/WSL2)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tools/usage'))
import price_table
import ai_team_usage


class NoHostCli(unittest.TestCase):
    """Ejecuta el backend real con HOME/XDG temporales y un PATH sin `omarchy`."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / 'bin'; self.bin.mkdir()
        for name in ('python3', 'env'):
            (self.bin / name).symlink_to(Path('/usr/bin') / name)
        self.env = {'HOME': str(self.root / 'home'), 'XDG_CONFIG_HOME': str(self.root / 'config'),
                    'XDG_STATE_HOME': str(self.root / 'state'), 'XDG_DATA_HOME': str(self.root / 'data'),
                    'XDG_CACHE_HOME': str(self.root / 'cache'), 'PATH': str(self.bin), 'NOUS_TEST_TIMEOUT': '3'}
        (self.root / 'home').mkdir()

    def run_cli(self, *args):
        done = subprocess.run([sys.executable, str(ROOT / 'backend/harness.py'), *args], env=self.env,
                              capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL, check=False)
        self.assertNotIn('Traceback', done.stderr + done.stdout, done.stderr)
        return done.returncode, json.loads(done.stdout)

    def test_status_reports_an_unavailable_host_instead_of_failing(self):
        code, reply = self.run_cli('status')
        host = reply['data']['host']
        self.assertEqual((code, reply['ok'], host['name'], host['available']), (0, True, 'none', False))
        self.assertIn('Desktop host unavailable', host['detail'])
        self.assertEqual(host['cli'], '')

    def test_read_only_and_memory_commands_answer_without_a_traceback(self):
        for args in (('memory-doctor',), ('memory-backup',), ('memory-export',), ('launch-default',), ('launch', 'claude')):
            with self.subTest(args=args):
                code, reply = self.run_cli(*args)
                self.assertEqual((code, reply['ok']), (1, False))
                self.assertTrue(reply['error'])

    def test_memory_diagnose_is_a_clear_report_not_a_crash(self):
        code, reply = self.run_cli('memory-diagnose', 'claude')
        self.assertEqual((code, reply['agent']), (1, 'claude'))
        self.assertFalse(reply['usable']['ok'])

    def test_launch_of_a_selected_profile_names_the_missing_host(self):
        claude = self.bin / 'claude'
        claude.write_text('#!/bin/sh\nexit 0\n'); claude.chmod(0o755)
        settings = self.root / 'config/omarchy-ai-team/settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'schemaVersion': 1, 'agents': {'claude': True}, 'defaultAgent': 'claude'}))
        code, reply = self.run_cli('launch', 'claude')
        self.assertEqual((code, reply['ok']), (1, False))
        self.assertTrue('Omarchy' in reply['error'] and 'Swayshell' in reply['error'], reply['error'])


class XdgPaths(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_price_file_follows_xdg_config_home(self):
        env = {'HOME': str(self.root / 'home'), 'XDG_CONFIG_HOME': str(self.root / 'cfg')}
        with patch.dict(os.environ, env):
            self.assertEqual(price_table.path(), self.root / 'cfg/omarchy/agents/prices.json')
            self.assertEqual(ai_team_usage.prices_path(), self.root / 'cfg/omarchy/agents/prices.json')

    def test_price_file_keeps_the_current_default_without_xdg(self):
        with patch.dict(os.environ, {'HOME': str(self.root / 'home')}):
            os.environ.pop('XDG_CONFIG_HOME', None)
            expected = self.root / 'home/.config/omarchy/agents/prices.json'
            self.assertEqual(price_table.path(), expected)
            self.assertEqual(ai_team_usage.prices_path(), expected)


if __name__ == '__main__':
    unittest.main()
