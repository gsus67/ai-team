"""El núcleo y la CLI funcionan sin Omarchy, Hyprland ni Sway (Fedora/Debian/WSL2)."""
import json
import os
import subprocess
import sys
import tempfile
import time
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
        self.assertFalse(host['canOpenTerminal'])

    def test_read_only_and_memory_commands_answer_without_a_traceback(self):
        for args in (('memory-doctor',), ('memory-backup',), ('memory-export',), ('launch-default',), ('launch', 'claude')):
            with self.subTest(args=args):
                code, reply = self.run_cli(*args)
                self.assertEqual((code, reply['ok']), (1, False))
                self.assertTrue(reply['error'])
                self.assertNotIn('Errno', reply['error'])

    def test_each_failure_names_its_expected_cause(self):
        for args, expected in ((('memory-doctor',), 'Enable or check the ECC runtime'),
                               (('memory-backup',), 'backup destination is not configured'),
                               (('memory-export',), 'backup destination is not configured'),
                               (('launch-default',), 'Choose a default agent'),
                               (('launch', 'claude'), 'profile is not selected')):
            with self.subTest(args=args):
                self.assertIn(expected, self.run_cli(*args)[1]['error'])

    def test_memory_configure_without_a_host_succeeds(self):
        destination = self.root / 'dest'; destination.mkdir()
        code, reply = self.run_cli('memory-configure', str(destination), '--hours', '6', '--keep', '3')
        self.assertEqual((code, reply['ok']), (0, True), reply)

    def test_daily_schedule_without_systemctl_fails_clearly_and_changes_nothing(self):
        destination = self.root / 'dest'; destination.mkdir()
        self.assertTrue(self.run_cli('memory-configure', str(destination), '--hours', '6', '--keep', '3')[1]['ok'])
        settings = self.root / 'config/omarchy-ai-team/settings.json'
        before = settings.read_bytes()
        code, reply = self.run_cli('memory-schedule', 'true')
        self.assertEqual((code, reply['ok']), (1, False))
        self.assertIn('systemd', reply['error'])
        self.assertIn('manual backups remain available', reply['error'])
        self.assertNotIn('Errno', reply['error'])
        self.assertEqual(settings.read_bytes(), before)
        self.assertFalse((self.root / 'config/systemd').exists())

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
        self.assert_host_neutral(reply['error'])

    def assert_host_neutral(self, *texts):
        for text in texts:
            self.assertTrue(text)
            self.assertNotRegex(text, r'(?i)omarchy|swayshell|\bpanel\b|\bbar\b|\bbarra\b')

    def select_claude(self):
        settings = self.root / 'config/omarchy-ai-team/settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'schemaVersion': 1, 'agents': {'claude': True}, 'defaultAgent': 'claude'}))

    def test_status_texts_do_not_name_a_desktop_without_a_host(self):
        claude = self.bin / 'claude'
        claude.write_text('#!/bin/sh\nexit 0\n'); claude.chmod(0o755)
        self.select_claude()
        for distro in ('', 'Ubuntu'):  # plain Linux, and WSL without cmd.exe/wsl.exe
            with self.subTest(distro=distro):
                self.env['WSL_DISTRO_NAME'] = distro
                data = self.run_cli('status')[1]['data']
                self.assertTrue(data['launcher']['canLaunch'])
                self.assert_host_neutral(data['host']['detail'], data['launcher']['detail'])

    def test_installing_an_agent_without_mise_says_what_to_do(self):
        self.env['WSL_DISTRO_NAME'] = 'Ubuntu'
        for args in (('set-agent', 'claude', 'true'), ('agent-install', 'claude')):
            with self.subTest(args=args):
                code, reply = self.run_cli(*args)
                self.assertEqual((code, reply['ok']), (1, False))
                self.assertIn('https://mise.jdx.dev', reply['error'])
                self.assert_host_neutral(reply['error'])

    def test_joint_update_without_a_host_skips_the_plugin_step(self):
        self.env['WSL_DISTRO_NAME'] = 'Ubuntu'
        code, reply = self.run_cli('runtime-update', 'core')
        self.assertEqual((code, reply['ok']), (0, True), reply.get('error'))
        self.assertNotIn('plugin', [row['component'] for row in reply['operation']['updates']])
        self.assertIn('AI Team is not updated from here.', reply['message'])

    def test_joint_update_without_a_host_reports_a_linked_installation(self):
        for path in ('omarchy/plugins/gsus67.ai-team', 'swayshell/modules/ai-team'):
            with self.subTest(path=path):
                link = self.root / 'config' / path
                link.parent.mkdir(parents=True)
                link.symlink_to(ROOT, target_is_directory=True)
                code, reply = self.run_cli('runtime-update', 'core')
                link.unlink()
                self.assertEqual((code, reply['ok']), (1, False))
                self.assertIn('Plugin:', reply['error'])
                self.assertNotIn('AI Team is not updated from here.', reply['message'])

    def test_wsl_opens_the_selected_profile_through_the_windows_terminal(self):
        ran, asked = self.root / 'ran', self.root / 'asked'
        for name, body in (('claude', f'echo "$PWD" > "{ran}"'),
                           ('cmd.exe', f'printf "%s\\n" "$@" > "{asked}.tmp"; /usr/bin/mv "{asked}.tmp" "{asked}"'),
                           ('wsl.exe', 'exit 0')):
            script = self.bin / name
            script.write_text(f'#!/bin/sh\n{body}\n'); script.chmod(0o755)
        settings = self.root / 'config/omarchy-ai-team/settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'schemaVersion': 1, 'agents': {'claude': True}, 'defaultAgent': 'claude'}))
        self.env['WSL_DISTRO_NAME'] = 'Ubuntu'
        _, reply = self.run_cli('status')
        self.assertTrue(reply['data']['launcher']['canLaunch'])
        self.assertIn('Windows terminal', reply['data']['launcher']['detail'])
        self.assertIn('Windows terminal', reply['data']['host']['detail'])
        code, reply = self.run_cli('launch', 'claude')
        self.assertEqual((code, reply['ok']), (0, True), reply.get('error'))
        for _ in range(100):  # the terminal is detached from the backend
            if asked.exists():
                break
            time.sleep(0.05)
        args = asked.read_text().splitlines()
        self.assertEqual(args[:3], ['/c', 'start', ''])
        # What wsl.exe --exec would run inside the new window.
        subprocess.run(args[args.index('--exec') + 1:], env={'PATH': str(self.bin)}, cwd='/', timeout=60, check=True)
        self.assertEqual(ran.read_text().strip(), os.getcwd())
        self.assertTrue(self.run_cli('status')[1]['data']['host']['canOpenTerminal'])
        (self.bin / 'cmd.exe').write_text('#!/bin/sh\nexit 1\n')
        code, reply = self.run_cli('launch', 'claude')
        self.assertEqual((code, reply['ok']), (1, False))
        self.assertIn('cmd.exe', reply['error'])


class XdgPaths(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_price_file_follows_xdg_config_home(self):
        env = {'HOME': str(self.root / 'home'), 'XDG_CONFIG_HOME': str(self.root / 'cfg')}
        with patch.dict(os.environ, env):
            self.assertEqual(price_table.path(), self.root / 'cfg/omarchy/agents/prices.json')
            self.assertEqual(ai_team_usage.prices_path(), self.root / 'cfg/omarchy/agents/prices.json')

    def prices_file(self, base, price):
        file = self.root / base / 'omarchy/agents/prices.json'
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({'m': {'input': price}}))
        return file

    def test_price_file_falls_back_to_the_legacy_location_read_only(self):
        legacy = self.prices_file('home/.config', 1.5)
        before = legacy.read_bytes()
        env = {'HOME': str(self.root / 'home'), 'XDG_CONFIG_HOME': str(self.root / 'cfg')}
        with patch.dict(os.environ, env):
            self.assertEqual(price_table.path(), self.root / 'cfg/omarchy/agents/prices.json')
            self.assertEqual(price_table._load()['m']['input'], 1.5)
            self.assertEqual(ai_team_usage.prices.load_prices(ai_team_usage.prices_path(), legacy=ai_team_usage.prices.legacy_path())['m']['input'], 1.5)
        self.assertFalse((self.root / 'cfg').exists())
        self.assertEqual(legacy.read_bytes(), before)

    def test_price_file_in_xdg_wins_over_the_legacy_one(self):
        self.prices_file('home/.config', 1.5); self.prices_file('cfg', 2.5)
        env = {'HOME': str(self.root / 'home'), 'XDG_CONFIG_HOME': str(self.root / 'cfg')}
        with patch.dict(os.environ, env):
            self.assertEqual(price_table._load()['m']['input'], 2.5)
            self.assertEqual(ai_team_usage.prices.load_prices(ai_team_usage.prices_path(), legacy=ai_team_usage.prices.legacy_path())['m']['input'], 2.5)

    def test_price_file_keeps_the_current_default_without_xdg(self):
        with patch.dict(os.environ, {'HOME': str(self.root / 'home')}):
            os.environ.pop('XDG_CONFIG_HOME', None)
            expected = self.root / 'home/.config/omarchy/agents/prices.json'
            self.assertEqual(price_table.path(), expected)
            self.assertEqual(ai_team_usage.prices_path(), expected)


if __name__ == '__main__':
    unittest.main()
