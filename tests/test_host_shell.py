import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import host_shell
from host_shell import (
    Host, detect, plugin_update_command, prepare_environment, shell_version,
    terminal_command, terminal_cwd_tool, usage_collector,
)


class HostShellTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.config = self.home / '.config'
        self.environ = {'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.config)}
        self.worktree = self.home / 'worktree'
        self.omarchy = Host('omarchy', '/x/omarchy')
        self.swayshell = Host('swayshell', '/x/swayshellctl')

    def test_detect_prefers_install_location_over_path(self):
        for path, binaries, wanted in (
            ('swayshell/modules/ai-team', {'omarchy': '/x/omarchy'}, Host('swayshell', None)),
            ('omarchy/plugins/gsus67.ai-team', {'swayshellctl': '/x/swayshellctl'}, Host('omarchy', None)),
        ):
            with self.subTest(path=path):
                self.assertEqual(detect(self.config / path, self.environ, binaries.get), wanted)

    def test_detect_from_worktree_falls_back_to_path_order(self):
        binaries = {'omarchy': '/x/omarchy', 'swayshellctl': '/x/swayshellctl'}
        self.assertEqual(detect(self.worktree, self.environ, binaries.get), self.omarchy)
        del binaries['omarchy']
        self.assertEqual(detect(self.worktree, self.environ, binaries.get), self.swayshell)

    def test_detect_finds_swayshellctl_in_app_bin(self):
        tool = self.config / 'swayshell/app/bin/swayshellctl'
        tool.parent.mkdir(parents=True)
        tool.touch()
        self.assertEqual(detect(self.worktree, self.environ, {}.get), Host('none', None))
        tool.chmod(0o700)
        self.assertEqual(detect(self.worktree, {'HOME': str(self.home)}, {}.get),
                         Host('swayshell', str(tool)))

    def test_detect_none_without_any_shell(self):
        self.assertEqual(detect(self.worktree, self.environ, {}.get), Host('none', None))

    def test_plugin_update_command_per_host(self):
        self.assertEqual(plugin_update_command(self.omarchy),
                         ['/x/omarchy', 'plugin', 'update', 'gsus67.ai-team'])
        self.assertEqual(plugin_update_command(self.swayshell),
                         ['/x/swayshellctl', 'module', 'update', 'ai-team', '--yes'])
        self.assertIsNone(plugin_update_command(Host('none', None)))

    def test_shell_version_only_queries_omarchy(self):
        run = Mock(return_value=subprocess.CompletedProcess([], 0, ' 1.2\n', ''))
        self.assertEqual(shell_version(self.swayshell, run), '')
        self.assertEqual(shell_version(Host('none', None), run), '')
        run.assert_not_called()
        self.assertEqual(shell_version(self.omarchy, run), '1.2')
        run.assert_called_once_with(['/x/omarchy', 'version'], capture_output=True, text=True, timeout=3)

    def test_omarchy_terminal_command_is_unchanged(self):
        self.assertEqual(terminal_command(self.omarchy, ['/usr/bin/env', 'x']),
                         ['/x/omarchy', 'launch', 'terminal', '/usr/bin/env', 'x'])

    def test_swayshell_terminal_runs_in_its_own_transient_unit(self):
        cmd = terminal_command(self.swayshell, ['/usr/bin/env', 'x'])
        self.assertEqual(cmd[:4], ['/usr/bin/systemd-run', '--user', '--collect', '--quiet'])
        self.assertIn('Type=exec', cmd)
        self.assertIn('--expand-environment=no', cmd)
        for name in ('WAYLAND_DISPLAY', 'SWAYSOCK', 'DISPLAY', 'XAUTHORITY', 'XDG_CURRENT_DESKTOP'):
            self.assertIn(f'--setenv={name}', cmd)
        self.assertEqual(cmd[cmd.index('/usr/bin/foot') - 1:], ['--', '/usr/bin/foot', '-a', 'ai-team',
                                                               '--', '/usr/bin/env', 'x'])
        self.assertEqual(cmd[-2:], ['/usr/bin/env', 'x'])

    def test_terminal_command_none_host_returns_none(self):
        self.assertIsNone(terminal_command(Host('none', None), ['/usr/bin/env', 'x'], environ={}, which={}.get))

    WINDOWS = {'cmd.exe': '/mnt/c/Windows/System32/cmd.exe', 'wsl.exe': '/mnt/c/Windows/System32/wsl.exe'}

    def wsl_command(self, argv, *, distro='Ubuntu-24.04', tools=None, path='/usr/bin:/mnt/c/Program Files/x'):
        environ = {'PATH': path, 'WSL_INTEROP': '/run/x'}
        if distro is not None:
            environ['WSL_DISTRO_NAME'] = distro
        return terminal_command(Host('none', None), argv, environ=environ,
                                which=(self.WINDOWS if tools is None else tools).get)

    def test_wsl_opens_a_windows_terminal_that_runs_the_exact_argv_in_the_same_distro_and_folder(self):
        argv = ['/usr/bin/env', 'X={"a": "b & calc.exe | %PATH% ^ > x; $(y)"}', '/absolute/codex']
        command = self.wsl_command(argv)
        self.assertEqual(command[:8], [self.WINDOWS['cmd.exe'], '/c', 'start', '',
                                       r'%SystemRoot%\System32\wsl.exe', '-d', 'Ubuntu-24.04', '--exec'])
        self.assertEqual(command[8:10], [sys.executable, str(Path(host_shell.__file__).resolve())])
        self.assertRegex(command[10], r'\A[A-Za-z0-9_-]+\Z')  # nada que cmd.exe pueda interpretar
        with patch.object(host_shell.os, 'chdir') as chdir, patch.object(host_shell.os, 'execv') as execv, \
             patch.dict(os.environ):
            host_shell.run_payload(command[10])
            self.assertEqual(os.environ['PATH'], '/usr/bin:/mnt/c/Program Files/x')
        chdir.assert_called_once_with(os.getcwd())
        execv.assert_called_once_with('/usr/bin/env', argv)

    def test_wsl_without_windows_tools_has_no_terminal(self):
        for missing in self.WINDOWS:
            with self.subTest(missing=missing):
                tools = {name: path for name, path in self.WINDOWS.items() if name != missing}
                self.assertIsNone(self.wsl_command(['/usr/bin/env'], tools=tools))

    def test_wsl_rejects_what_cmd_could_interpret(self):
        for distro in (None, '', 'a&calc', 'a%b', 'a^b'):
            with self.subTest(distro=distro), self.assertRaises(ValueError):
                self.wsl_command(['/usr/bin/env'], distro=distro)
        with patch.object(host_shell.sys, 'executable', '/tmp/a&b/python3'), self.assertRaises(ValueError):
            self.wsl_command(['/usr/bin/env'])

    def test_wsl_rejects_a_command_longer_than_cmd_accepts(self):
        with self.assertRaises(ValueError):
            self.wsl_command(['/usr/bin/env', os.urandom(9000).hex()])

    def test_shell_hosts_keep_priority_inside_wsl(self):
        command = terminal_command(self.omarchy, ['x'], environ={'WSL_DISTRO_NAME': 'Ubuntu'}, which=self.WINDOWS.get)
        self.assertEqual(command, ['/x/omarchy', 'launch', 'terminal', 'x'])

    def test_terminal_cwd_tool_depends_on_the_host(self):
        tools = {'omarchy-cmd-terminal-cwd': '/x/omarchy-cmd-terminal-cwd'}
        self.assertEqual(terminal_cwd_tool(self.omarchy, tools.get), '/x/omarchy-cmd-terminal-cwd')
        self.assertTrue(terminal_cwd_tool(self.swayshell, tools.get).endswith('/backend/sway_cwd.py'))
        self.assertIsNone(terminal_cwd_tool(Host('none', None), tools.get))

    def test_usage_collector_depends_on_the_host(self):
        tool = self.home / 'omarchy/bin/omarchy-agent-usage-claude'
        tool.parent.mkdir(parents=True)
        tool.touch()
        environ = {**self.environ, 'OMARCHY_PATH': str(tool.parent.parent)}
        self.assertEqual(usage_collector(self.omarchy, 'claude', environ, {}.get), str(tool))
        self.assertTrue(usage_collector(self.swayshell, 'claude', environ, {}.get).endswith('/backend/usage_collector_claude.py'))
        self.assertIsNone(usage_collector(Host('none', None), 'claude', environ, {}.get))

    def test_prepare_environment_appends_local_bin_once_on_swayshell(self):
        environ = {'PATH': '/usr/bin'}
        for _ in range(2):
            prepare_environment(self.swayshell, environ, Path('/h'))
            self.assertEqual(environ['PATH'], '/usr/bin:/h/.local/bin')
        for host in (self.omarchy, Host('none', None)):
            environ = {'PATH': '/usr/bin'}
            prepare_environment(host, environ, Path('/h'))
            self.assertEqual(environ, {'PATH': '/usr/bin'})
        environ = {}
        prepare_environment(self.swayshell, environ, Path('/h'))
        self.assertEqual(environ, {'PATH': f'{os.defpath}:/h/.local/bin'})

    def test_prepare_environment_empty_path_has_no_empty_entries(self):
        environ = {'PATH': ''}
        prepare_environment(self.swayshell, environ, self.home)
        entries = environ['PATH'].split(os.pathsep)
        self.assertNotIn('', entries)
        self.assertEqual(entries.count(str(self.home / '.local/bin')), 1)
        self.assertEqual(entries[:-1], os.defpath.split(os.pathsep))
