"""Detección de WSL2 con rutas y entorno inyectados: nunca se declara compatible sin prueba real."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tests'))

import i18n
import state_confinement
import web_local
import wsl_host


class WslDetection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        state_confinement.isolate_env(self, self.root)
        state_confinement.guard_writes(self, self.root)
        self.osrelease = self.root / 'osrelease'
        self.systemd = self.root / 'systemd'
        self.runtime = self.root / 'run'
        self.runtime.mkdir()

    def detect(self, osrelease='5.15.153.1-microsoft-standard-WSL2', env=None, tools=(), systemd=False, paths=None):
        self.osrelease.write_text(osrelease + '\n')
        if systemd:
            self.systemd.mkdir(exist_ok=True)
        environment = {'XDG_RUNTIME_DIR': str(self.runtime), **(env or {})}
        return wsl_host.detect(environment, osrelease=self.osrelease, systemd=self.systemd,
                               which=lambda name: '/usr/bin/' + name if name in tools else None,
                               paths=paths if paths is not None else [self.root / 'home'])

    def test_native_linux_is_not_wsl_and_has_no_notice(self):
        info = self.detect('6.8.0-generic')
        self.assertEqual((info['wsl'], info['detail'], info['issues']), (False, '', []))
        self.assertFalse(info['verified'])

    def test_missing_osrelease_is_not_wsl(self):
        info = wsl_host.detect({}, osrelease=self.root / 'nada', systemd=self.systemd, which=lambda name: None, paths=[])
        self.assertFalse(info['wsl'])

    def test_kernel_or_environment_marks_wsl_and_it_is_never_verified(self):
        for release, env in (('5.15-microsoft-standard-WSL2', {}), ('6.1', {'WSL_DISTRO_NAME': 'Debian'}),
                             ('6.1', {'WSL_INTEROP': '/run/WSL/1_interop'})):
            with self.subTest(release=release, env=env):
                info = self.detect(release, env)
                self.assertTrue(info['wsl'])
                self.assertFalse(info['verified'])
                self.assertIn('no verificado', info['detail'])

    def test_wsl1_is_reported_apart_from_wsl2(self):
        self.assertEqual(self.detect('4.4.0-19041-Microsoft')['version'], '1')
        self.assertEqual(self.detect('5.15.153.1-microsoft-standard-WSL2')['version'], '2')

    def test_old_wsl2_kernel_without_the_wsl2_suffix_is_wsl2(self):
        self.assertEqual(self.detect('4.19.128-microsoft-standard')['version'], '2')

    def test_systemd_dbus_keyring_and_browser_are_detected(self):
        bare = self.detect()
        self.assertEqual((bare['systemd'], bare['dbus'], bare['keyring'], bare['browser']), (False, False, False, ''))
        self.assertEqual(len(bare['issues']), 4)
        (self.runtime / 'bus').touch()
        full = self.detect(tools=('secret-tool', 'wslview'), systemd=True)
        self.assertEqual((full['systemd'], full['dbus'], full['keyring'], full['browser']), (True, True, True, 'wslview'))
        self.assertEqual(full['issues'], [])

    def test_dbus_address_in_the_environment_counts(self):
        self.assertTrue(self.detect(env={'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/x'})['dbus'])

    def test_browser_order_is_wslview_then_cmd_then_xdg_open(self):
        self.assertEqual(self.detect(tools=('xdg-open', 'cmd.exe', 'wslview'))['browser'], 'wslview')
        self.assertEqual(self.detect(tools=('xdg-open', 'cmd.exe'))['browser'], 'cmd.exe')
        self.assertEqual(self.detect(tools=('xdg-open',))['browser'], 'xdg-open')

    def test_data_under_the_windows_drive_is_flagged(self):
        info = self.detect(paths=[Path('/mnt/c/Users/x/.config'), self.root / 'home'])
        self.assertTrue(info['dataOnWindowsDrive'])
        self.assertTrue(any('/mnt/c' in issue for issue in info['issues']))
        self.assertFalse(self.detect(paths=[Path('/mnt/cache/x'), Path('/home/x')])['dataOnWindowsDrive'])

    def test_windows_drive_check_is_ignored_outside_wsl(self):
        self.assertFalse(self.detect('6.8.0', paths=[Path('/mnt/c/x')])['dataOnWindowsDrive'])

    def test_browser_command_uses_wslview_or_cmd_only_inside_wsl(self):
        url = 'http://127.0.0.1:5000/'
        found = {'wslview': '/usr/bin/wslview', 'cmd.exe': '/mnt/c/Windows/cmd.exe', 'xdg-open': '/usr/bin/xdg-open'}
        self.assertEqual(wsl_host.browser_command(url, which=found.get, wsl=True), ['/usr/bin/wslview', url])
        self.assertEqual(wsl_host.browser_command(url, which=lambda n: None if n == 'wslview' else found.get(n), wsl=True),
                         ['/mnt/c/Windows/cmd.exe', '/c', 'start', '', url])
        self.assertEqual(wsl_host.browser_command(url, which=found.get, wsl=False), ['/usr/bin/xdg-open', url])
        self.assertIsNone(wsl_host.browser_command(url, which=lambda n: None, wsl=True))

    def test_browser_command_refuses_foreign_addresses(self):
        self.assertIsNone(wsl_host.browser_command('http://evil.example/ & calc', which=lambda n: '/x/' + n, wsl=True))
        self.assertIsNone(wsl_host.browser_command('http://127.0.0.1:80/&calc', which=lambda n: '/x/' + n, wsl=True))
        self.assertIsNone(wsl_host.browser_command('http://127.0.0.1:80/\n', which=lambda n: '/x/' + n, wsl=True))

    def test_messages_are_translated(self):
        self.osrelease.write_text('5.15-microsoft-standard-WSL2\n')
        with i18n.using('en'):
            english = wsl_host.detect({'XDG_RUNTIME_DIR': str(self.runtime)}, osrelease=self.osrelease, systemd=self.systemd,
                                      which=lambda name: None, paths=[Path('/mnt/c/x')])
        self.assertIn('not verified', english['detail'])
        self.assertEqual(len(english['issues']), 5)
        for issue in english['issues']:
            self.assertNotRegex(issue, '[áéíóúñ]')


class WebOpenBrowser(unittest.TestCase):
    URL = 'http://127.0.0.1:5000/'

    def open(self, command):
        with patch.object(web_local.wsl_host, 'detect', return_value={'wsl': True}), \
                patch.object(web_local.wsl_host, 'browser_command', return_value=command) as built, \
                patch.object(web_local.subprocess, 'Popen') as popen:
            result = web_local.open_browser(self.URL)
        return result, built, popen

    def test_launches_the_command_detached_without_a_shell(self):
        result, built, popen = self.open(['/usr/bin/wslview', self.URL])
        self.assertTrue(result)
        built.assert_called_once_with(self.URL, wsl=True)
        args, kwargs = popen.call_args
        self.assertEqual(args, (['/usr/bin/wslview', self.URL],))
        self.assertTrue(kwargs['start_new_session'])
        self.assertNotIn('shell', kwargs)
        for stream in ('stdin', 'stdout', 'stderr'):
            self.assertIs(kwargs[stream], web_local.subprocess.DEVNULL)

    def test_without_a_browser_nothing_is_started(self):
        result, _, popen = self.open(None)
        self.assertFalse(result)
        popen.assert_not_called()

    def test_launch_failure_returns_false_instead_of_raising(self):
        for error in (OSError(8, 'Exec format error'), FileNotFoundError('wslview')):
            with self.subTest(error=error), \
                    patch.object(web_local.wsl_host, 'detect', return_value={'wsl': True}), \
                    patch.object(web_local.wsl_host, 'browser_command', return_value=['/usr/bin/wslview', self.URL]), \
                    patch.object(web_local.subprocess, 'Popen', side_effect=error):
                self.assertFalse(web_local.open_browser(self.URL))


if __name__ == '__main__':
    unittest.main()
