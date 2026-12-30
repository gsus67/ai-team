import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import native_design
import native_plugins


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


if __name__ == '__main__':
    unittest.main()
