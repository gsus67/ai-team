"""Specialty prompts: stack detection by file names, modes, off by default, no project content, file cap."""
import importlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import specialty
import state_confinement
import team

MARKER = 'CONTENIDO-PRIVADO-DEL-PROYECTO'
REPORT = {'status': 'ok', 'references': '', 'tests': '', 'error': '', 'pending': ''}


class SpecialtyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        state_confinement.guard_writes(self, self.root)
        state_confinement.isolate_env(self, self.root)
        self.project = self.root / 'project'
        self.project.mkdir()

    def make(self, *names):
        for name in names:
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(MARKER)

    def test_detects_each_stack_by_file_names(self):
        cases = {'python': ['pyproject.toml'], 'javascript': ['package.json'], 'rust': ['Cargo.toml'], 'go': ['go.mod'],
                 'qml': ['ui/Panel.qml'], 'shell': ['run.sh'], 'cpp': ['Makefile', 'main.c'], 'csharp': ['App.csproj', 'Program.cs']}
        for stack, names in cases.items():
            with self.subTest(stack=stack):
                folder = tempfile.mkdtemp(dir=self.root)
                for name in names:
                    (Path(folder) / name).parent.mkdir(parents=True, exist_ok=True)
                    (Path(folder) / name).write_text('')
                self.assertEqual(specialty.detect(folder)[0], stack)

    def test_makefile_alone_and_empty_folder_are_generic(self):
        self.make('Makefile')
        self.assertEqual(specialty.detect(self.project), [])
        self.assertIn('ingeniero senior en software', specialty.prompt('t', self.project))

    def test_main_stack_wins_and_minor_ones_are_dropped(self):
        self.make('pyproject.toml', 'a.py', 'deploy.sh')
        self.assertEqual(specialty.detect(self.project), ['python'])
        self.make('package.json', 'pyproject.toml')
        self.assertEqual(sorted(specialty.detect(self.project)), ['javascript', 'python'])

    def test_modes_and_section_order(self):
        self.make('Cargo.toml')
        full = specialty.prompt('Audita el módulo', self.project)
        brief = specialty.prompt('Corrige un typo', self.project)
        titles = [f'Rol: eres ingeniero senior en Rust', 'Misión:', 'Prioridades', 'Reglas obligatorias', 'Auditoría inicial',
                  'Fases, cada una con revisión independiente', 'Criterios de aceptación e informe final', 'Tarea:\nAudita el módulo']
        self.assertEqual([full.index(title) for title in titles], sorted(full.index(title) for title in titles))
        self.assertIn('git diff', full)
        self.assertIn('cargo clippy', full)
        self.assertNotIn('Auditoría inicial', brief)
        self.assertIn('Reglas obligatorias', brief)
        self.assertLess(len(brief), len(full))
        self.assertIn('Fases', specialty.prompt('x', self.project, mode='full'))
        self.assertNotIn('Fases', specialty.prompt('Audita todo', self.project, mode='brief'))

    def test_never_copies_project_content(self):
        self.make('pyproject.toml', 'main.py')
        self.assertNotIn(MARKER,specialty.prompt('t', self.project, mode='full'))

    def test_file_cap_limits_the_names_looked_at(self):
        for index in range(specialty.MAX_ENTRIES + 50):
            (self.project / f'f{index:04}.txt').write_text('')
        self.assertEqual(len(specialty._names(self.project)), specialty.MAX_ENTRIES)
        self.assertEqual(specialty.detect(self.project), [])

    def test_scan_stops_reading_at_the_cap(self):
        for index in range(specialty.MAX_ENTRIES * 3):
            (self.project / f'f{index:04}.txt').write_text('')
        read = []
        real = os.scandir

        class Counting:
            def __init__(self, folder):
                self.scan = real(folder)
            def __enter__(self):
                return (entry for entry in self.scan if read.append(entry.name) or True)
            def __exit__(self, *exc):
                self.scan.close()

        with mock.patch.object(specialty.os, 'scandir', Counting):
            specialty._names(self.project)
        self.assertEqual(len(read), specialty.MAX_ENTRIES)

    def test_csharp_project_files_weigh_as_manifests(self):
        self.make('App.csproj', 'App.sln', 'Program.cs', 'package.json', 'web.js')
        self.assertEqual(specialty.detect(self.project)[0], 'csharp')

    def test_full_mode_needs_a_real_audit_request(self):
        for task in ('Audita el módulo', 'haz una auditoría de seguridad', 'Audit the parser', 'Haz una revisión completa'):
            self.assertEqual(specialty.choose_mode(task), 'full', task)
        for task in ('no hagas auditoría', 'sin auditoría, solo corrige', "don't audit this", 'Corrige el audit log',
                     'añade audit_log a la tabla', 'Revisa el audit trail'):
            self.assertEqual(specialty.choose_mode(task), 'brief', task)

    def test_read_only_roles_get_no_writing_instructions(self):
        self.make('Cargo.toml')
        for role in ('plan', 'review', 'simple'):
            for mode in ('full', 'brief'):
                text = specialty.prompt('t', self.project, mode=mode, role=role)
                for forbidden in ('Implementa', 'corrige', 'revisión independiente', 'cargo clippy', 'ejecuta las pruebas', 'Pide'):
                    self.assertNotIn(forbidden, text, (role, mode))
                self.assertIn('Solo lectura', text)
        for role in ('code', 'code2'):
            self.assertIn('Implementa', specialty.prompt('t', self.project, mode='full', role=role))

    def test_off_by_default_and_setting(self):
        self.assertFalse(specialty.enabled({}))
        self.assertFalse(team.specialty_prompts({}))
        config = {}
        team.set_specialty_prompts(config, True)
        self.assertTrue(specialty.enabled(config))
        with self.assertRaises(team.TeamError):
            team.set_specialty_prompts(config, 'true')

    def test_templates_are_versioned(self):
        self.assertIs(type(specialty.templates()['version']), int)

    def test_run_prefixes_the_task_only_when_enabled(self):
        run = importlib.import_module('context_run')
        self.make('go.mod')
        script = self.root / 'native'
        script.write_text(f'#!{sys.executable}\nimport json,sys\nopen({str(self.root / "argv.json")!r},"w").write(json.dumps(sys.argv))\n'
                          f'print(json.dumps({{"type":"item.completed","item":{{"type":"agent_message","text":json.dumps({REPORT!r})}}}}))\n')
        script.chmod(0o700)
        for config, prefixed in (({}, False), ({'specialtyPrompts': True}, True)):
            with self.subTest(config=config):
                run.run([str(script), 'exec', '-s', 'read-only', 'mi tarea'], 'codex', 'code', config, self.project, output=io.StringIO())
                task = json.loads((self.root / 'argv.json').read_text())[-1]
                self.assertEqual(task.endswith('Tarea:\nmi tarea'), prefixed)
                self.assertEqual('ingeniero senior en Go' in task, prefixed)
                self.assertTrue(prefixed or task == 'mi tarea')

    def test_run_passes_the_role_to_the_prompt(self):
        run = importlib.import_module('context_run')
        self.make('go.mod')
        script = self.root / 'native'
        script.write_text(f'#!{sys.executable}\nimport json,sys\nopen({str(self.root / "argv.json")!r},"w").write(json.dumps(sys.argv))\n'
                          f'print(json.dumps({{"type":"item.completed","item":{{"type":"agent_message","text":json.dumps({REPORT!r})}}}}))\n')
        script.chmod(0o700)
        for role, writes in (('code', True), ('review', False)):
            with self.subTest(role=role):
                run.run([str(script), 'exec', '-s', 'read-only', 'Audita todo'], 'codex', role, {'specialtyPrompts': True}, self.project, output=io.StringIO())
                self.assertEqual('Implementa' in json.loads((self.root / 'argv.json').read_text())[-1], writes)

    def test_prompt_position_by_agent(self):
        run = importlib.import_module('context_run')
        self.assertEqual(run._prompt_position(['claude', '-p', 'tarea', '--model', 'x'], 'claude'), 2)
        self.assertIsNone(run._prompt_position(['claude', '--model', 'x'], 'claude'))
        self.assertEqual(run._prompt_position(['codex', 'exec', '-m', 'x', 'tarea'], 'codex'), 4)
        self.assertEqual(run._prompt_position(['codex', 'exec', '--', 'tarea'], 'codex'), 3)
        self.assertIsNone(run._prompt_position(['codex', 'exec', 'resume', 'a'], 'codex'))
        self.assertIsNone(run._prompt_position(['codex', 'exec', 'review'], 'codex'))
        self.assertIsNone(run._prompt_position(['codex', 'exec', '-'], 'codex'))
        self.assertIsNone(run._prompt_position(['codex', 'review', 'x'], 'codex'))


if __name__ == '__main__':
    unittest.main()
