import base64
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend'))
import native_launcher
import harness
from host_shell import Host


class NativeLauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {'XDG_DATA_HOME':str(self.root/'data')})
        env.start(); self.addCleanup(env.stop)
        self.names = {'claude':'Claude Code','codex':'Codex','codex-2':'Codex-2'}
        self.config = {'launcherMenuEnabled':True, 'agents':{'claude':True,'codex-2':True}}
        self.script = self.root/'Plugin $ with "quotes" % and `backtick`'/'harness.py'

    def sync(self):
        native_launcher.sync_menu(self.config, self.names, self.script)

    def test_menu_tracks_only_selected_profiles_and_removal_keeps_unrelated_entries(self):
        self.sync(); folder = native_launcher.applications_dir()
        other = folder/'unrelated.desktop'; other.write_text('Keep me.')
        self.assertEqual({p.name for p in folder.glob('ai-team-*')}, {'ai-team-claude.desktop','ai-team-codex-2.desktop'})
        self.assertTrue(native_launcher.inspect_menu(self.config,self.names,self.script)['verified'])
        self.config['agents']['claude'] = False; self.sync()
        self.assertFalse((folder/'ai-team-claude.desktop').exists())
        self.config['launcherMenuEnabled'] = False; self.sync()
        self.assertEqual([p.name for p in folder.iterdir()], ['unrelated.desktop'])
        self.assertEqual(other.read_text(), 'Keep me.')

    def test_foreign_edits_block_before_any_other_entry_is_changed(self):
        self.sync(); folder = native_launcher.applications_dir()
        changed = folder/'ai-team-codex-2.desktop'; changed.write_text(changed.read_text()+'# My edit\n')
        baseline = {p.name:p.read_bytes() for p in folder.iterdir()}
        self.config['launcherMenuEnabled'] = False
        with self.assertRaises(native_launcher.LauncherError):self.sync()
        self.assertEqual({p.name:p.read_bytes() for p in folder.iterdir()},baseline)
        self.assertFalse(native_launcher.inspect_menu(self.config,self.names,self.script)['verified'])

    def test_symlink_is_preserved_and_target_cannot_be_overwritten(self):
        folder = native_launcher.applications_dir(); folder.mkdir(parents=True)
        other = self.root/'foreign'; other.write_text('Keep my file.')
        target = folder/'ai-team-claude.desktop'; target.symlink_to(other)
        with self.assertRaises(native_launcher.LauncherError):self.sync()
        self.assertTrue(target.is_symlink())
        self.assertEqual(other.read_text(), 'Keep my file.')
        self.assertFalse((folder/'ai-team-codex-2.desktop').exists())

    @unittest.skipUnless(shutil.which("desktop-file-validate"), "Native desktop validator not installed")
    def test_generated_desktop_passes_native_validator_with_literal_metacharacters(self):
        self.sync()
        for entry in native_launcher.applications_dir().glob('*.desktop'):
            result = subprocess.run(['/usr/bin/desktop-file-validate',str(entry)], capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        with self.assertRaises(native_launcher.LauncherError):
            native_launcher.desktop_quote('invalid\npath')

    def test_terminal_command_passes_profile_as_data_without_permission_or_model_overrides(self):
        home = self.root/'account $(literal)'
        with patch.object(native_launcher.shutil,'which',return_value='/usr/bin/omarchy'), \
             patch.object(native_launcher.subprocess,'Popen') as popen:
            native_launcher.launch('/absolute/codex', 'codex-2', home)
        args = popen.call_args.args[0]
        self.assertEqual(args[:4], ['/usr/bin/omarchy','launch','terminal','/usr/bin/env'])
        self.assertEqual(args[-2:], ['CODEX_HOME='+str(home),'/absolute/codex'])
        self.assertFalse(popen.call_args.kwargs.get('shell',False))
        self.assertFalse(any(x in args for x in ('--approve-for-me','--permission-mode','--model','--dangerously-bypass-approvals-and-sandbox')))

    def test_swayshell_launch_keeps_chdir_right_after_env(self):
        with patch.dict(os.environ, {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root / 'config')},
                        clear=True), \
             patch.object(native_launcher.shutil, 'which', {'swayshellctl': '/x/swayshellctl'}.get), \
             patch.object(native_launcher.subprocess, 'Popen') as popen:
            native_launcher.launch('/absolute/codex', 'codex-2', self.root / '.codex-2', cwd=self.root)
        args = popen.call_args.args[0]
        self.assertEqual(args[0], '/usr/bin/systemd-run')
        index = args.index('/usr/bin/env')
        self.assertEqual(args[index + 1:index + 3], ['-C', str(self.root)])

    def test_launch_without_shell_raises_generalized_error(self):
        with patch.dict(os.environ, {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root / 'config')},
                        clear=True), \
             patch.object(native_launcher.shutil, 'which', return_value=None), \
             self.assertRaises(native_launcher.LauncherError) as error:
            native_launcher.launch('/absolute/codex', 'codex', self.root / '.codex')
        self.assertEqual(str(error.exception), str(native_launcher.tr('No hay un entorno de escritorio compatible para abrir la terminal; ejecuta la CLI directamente en tu terminal.')))

    def test_launch_on_omarchy_without_its_cli_names_the_desktop(self):
        with patch.object(native_launcher, 'detect', return_value=Host('omarchy', None)), \
             patch.object(native_launcher.subprocess, 'Popen') as popen, \
             self.assertRaises(native_launcher.LauncherError) as error:
            native_launcher.launch('/absolute/codex', 'codex', self.root / '.codex')
        self.assertEqual(str(error.exception), str(native_launcher.tr('No hay Omarchy ni Swayshell para abrir la terminal.')))
        popen.assert_not_called()

    def test_wsl_launch_uses_the_windows_terminal_without_a_shell(self):
        tools = {'cmd.exe': '/mnt/c/cmd.exe', 'wsl.exe': '/mnt/c/wsl.exe'}
        with patch.dict(os.environ, {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root / 'config'),
                                     'WSL_DISTRO_NAME': 'Ubuntu'}, clear=True), \
             patch.object(native_launcher.shutil, 'which', tools.get), \
             patch.object(native_launcher.subprocess, 'Popen') as popen:
            # cmd.exe sigue vivo pasado el plazo: se da por bueno.
            popen.return_value.wait.side_effect = subprocess.TimeoutExpired('cmd.exe', 5)
            native_launcher.launch('/absolute/codex', 'codex', self.root / '.codex')
        self.assertEqual(popen.call_args.args[0][:3], ['/mnt/c/cmd.exe', '/c', 'start'])
        self.assertFalse(popen.call_args.kwargs.get('shell', False))
        popen.return_value.wait.assert_called_once_with(timeout=5)

    def test_wsl_opens_home_instead_of_a_windows_drive_folder(self):
        tools = {'cmd.exe': '/mnt/c/cmd.exe', 'wsl.exe': '/mnt/c/wsl.exe'}
        environ = {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root / 'config'), 'WSL_DISTRO_NAME': 'Ubuntu'}
        for folder, expected in (('/mnt/c/Users/x', str(self.root)), ('/mnt/d', str(self.root)), ('/mnt/wsl/x', None)):
            with self.subTest(folder=folder), patch.dict(os.environ, environ, clear=True), \
                 patch.object(native_launcher.shutil, 'which', tools.get), \
                 patch.object(native_launcher.os, 'getcwd', return_value=folder), \
                 patch.object(native_launcher.subprocess, 'Popen') as popen:
                popen.return_value.wait.return_value = 0
                native_launcher.launch('/absolute/codex', 'codex', self.root / '.codex')
                packed = popen.call_args.args[0][-1]
                argv = json.loads(zlib.decompress(base64.urlsafe_b64decode(packed + '=' * (-len(packed) % 4))))['argv']
                self.assertEqual(argv[2] if argv[1] == '-C' else None, expected)

    def test_wsl_launch_errors_are_clear(self):
        tools = {'cmd.exe': '/c/cmd.exe', 'wsl.exe': '/c/wsl.exe'}
        for distro, found, expected in (('Ubuntu', {}, 'cmd.exe'), ('a&b', tools, 'WSL_DISTRO_NAME')):
            environ = {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root / 'config'), 'WSL_DISTRO_NAME': distro}
            with self.subTest(expected=expected), patch.dict(os.environ, environ, clear=True), \
                 patch.object(native_launcher.shutil, 'which', found.get), \
                 patch.object(native_launcher.subprocess, 'Popen') as popen, \
                 self.assertRaises(native_launcher.LauncherError) as error:
                native_launcher.launch('/absolute/codex', 'codex', self.root / '.codex')
            self.assertIn(expected, str(error.exception))
            popen.assert_not_called()

    def test_terminal_cwd_uses_backend_cwd_outside_omarchy(self):
        bins = {'swayshellctl': '/x/swayshellctl', 'omarchy-cmd-terminal-cwd': '/x/omarchy-cmd-terminal-cwd'}
        answer = subprocess.CompletedProcess([], 0, str(self.root), '')
        with patch.dict(os.environ, {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root / 'config')},
                        clear=True), \
             patch.object(native_launcher.shutil, 'which', bins.get), \
             patch.object(native_launcher.subprocess, 'run', return_value=answer) as run:
            self.assertEqual(native_launcher.terminal_cwd(), Path.cwd())
        run.assert_not_called()

    def test_authentication_uses_selected_profile_and_subscription_flow_without_flags_or_tokens(self):
        with patch.object(native_launcher.shutil,'which',return_value='/usr/bin/omarchy'), \
             patch.object(native_launcher.subprocess,'Popen') as popen:
            native_launcher.authenticate('/native/codex','codex-2',self.root/'.codex-2')
            args=popen.call_args.args[0]
            self.assertEqual(args[-3:],['CODEX_HOME='+str(self.root/'.codex-2'),'/native/codex','login'])
            native_launcher.authenticate('/native/claude','claude',self.root/'.claude')
            args=popen.call_args.args[0]
            self.assertEqual(args[-4:],['/native/claude','auth','login','--claudeai'])
            self.assertNotIn('--console',args)

    def test_claude_2_always_passes_its_own_config_dir_and_the_subscription_login(self):
        home = self.root/'.claude-2'
        with patch.object(native_launcher.shutil,'which',return_value='/usr/bin/omarchy'), \
             patch.object(native_launcher.subprocess,'Popen') as popen, \
             patch.dict(native_launcher.os.environ,{},clear=False):
            native_launcher.os.environ.pop('CLAUDE_CONFIG_DIR',None)
            native_launcher.launch('/absolute/claude','claude-2',home)
            args=popen.call_args.args[0]
            self.assertEqual(args[-2:],['CLAUDE_CONFIG_DIR='+str(home),'/absolute/claude'])
            self.assertNotIn('CODEX_HOME='+str(home),args)
            native_launcher.authenticate('/native/claude','claude-2',home)
            args=popen.call_args.args[0]
            self.assertEqual(args[-5:],['CLAUDE_CONFIG_DIR='+str(home),'/native/claude','auth','login','--claudeai'])
            self.assertNotIn('--console',args)
            native_launcher.launch('/absolute/claude','claude',self.root/'.claude')
            self.assertEqual(popen.call_args.args[0][-1:],['/absolute/claude'])
            self.assertFalse(any(x.startswith(('CLAUDE_CONFIG_DIR=','CODEX_HOME=')) for x in popen.call_args.args[0]))


class Claude2ProfileTests(unittest.TestCase):
    def test_claude_2_opens_under_the_context_policy_and_keeps_its_memory_flag(self):
        config = {'memoryEnabled': True, 'agents': {'claude-2': True, 'claude': False}}
        args, env = native_launcher.invocation('claude-2', config=config, cwd=Path.cwd())
        self.assertTrue(args)
        self.assertTrue(any(x.startswith('AI_TEAM_CONTEXT=') and '"memory_enabled": true' in x for x in env))

    def test_main_claude_profile_never_inherits_the_second_account_directory(self):
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '/somewhere/.claude-2'}):
            with harness.agent_profile('claude'):
                self.assertNotIn('CLAUDE_CONFIG_DIR', os.environ)
            self.assertEqual(os.environ['CLAUDE_CONFIG_DIR'], '/somewhere/.claude-2')

    def test_context_run_pins_claude_2_directory_for_the_child(self):
        import context_run
        config = {'context': {'enabled': True}}
        _, environment, _ = context_run.prepare(['claude', '-p', 'x'], 'claude', 'code', config, Path.cwd(), profile='claude-2')
        self.assertEqual(environment['CLAUDE_CONFIG_DIR'], str(Path.home() / '.claude-2'))


if __name__ == '__main__':unittest.main()
