import contextlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from file_snapshot import snapshot
import harness
import native_design
import native_pi
import native_plugins
import native_skills


def skill_file(name, extra=''):
    return f'---\nname: {name}\ndescription: Prueba.\n{extra}---\n\nTexto de {name}.\n'


# One local repository per pinned skill: {repo: {path: content}}.
UPSTREAM = {
    'anthropics/skills': {
        'skills/frontend-design/SKILL.md': skill_file('frontend-design'),
        'skills/frontend-design/LICENSE.txt': 'Apache-2.0\n',
        'skills/otra/SKILL.md': skill_file('otra'),
    },
    'pbakaus/impeccable': {
        'LICENSE': 'Apache-2.0\n',
        'NOTICE.md': 'Notice\n',
        'README.md': 'No se copia\n',
        'hooks/hooks.json': '{}\n',
        '.claude/skills/impeccable/SKILL.md': skill_file('impeccable'),
        '.claude/skills/impeccable/run.sh': '#!/bin/sh\nexit 0\n',
        '.claude/skills/impeccable/hooks/pre.sh': '#!/bin/sh\nexit 0\n',
        '.claude/skills/impeccable/hooks.json': '{}\n',
        '.claude/skills/impeccable/reference/hooks.md': 'Solo documentación\n',
        '.agents/skills/impeccable/SKILL.md': skill_file('impeccable'),
        '.pi/skills/impeccable/SKILL.md': skill_file('impeccable'),
    },
    'vercel-labs/web-interface-guidelines': {
        'command.md': 'Reglas\n',
        'LICENSE': 'MIT\n',
        'README.md': 'No se copia\n',
    },
}


class DesignCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / 'claude'
        self.patched(patch.dict(os.environ, {
            'HOME': str(self.root), 'XDG_DATA_HOME': str(self.root / 'data'),
            'XDG_CONFIG_HOME': str(self.root / 'config'), 'CLAUDE_CONFIG_DIR': str(self.home)}))
        self.commit = {}
        repos = {skill.repo: skill.name for skill in native_design.SKILLS}
        for repo, files in UPSTREAM.items():
            folder = self.root / 'upstream' / repo
            folder.mkdir(parents=True)
            self.upstream_git(folder, 'init', '-q')
            self.upstream_git(folder, 'config', 'uploadpack.allowFilter', 'true')
            self.upstream_git(folder, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
            self.commit[repos[repo]] = self.publish_upstream(folder, files)
        self.patched(patch.object(native_design, 'SKILLS', native_design.SKILLS))
        self.patched(patch.object(native_design, 'BASE', f'file://{self.root}/upstream/'))
        self.patched(patch.object(native_design, 'PROTOCOLS', 'file'))
        self.pin()

    def patched(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def upstream_git(self, folder, *arguments):
        environment = {'PATH': os.environ['PATH'], 'HOME': str(self.root),
                       'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'}
        return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', *arguments],
                              cwd=folder, env=environment, check=True, capture_output=True, text=True).stdout.strip()

    def publish_upstream(self, folder, files):
        for name, content in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            if name.endswith('.sh'):
                path.chmod(0o755)
        self.upstream_git(folder, 'add', '-A')
        self.upstream_git(folder, 'commit', '-q', '-m', 'version')
        return self.upstream_git(folder, 'rev-parse', 'HEAD')

    def pin(self):
        native_design.SKILLS = tuple(skill._replace(commit=self.commit[skill.name])
                                     for skill in native_design.SKILLS)

    def bump(self, name, files=None):
        skill = self.skill(name)
        folder = self.root / 'upstream' / skill.repo
        path = f"{skill.paths['claude']}/SKILL.md"
        self.commit[name] = self.publish_upstream(folder, files or {path: skill_file(name) + 'Nueva versión.\n'})
        self.pin()

    def skill(self, name):
        return next(skill for skill in native_design.SKILLS if skill.name == name)


class DownloadTests(DesignCase):
    def test_download_keeps_only_the_pinned_files_with_private_modes(self):
        previous = os.umask(0)
        self.addCleanup(os.umask, previous)
        native_design.download()
        base = native_design.root() / 'impeccable' / self.commit['impeccable']
        files = {str(p.relative_to(base)) for p in base.rglob('*') if p.is_file()}
        self.assertEqual(files, {'LICENSE', 'NOTICE.md', '.claude/skills/impeccable/SKILL.md',
                                 '.claude/skills/impeccable/run.sh',
                                 '.claude/skills/impeccable/reference/hooks.md',
                                 '.agents/skills/impeccable/SKILL.md', '.pi/skills/impeccable/SKILL.md'})
        self.assertEqual(stat.S_IMODE((base / 'LICENSE').stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((base / '.claude/skills/impeccable/run.sh').stat().st_mode), 0o700)
        folders = [native_design.root(), *(p for p in native_design.root().rglob('*') if p.is_dir())]
        self.assertEqual({stat.S_IMODE(p.stat().st_mode) for p in folders}, {0o700})

    def test_wrapped_skill_ships_the_rules_and_licence_beside_it(self):
        native_design.download()
        folder = native_design.source(self.skill('web-interface-guidelines'), 'claude')
        self.assertLessEqual({'SKILL.md', 'command.md', 'LICENSE'}, {p.name for p in folder.iterdir()})
        self.assertEqual((folder / 'SKILL.md').read_text(), native_design.wrapper())
        self.assertIn('name: web-interface-guidelines\n', native_design.wrapper())
        self.assertIn('command.md', native_design.wrapper())
        self.assertNotIn('://', native_design.wrapper())

    def test_second_download_does_not_run_git(self):
        native_design.download()
        with patch.object(native_design, 'git', side_effect=AssertionError):
            native_design.download()

    def test_interrupted_download_leaves_nothing_and_can_be_retried(self):
        real = native_design.git

        def cut(*arguments, cwd):
            if 'checkout' in arguments:
                raise native_plugins.PluginError('corte')
            return real(*arguments, cwd=cwd)

        with patch.object(native_design, 'git', side_effect=cut), self.assertRaises(native_plugins.PluginError):
            native_design.download()
        self.assertEqual([p for p in native_design.root().rglob('*') if p.is_file()], [])
        self.assertFalse(any(native_design.downloaded(skill) for skill in native_design.SKILLS))
        native_design.download()
        self.assertTrue(all(native_design.downloaded(skill) for skill in native_design.SKILLS))

    def test_a_download_missing_a_needed_file_is_detected_and_repaired(self):
        native_design.download()
        for name, relative in (('frontend-design', 'skills/frontend-design/SKILL.md'),
                               ('impeccable', '.pi/skills/impeccable/SKILL.md'), ('impeccable', 'NOTICE.md'),
                               ('web-interface-guidelines', 'web-interface-guidelines/SKILL.md'),
                               ('web-interface-guidelines', 'web-interface-guidelines/command.md')):
            with self.subTest(missing=relative):
                skill = self.skill(name)
                path = native_design.root() / name / skill.commit / relative
                path.unlink()
                self.assertFalse(native_design.downloaded(skill))
                native_design.download()
                self.assertTrue(path.is_file() and native_design.downloaded(skill))

    def test_leftovers_of_a_killed_download_are_removed_by_the_next_one(self):
        real = native_design.git

        def cut(*arguments, cwd):
            if 'checkout' in arguments:
                raise native_plugins.PluginError('corte')
            return real(*arguments, cwd=cwd)

        @contextlib.contextmanager
        def killed(**options):  # a forced kill never reaches the cleanup
            yield tempfile.mkdtemp(**options)

        with patch.object(native_design, 'git', side_effect=cut), \
                patch.object(native_design.tempfile, 'TemporaryDirectory', killed), \
                self.assertRaises(native_plugins.PluginError):
            native_design.download()
        names = [skill.name for skill in native_design.SKILLS]
        self.assertTrue([path for path in native_design.root().iterdir() if path.name not in names])
        native_design.download()
        self.assertEqual(sorted(path.name for path in native_design.root().iterdir()), sorted(names))

    def test_user_git_configuration_is_ignored(self):
        sentinel = self.root / 'sentinel'
        hooks = self.root / 'user-hooks'
        hooks.mkdir()
        for name in ('post-checkout', 'reference-transaction'):
            (hooks / name).write_text(f'#!/bin/sh\ntouch "{sentinel}"\n')
            (hooks / name).chmod(0o755)
        (self.root / '.gitconfig').write_text(
            f'[url "file:///nonexistent/"]\n\tinsteadOf = file://{self.root}/upstream/\n'
            f'[core]\n\thooksPath = {hooks}\n')
        with patch.dict(os.environ, {'GIT_DIR': str(self.root / 'nonexistent'), 'GIT_CONFIG_COUNT': '1',
                                     'GIT_CONFIG_KEY_0': 'core.hooksPath', 'GIT_CONFIG_VALUE_0': str(hooks)}):
            native_design.download()
        self.assertFalse(sentinel.exists())

    def test_a_failed_fetch_is_a_translated_error_without_git_output(self):
        with patch.object(native_design, 'PROTOCOLS', 'https'):
            with self.assertRaises(native_plugins.PluginError) as raised:
                native_design.download()
        self.assertNotIn('fatal', str(raised.exception))
        self.assertIn('skill de diseño', str(raised.exception))

    def test_missing_git_is_a_translated_error(self):
        with patch.dict(os.environ, {'PATH': str(self.root)}):
            with self.assertRaisesRegex(native_plugins.PluginError, 'git'):
                native_design.download()

    def test_tree_entries_are_listed_with_their_executable_bit(self):
        sha = b'a' * 40
        listing = b'100644 blob ' + sha + b'\ts/a\x00100755 blob ' + sha + b'\trun.sh\x00'
        self.assertEqual(native_design.checked_tree(listing, ['s', 'run.sh']), [('s/a', False), ('run.sh', True)])

    def test_unsafe_tree_entries_are_rejected(self):
        sha = b'a' * 40
        for entry in (b'120000 blob ' + sha + b'\ts/link', b'160000 commit ' + sha + b'\ts/sub',
                      b'100644 blob ' + sha + b'\ts/../x', b'100644 blob ' + sha + b'\t/s/x',
                      b'100644 blob ' + sha + b'\ts/a\nb', b'100644 blob ' + sha + b'\ts/\xff',
                      b'100644 blob ' + sha + b'\ts/.git/config', b'100644 blob ' + sha + b'\tother/x'):
            with self.subTest(entry=entry), self.assertRaises(native_plugins.PluginError):
                native_design.checked_tree(entry + b'\0', ['s'])
        with self.assertRaises(native_plugins.PluginError):
            native_design.checked_tree(b'', ['s'])

    def test_skill_declaring_hooks_is_rejected(self):
        self.bump('frontend-design', {'skills/frontend-design/SKILL.md':
                                      skill_file('frontend-design', 'hooks:\n  PreToolUse: []\n')})
        with self.assertRaises(native_plugins.PluginError):
            native_design.download()
        self.assertFalse(native_design.downloaded(self.skill('frontend-design')))


class AdapterCase(DesignCase):
    def setUp(self):
        super().setUp()
        self.home.mkdir()
        (self.home / 'CLAUDE.md').write_text('Mis reglas.\n')
        self.original_startup = self.startup()
        self.loaded = self.patched(patch.object(native_skills, 'loaded_names',
                                                side_effect=lambda agent, binary, skills: set(skills)))

    def startup(self):
        return (self.home / 'CLAUDE.md').read_text()

    @contextlib.contextmanager
    def account(self, name):
        folder = self.root / name
        folder.mkdir()
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(folder)}):
            yield folder

    def connect(self, agent):
        native_design.download()
        return native_design.apply(agent, agent, 'enable')

    def foreign_skill(self, name):
        folder = self.home / 'skills' / name
        folder.mkdir(parents=True)
        (folder / 'SKILL.md').write_text('Mía.\n')
        return snapshot(folder)

    def statuses(self, enabled):
        target = {'agent': 'claude', 'name': 'Claude Code', **native_design.inspect('claude')}
        rows = native_design.rows({'enabled': enabled, 'targets': [target]}, {'claude'})
        return [row['status'] for row in rows]


class AdapterTests(AdapterCase):
    def test_enable_links_three_skills_and_disable_keeps_the_download(self):
        native_design.download()
        receipt = native_design.apply('claude', 'claude', 'enable')
        state = native_design.inspect('claude', receipt)
        self.assertTrue(state['installed'] and state['enabled'] and state['verified'])
        for skill in native_design.SKILLS:
            self.assertEqual((self.home / 'skills' / skill.name).resolve(), native_design.source(skill, 'claude'))
            self.assertIn(str(native_design.source(skill, 'claude') / 'SKILL.md'), self.startup())
        native_design.apply('claude', 'claude', 'disable', receipt)
        self.assertEqual(list((self.home / 'skills').iterdir()), [])
        self.assertEqual(self.startup(), self.original_startup)
        self.assertTrue(all(native_design.downloaded(skill) for skill in native_design.SKILLS))

    def test_startup_line_restricts_what_impeccable_may_do(self):
        self.connect('claude')
        line = next(row for row in self.startup().splitlines() if 'impeccable' in row)
        for rule in ('no inicies sesión en su servicio', 'no compartas datos de uso', 'no actives sus hooks',
                     'no uses su modo en vivo de pago'):
            with self.subTest(rule=rule):
                self.assertIn(rule, line)

    def test_apply_without_download_fails_and_runs_no_git(self):
        with patch.object(native_design, 'git', side_effect=AssertionError):
            with self.assertRaises(native_plugins.PluginError):
                native_design.apply('claude', 'claude', 'enable')
        self.assertFalse((self.home / 'skills').exists())

    def test_pending_download_message_does_not_ask_to_enable_again(self):
        with self.assertRaises(native_plugins.PluginError) as raised:
            native_design.apply('claude', 'claude', 'enable')
        self.assertNotIn('activa Diseño', str(raised.exception))
        self.assertIn('Conectar pendientes', str(raised.exception))

    def test_rows_keep_telling_which_profile_is_still_pending(self):
        native_design.download()
        linked = {'agent': 'claude', 'name': 'Claude Code', 'enabled': True, 'verified': True}
        failed = {'agent': 'codex', 'name': 'Codex', 'enabled': False, 'verified': False}
        rows = native_design.rows({'enabled': True, 'targets': [linked, failed]}, {'claude', 'codex'})
        self.assertEqual({row['status'] for row in rows}, {'Conectada; pendiente en Codex'})
        stuck = {**linked, 'verified': False}
        rows = native_design.rows({'enabled': False, 'targets': [stuck]}, {'claude'})
        self.assertEqual({row['status'] for row in rows}, {'Desactivación pendiente'})

    def test_foreign_skill_is_kept_and_the_others_connect(self):
        before = self.foreign_skill('impeccable')
        receipt = self.connect('claude')
        state = native_design.inspect('claude', receipt)
        self.assertEqual((state['foreign'], state['verified'], state['blocked']), (['impeccable'], True, False))
        self.assertIn('impeccable', state['detail'])
        self.assertNotIn('impeccable', self.startup())
        native_design.apply('claude', 'claude', 'disable', receipt)
        self.assertEqual(snapshot(self.home / 'skills/impeccable'), before)
        self.assertEqual(self.startup(), self.original_startup)

    def test_three_foreign_skills_block_without_changes(self):
        for skill in native_design.SKILLS:
            self.foreign_skill(skill.name)
        native_design.download()
        before = snapshot(self.home)
        self.assertTrue(native_design.inspect('claude')['blocked'])
        with self.assertRaises(native_plugins.PluginError):
            native_design.apply('claude', 'claude', 'enable')
        self.assertEqual(snapshot(self.home), before)

    def test_a_linked_skills_folder_is_left_alone(self):
        (self.root / 'dotfiles').mkdir()
        (self.home / 'skills').symlink_to(self.root / 'dotfiles', target_is_directory=True)
        native_design.download()
        with self.assertRaises(native_plugins.PluginError):
            native_design.apply('claude', 'claude', 'enable')
        self.assertEqual(list((self.root / 'dotfiles').iterdir()), [])
        self.assertEqual(self.startup(), self.original_startup)

    def test_disable_still_works_after_the_skills_folder_became_a_link(self):
        self.connect('claude')
        (self.home / 'skills').rename(self.root / 'dotfiles')
        (self.home / 'skills').symlink_to(self.root / 'dotfiles', target_is_directory=True)
        native_design.apply('claude', 'claude', 'disable')
        self.assertEqual(list((self.root / 'dotfiles').iterdir()), [])
        self.assertEqual(self.startup(), self.original_startup)

    def test_new_pinned_commit_waits_for_an_explicit_enable(self):
        receipt = self.connect('claude')
        old = (self.home / 'skills/frontend-design').resolve()
        self.bump('frontend-design')
        with patch.object(native_design, 'git', side_effect=AssertionError):
            state = native_design.inspect('claude', receipt)
            self.assertEqual((state['installed'], state['enabled'], state['verified']), (False, True, False))
            with self.assertRaises(native_plugins.PluginError):
                native_design.apply('claude', 'claude', 'verify', receipt)
        self.assertEqual((self.home / 'skills/frontend-design').resolve(), old)
        self.assertTrue((old / 'SKILL.md').is_file())
        receipt = self.connect('claude')
        self.assertTrue(native_design.inspect('claude', receipt)['verified'])
        self.assertNotEqual((self.home / 'skills/frontend-design').resolve(), old)

    def test_two_accounts_are_independent(self):
        receipt = self.connect('claude')
        with self.account('claude-2') as second:
            self.connect('claude')
            native_design.apply('claude', 'claude', 'disable')
            self.assertEqual(list((second / 'skills').iterdir()), [])
        self.assertTrue(native_design.inspect('claude', receipt)['verified'])

    def test_a_cli_that_does_not_load_the_skills_stays_pending(self):
        self.loaded.side_effect = lambda agent, binary, skills: set()
        with self.assertRaises(native_plugins.PluginError):
            self.connect('claude')

    def test_rows_describe_each_state(self):
        self.assertEqual(self.statuses(enabled=False), ['Sin descargar'] * 3)
        self.assertEqual(self.statuses(enabled=True), ['Pendiente de descargar'] * 3)
        native_design.download()
        self.assertEqual(self.statuses(enabled=False), ['Descargada, sin conectar'] * 3)
        self.foreign_skill('impeccable')
        native_design.apply('claude', 'claude', 'enable')
        target = {'agent': 'claude', 'name': 'Claude Code', **native_design.inspect('claude'), 'verified': True}
        rows = native_design.rows({'enabled': True, 'targets': [target]}, {'claude'})
        self.assertEqual([row['status'] for row in rows],
                         ['Conectada', 'Tuya en Claude Code; se conserva', 'Conectada'])
        first = rows[0]
        self.assertEqual((first['name'], first['license'], first['repo'], len(first['commit'])),
                         ('frontend-design', 'Apache-2.0', 'anthropics/skills', 7))
        self.assertTrue(first['purpose'])


class VerifyCommandTests(AdapterCase):
    def setUp(self):
        super().setUp()
        (self.root / '.claude').mkdir()
        tool = {'installation': 'installed', 'binary': 'claude', 'version': '1'}
        agents = [{'id': 'claude', 'name': 'Claude Code', 'enabled': True, **tool}]
        self.patched(patch.object(harness, 'status', side_effect=lambda config, **options: {
            'agents': agents, 'components': [harness.component_status('design', config, agents)]}))
        self.patched(patch.object(harness, 'mise_inventory', return_value=({}, None)))
        self.patched(patch.object(harness, 'agent_tool', return_value=tool))

    def test_verify_fails_while_enabled_design_has_nothing_connected(self):
        with self.assertRaisesRegex(harness.HarnessError, 'sin conectar'):
            harness.manage_component({'designEnabled': True}, 'design', 'verify')

    def test_verify_succeeds_once_the_retry_connected_it(self):
        native_design.download()
        config = {'designEnabled': True}
        harness.manage_component(config, 'design', 'enable')
        harness.manage_component(config, 'design', 'verify')
        self.assertNotIn('lastError', config['design']['claude'])

    def test_verify_of_a_disabled_design_stays_quiet(self):
        harness.manage_component({}, 'design', 'verify')

    def test_disabling_forgets_the_error_of_a_check_without_connection(self):
        config = {'designEnabled': True}
        with self.assertRaises(harness.HarnessError):
            harness.manage_component(config, 'design', 'verify')
        harness.manage_component(config, 'design', 'disable')
        target = harness.status(config)['components'][0]['targets'][0]
        self.assertNotIn('lastError', target)
        self.assertNotIn('sin conectar', target['detail'])


class OtherCliTests(AdapterCase):
    def assert_round_trip(self, agent, skills, startup):
        original = startup()
        receipt = self.connect(agent)
        self.assertTrue(native_design.inspect(agent, receipt)['verified'])
        for skill in native_design.SKILLS:
            self.assertEqual((skills / skill.name).resolve(), native_design.source(skill, agent))
        self.assertIn('frontend-design', startup())
        native_design.apply(agent, agent, 'disable', receipt)
        self.assertEqual(list(skills.iterdir()), [])
        self.assertEqual(startup(), original)

    def test_codex_uses_its_own_copy_and_its_own_writer(self):
        home = self.root / 'codex'
        home.mkdir()
        config = home / 'config.toml'
        config.write_text('developer_instructions = "Mis reglas."\n')

        def layer(binary):
            return str(config), {'config': tomllib.loads(config.read_text()), 'version': 'v1'}

        def write(binary, method, params):
            self.assertEqual(method, 'config/batchWrite')
            config.write_text(f"developer_instructions = {json.dumps(params['edits'][0]['value'])}\n")

        with patch.dict(os.environ, {'CODEX_HOME': str(home)}), \
                patch.object(native_plugins, 'codex_user_layer', side_effect=layer), \
                patch.object(native_plugins, 'codex_request', side_effect=write):
            self.assert_round_trip('codex', home / 'skills',
                                   lambda: tomllib.loads(config.read_text())['developer_instructions'])

    def test_pi_uses_its_own_copy_and_startup_file(self):
        home = self.root / 'pi'
        home.mkdir()
        (home / 'AGENTS.md').write_text('Mis reglas.\n')
        with patch.dict(os.environ, {'PI_CODING_AGENT_DIR': str(home)}):
            self.assert_round_trip('pi', home / 'skills', lambda: (home / 'AGENTS.md').read_text())


class LoadedNamesTests(unittest.TestCase):
    def test_codex_and_pi_report_only_what_they_load(self):
        skills = {'a': Path('/a'), 'b': Path('/b')}
        codex = {'data': [{'skills': [{'path': '/a/SKILL.md', 'enabled': True},
                                      {'path': '/b/SKILL.md', 'enabled': False}]}]}
        pi = {'get_commands': {'commands': [{'name': 'skill:b'}]}}
        with patch.object(native_plugins, 'codex_skills', return_value=codex), \
                patch.object(native_pi, 'metadata', return_value=pi):
            self.assertEqual(native_skills.loaded_names('codex', 'codex', skills), {'a'})
            self.assertEqual(native_skills.loaded_names('pi', 'pi', skills), {'b'})


if __name__ == '__main__':
    unittest.main()
