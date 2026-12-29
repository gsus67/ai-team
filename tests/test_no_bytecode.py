"""SwayShell hashes a module folder: a single new file, __pycache__ included, revokes its trust."""

import ast
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from swayshell_module import build

FAKE_CLAUDE = '''#!/usr/bin/python3
import json
print(json.dumps({"local_command": "usage", "num_turns": 0,
                  "result": "Current session: 7% used\\nCurrent week (all models): 8% used"}))
'''
FAKE_CODEX = '''#!/usr/bin/python3
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    window = {"usedPercent": 9, "windowDurationMins": 300}
    print(json.dumps({"id": request["id"], "result": {"rateLimits": {"primary": window}}}), flush=True)
'''


def imports_plugin_code(tree, siblings):
    """Line of the first import of a module of the plugin, at any depth."""
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            lines += [node.lineno for name in node.names if name.name in siblings]
        elif isinstance(node, ast.ImportFrom) and node.module in siblings:
            lines.append(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr == 'exec_module':
            lines.append(node.lineno)
    return min(lines, default=None)


def flag_line(tree):
    return next((node.lineno for node in tree.body
                 if isinstance(node, ast.Assign) and ast.unparse(node) == 'sys.dont_write_bytecode = True'), None)


class EntryPointSourceTests(unittest.TestCase):
    def test_every_script_that_imports_plugin_code_disables_bytecode_first(self):
        sources = [*ROOT.glob('backend/*.py'), *ROOT.glob('tools/*.py'), *ROOT.glob('tools/usage/*.py')]
        siblings = {path.stem for path in sources}
        checked = 0
        for path in sources:
            tree = ast.parse(path.read_text(encoding='utf-8'))
            is_script = any(isinstance(node, ast.If) and '__name__' in ast.unparse(node.test) for node in tree.body)
            first = imports_plugin_code(tree, siblings - {path.stem})
            if not is_script or first is None:
                continue
            checked += 1
            with self.subTest(script=str(path.relative_to(ROOT))):
                self.assertIsNotNone(flag_line(tree))
                self.assertLess(flag_line(tree), first)
        self.assertGreater(checked, 10)


class ModuleFolderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        # One copy as SwayShell installs it and one outside any host, where nothing starts a terminal or a unit.
        self.installed = self.root / 'config/swayshell/modules/ai-team'
        self.loose = self.root / 'loose'
        build(ROOT, self.installed)
        build(ROOT, self.loose)
        for folder in ('home/.claude', 'home/.codex', 'bin', 'runtime', 'config/omarchy-ai-team', 'project'):
            (self.root / folder).mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, content in (('claude', FAKE_CLAUDE), ('codex', FAKE_CODEX)):
            tool = self.root / 'bin' / name
            tool.write_text(content)
            tool.chmod(0o755)
        for name in ('systemctl', 'mise', 'notify-send', 'secret-tool'):  # shadow the real ones
            (self.root / 'bin' / name).symlink_to('/usr/bin/false')
        self.settings = self.root / 'config/omarchy-ai-team/settings.json'
        self.settings.write_text(json.dumps({'schemaVersion': 1, 'agents': {'claude': True, 'codex': True}}))
        self.settings.chmod(0o600)
        self.environment = {'HOME': str(self.root / 'home'), 'PATH': f'{self.root}/bin:/usr/bin', 'LANG': 'C.UTF-8',
                            'XDG_RUNTIME_DIR': str(self.root / 'runtime'), 'XDG_CONFIG_HOME': str(self.root / 'config'),
                            'XDG_STATE_HOME': str(self.root / 'state'), 'XDG_DATA_HOME': str(self.root / 'data'),
                            'XDG_CACHE_HOME': str(self.root / 'cache')}

    def files(self, folder):
        return sorted(str(path.relative_to(folder)) for path in folder.rglob('*'))

    def script(self, folder, name, *arguments, stdin=''):
        # No -B and no PYTHONDONTWRITEBYTECODE: each entry point has to look after itself.
        return subprocess.run([sys.executable, str(folder / name), *arguments], input=stdin, env=self.environment,
                              cwd=self.root / 'project', capture_output=True, text=True, timeout=60, check=False)

    def test_entry_points_leave_the_module_folder_as_it_was(self):
        before = self.files(self.loose)
        for name, *arguments in (
                ('backend/harness.py', '--help'), ('backend/harness.py', 'status'),
                ('backend/harness.py', 'setup', '--language', 'en'), ('backend/harness.py', 'web', 'status'),
                ('backend/harness.py', 'memory-backup', '--scheduled'),
                ('backend/harness.py', 'catalog-context', '--settings', str(self.settings), '--agent', 'claude'),
                ('backend/memory_mcp.py', '--help'), ('backend/context_run.py', '--help'),
                ('backend/context_state.py', '--help'), ('backend/nous_quota.py', '--help'),
                ('backend/web_local.py', 'status'), ('backend/tested.py', '--help'),
                ('tools/session_usage.py', '--task-tokens', '--before', 'a', '--after', 'b'),
                ('tools/continuation.py', '--help'), ('tools/preview.py', '--help'),
                ('tools/usage/ai_team_usage.py', '--breakdowns-only')):
            done = self.script(self.loose, name, *arguments)
            with self.subTest(entry=(name, *arguments)):
                self.assertNotIn('Traceback', done.stderr)
                self.assertEqual(self.files(self.loose), before)
        payload = base64.urlsafe_b64encode(zlib.compress(json.dumps(
            {'argv': ['/usr/bin/true'], 'cwd': str(self.root), 'path': '/usr/bin'}).encode())).decode()
        self.assertEqual(self.script(self.loose, 'backend/host_shell.py', payload).returncode, 0)
        done = subprocess.run(['/usr/bin/sh', str(self.loose / 'bin/ai-team'), '--help'], env=self.environment,
                              capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.files(self.loose), before)

    def test_usage_children_of_an_installed_module_leave_it_as_it_was(self):
        before = self.files(self.installed)
        event = json.dumps({'hook_event_name': 'UserPromptSubmit'})
        for agent in ('claude', 'codex'):  # the guard runs the collector as a child, which asks the CLI
            done = self.script(self.installed, 'backend/usage_guard.py', '--settings', str(self.settings),
                               '--agent', agent, '--codex-home', str(self.root / 'home/.codex'), stdin=event)
            self.assertEqual((done.returncode, done.stdout), (0, ''), done.stderr)
        cached = sorted((self.root / 'state/omarchy-ai-team').glob('usage-guard*.json'))
        self.assertEqual(sorted(json.loads(path.read_text())[0]['percent'] for path in cached), [0.07, 0.09])
        done = self.script(self.installed, 'tools/usage/ai_team_usage.py')
        self.assertEqual(done.returncode, 0, done.stderr)
        records = self.root / 'state/omarchy/agents/usage'
        self.assertEqual(sorted(path.name for path in records.glob('*.json')), ['claude.json', 'codex.json'])
        self.assertEqual(self.files(self.installed), before)

    def test_this_check_would_notice_bytecode(self):
        folder = self.root / 'control'
        shutil.copytree(self.loose, folder)
        subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); import i18n',
                        str(folder / 'backend')], env=self.environment, timeout=60, check=True)
        self.assertTrue(list(folder.rglob('*.pyc')))


if __name__ == '__main__':
    unittest.main()
