import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from swayshell_module import build, rewrite_imports


def _strip_line_comments(text: str) -> str:
    return re.sub(r'(?<!:)//.*', '', text)


def _declared_members(text: str) -> set[str]:
    cleaned = _strip_line_comments(text)
    props = re.findall(
        r'(?:^|[;{])\s*(?:(?:readonly|required|default)\s+)*property\s+\S+\s+(\w+)\b',
        cleaned,
        flags=re.MULTILINE,
    )
    funcs = re.findall(r'(?:^|[;{])\s*function\s+(\w+)\s*\(', cleaned, flags=re.MULTILINE)
    return set(props) | set(funcs)


def _qt_object_block(text: str, prop_name: str) -> str | None:
    match = re.search(rf'\bproperty\s+\S+\s+{re.escape(prop_name)}\s*:\s*\w+\s*\{{', text)
    if not match:
        return None
    depth = 0
    start = match.end() - 1
    for index in range(start, len(text)):
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return text[start + 1:index]
    return None


def _qmldir_types(path: Path) -> set[str]:
    types: set[str] = set()
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if parts[0] in ('module', 'prefer', 'depends', 'classname', 'typeinfo', 'plugin', 'optional'):
            continue
        if parts[0] == 'singleton' and len(parts) >= 2:
            types.add(parts[1])
        else:
            types.add(parts[0])
    return types


def _confirm_dialog_names(text: str) -> set[str]:
    names: set[str] = set()
    for match in re.finditer(r'\b(?:Ui\.)?ConfirmDialog\s*\{', text):
        depth = 0
        start = match.end() - 1
        for index in range(start, len(text)):
            if text[index] == '{':
                depth += 1
            elif text[index] == '}':
                depth -= 1
                if depth == 0:
                    block = text[start + 1:index]
                    name_match = re.search(r'\bobjectName\s*:\s*["\']([^"\']+)["\']', block)
                    if name_match:
                        names.add(name_match.group(1))
                    break
    return names


class SwayshellModuleTests(unittest.TestCase):
    def test_rewrite_imports_maps_omarchy_imports_to_shim(self):
        source = (
            'import QtQuick\n'
            'import qs.Ui as Ui\n'
            'import qs.Commons\n'
            'import qs.Commons as Commons\n'
        )
        expected = (
            'import QtQuick\n'
            'import "shim/Ui" as Ui\n'
            'import "shim/Commons"\n'
            'import "shim/Commons" as Commons\n'
        )
        self.assertEqual(rewrite_imports(source), expected)
        for forbidden in ('import Quickshell\n', 'import Quickshell.Io\n'):
            with self.subTest(forbidden=forbidden.strip()):
                with self.assertRaises(ValueError):
                    rewrite_imports(forbidden)

    def test_build_copies_module_layout_without_omarchy_only_files(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / 'ai-team'
            build(ROOT, dest)
            for rel in (
                'module.json', 'Widget.qml', 'SwayPanel.qml',
                'state/AiTeamBackend.qml', 'shim/Ui/qmldir', 'shim/Commons/qmldir',
                'backend/harness.py', 'I18n.js', 'translations/en.json', 'manifest.json',
            ):
                with self.subTest(expected=rel):
                    self.assertTrue((dest / rel).is_file(), f'missing {rel}')
            for forbidden in ('Panel.qml', 'tests', 'Makefile', '.github'):
                with self.subTest(forbidden=forbidden):
                    self.assertFalse((dest / forbidden).exists(), f'unexpected {forbidden}')

    def test_built_qml_has_no_omarchy_or_quickshell_imports(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / 'ai-team'
            build(ROOT, dest)
            qml_files = sorted(dest.rglob('*.qml'))
            self.assertTrue(qml_files)
            for path in qml_files:
                text = path.read_text(encoding='utf-8')
                for forbidden in ('import qs.Ui', 'import qs.Commons', 'import Quickshell'):
                    with self.subTest(file=str(path.relative_to(dest)), forbidden=forbidden):
                        self.assertNotIn(forbidden, text)

    def test_build_refuses_non_empty_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp)
            (dest / 'existing').write_text('x', encoding='utf-8')
            with self.assertRaises(FileExistsError):
                build(ROOT, dest)

    def test_build_package_stays_within_swayshell_limits(self):
        qml_name_re = re.compile(r'^[A-Z][A-Za-z0-9_]{0,63}\.qml$')
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / 'ai-team'
            build(ROOT, dest)
            entries = list(dest.rglob('*'))
            files = [p for p in entries if p.is_file()]
            dirs = [p for p in entries if p.is_dir()]
            total_bytes = sum(p.stat().st_size for p in files)
            max_depth = max((len(p.relative_to(dest).parts) for p in entries), default=0)
            self.assertLessEqual(total_bytes, 5242880)
            self.assertLessEqual(len(files), 500)
            self.assertLessEqual(len(dirs), 500)
            self.assertLessEqual(max_depth, 8)
            for path in files:
                if path.suffix == '.qml':
                    with self.subTest(qml=str(path.relative_to(dest))):
                        self.assertRegex(path.name, qml_name_re)

    def test_module_manifest_values(self):
        manifest = json.loads((ROOT / 'swayshell/module.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['schema'], 1)
        self.assertEqual(manifest['id'], 'ai-team')
        self.assertEqual(manifest['name'], 'AI Team')
        self.assertEqual(manifest['widget'], 'Widget.qml')
        self.assertEqual(manifest['panel'], 'SwayPanel.qml')
        self.assertIs(manifest['network'], True)
        self.assertIs(manifest['defaultEnabled'], False)
        self.assertEqual(manifest['packages']['required'], ['python3', 'foot'])
        # What SwayShell shows before trusting: it writes settings, runs CLIs and uses their logins and the keyring.
        self.assertEqual(manifest['permissions'], ['files', 'process', 'network', 'credentials', 'auth'])

    def test_backend_runner_uses_systemd_run_with_locale_and_expand_off(self):
        text = (ROOT / 'swayshell/state/AiTeamBackend.qml').read_text(encoding='utf-8')
        for token in (
            '/usr/bin/systemd-run',
            '--wait',
            '--pipe',
            '--expand-environment=no',
            '--setenv=LANG=',
            '--setenv=PATH',
        ):
            with self.subTest(token=token):
                self.assertIn(token, text)
        self.assertNotIn('LC_ALL', text)

    def test_shim_covers_every_ui_type_and_commons_member(self):
        shared_qml = sorted((ROOT / 'ui').glob('*.qml'))
        sway_panel = ROOT / 'swayshell/SwayPanel.qml'
        if sway_panel.is_file():
            shared_qml.append(sway_panel)

        ui_types: set[str] = set()
        color_members: set[str] = set()
        style_members: set[str] = set()
        font_members: set[str] = set()
        spacing_members: set[str] = set()

        for path in shared_qml:
            text = _strip_line_comments(path.read_text(encoding='utf-8'))
            ui_types.update(re.findall(r'\bUi\.(\w+)', text))
            color_members.update(re.findall(r'\bColor\.(\w+)', text))
            style_members.update(re.findall(r'\bStyle\.(\w+)', text))
            font_members.update(re.findall(r'\b(?:Style\.font|fonts)\.(\w+)', text))
            spacing_members.update(re.findall(r'\bStyle\.spacing\.(\w+)', text))

        shim_ui_types = _qmldir_types(ROOT / 'swayshell/shim/Ui/qmldir')
        self.assertTrue(ui_types)
        self.assertEqual(sorted(ui_types - shim_ui_types), [])

        color_text = (ROOT / 'swayshell/shim/Commons/Color.qml').read_text(encoding='utf-8')
        style_text = (ROOT / 'swayshell/shim/Commons/Style.qml').read_text(encoding='utf-8')
        color_declared = _declared_members(color_text)
        style_declared = _declared_members(style_text)
        font_declared = _declared_members(_qt_object_block(style_text, 'font') or style_text)
        spacing_declared = _declared_members(_qt_object_block(style_text, 'spacing') or style_text)

        self.assertTrue(color_members)
        self.assertTrue(style_members)
        self.assertTrue(font_members)
        self.assertEqual(sorted(color_members - color_declared), [])
        self.assertEqual(sorted(style_members - style_declared), [])
        self.assertEqual(sorted(font_members - font_declared), [])
        self.assertEqual(sorted(spacing_members - spacing_declared), [])

    def test_shim_uses_fixed_spacing_and_relative_font_sizes(self):
        style = (ROOT / 'swayshell/shim/Commons/Style.qml').read_text(encoding='utf-8')
        metrics = dict(re.findall(r'^\s*readonly property int (\w+): (.+)$', style, re.MULTILINE))
        for name, value in {
            'xxs': '2', 'xs': '3', 'sm': '4', 'md': '6', 'lg': '8', 'xl': '10',
            'xxl': '12', 'xxxl': '14', 'huge': '18', 'controlGap': '8',
            'controlPaddingX': '10', 'rowPaddingX': '12', 'panelGap': '14',
            'body': '12', 'caption': 'body - 1', 'title': 'body + 2',
        }.items():
            with self.subTest(metric=name):
                self.assertEqual(metrics.get(name), value)

    def test_sway_panel_uses_panel_gap_for_outer_margin(self):
        panel = (ROOT / 'swayshell/SwayPanel.qml').read_text(encoding='utf-8')
        self.assertIn('anchors.margins: Style.spacing.panelGap', panel)
        self.assertIn('implicitWidth: Style.space(380) + 2 * Style.spacing.panelGap', panel)
        self.assertIn('implicitHeight: root.targetContentHeight + 2 * Style.spacing.panelGap', panel)
        self.assertIn('Math.round(root.screen.height * 0.8) - 2 * Style.spacing.panelGap', panel)

    def test_toggle_switch_rounds_both_rectangles_only_for_positive_theme_radius(self):
        toggle_switch = ROOT / 'swayshell/shim/Ui/ToggleSwitch.qml'
        qml = _strip_line_comments(toggle_switch.read_text(encoding='utf-8'))
        radius_bindings = re.findall(r'^[ \t]*radius: (.+)$', qml, re.MULTILINE)
        self.assertEqual(radius_bindings, [
            'rounded ? height / 2 : 0',
            'root.rounded ? height / 2 : 0',
        ])
        self.assertIn('readonly property bool rounded: Style.cornerRadius > 0', qml)

    def test_backend_runner_limits_match_omarchy_watchdog(self):
        backend_qml = (ROOT / 'swayshell/state/AiTeamBackend.qml').read_text(encoding='utf-8')
        panel_qml = (ROOT / 'Panel.qml').read_text(encoding='utf-8')
        self.assertRegex(backend_qml, r'\boutputLimit\s*:\s*8388608\b')
        self.assertRegex(backend_qml, r'\btimeoutMs\s*:\s*240000\b')
        self.assertIn('RuntimeMaxSec=250', backend_qml)
        self.assertRegex(panel_qml, r'\b240000\b')

    def test_sway_panel_wires_same_signals_and_dialogs_as_omarchy_panel(self):
        signal_re = re.compile(
            r'\bon(CommandRequested|ErrorDismissed|RestoreRequested|AuthorizationRequested|UninstallRequested)\b'
        )
        panel_qml = (ROOT / 'Panel.qml').read_text(encoding='utf-8')
        sway_qml = (ROOT / 'swayshell/SwayPanel.qml').read_text(encoding='utf-8')

        panel_signals = set(signal_re.findall(panel_qml))
        sway_signals = set(signal_re.findall(sway_qml))
        self.assertEqual(len(panel_signals), 5)
        self.assertEqual(sway_signals, panel_signals)

        panel_dialogs = _confirm_dialog_names(panel_qml)
        sway_dialogs = _confirm_dialog_names(sway_qml)
        self.assertEqual(len(panel_dialogs), 3)
        self.assertEqual(sway_dialogs, panel_dialogs)

    def test_backend_handles_same_reply_flags_as_omarchy_panel(self):
        panel_qml = (ROOT / 'Panel.qml').read_text(encoding='utf-8')
        backend_qml = (ROOT / 'swayshell/state/AiTeamBackend.qml').read_text(encoding='utf-8')
        for token in (
            'needsReconnect',
            'needsReconcile',
            'shellRestart',
            'launchRequested',
            '"after-update"',
            '"reconcile-selected"',
        ):
            with self.subTest(token=token):
                self.assertIn(token, panel_qml)
                self.assertIn(token, backend_qml)

    def test_widget_right_click_launches_default(self):
        widget_qml = (ROOT / 'swayshell/Widget.qml').read_text(encoding='utf-8')
        self.assertIn('Qt.RightButton', widget_qml)
        self.assertRegex(widget_qml, r'["\']launch-default["\']')

    def test_build_rejects_symlinks_in_root_and_swayshell(self):
        git = shutil.which('git') or '/usr/bin/git'
        for link_rel, target in (('link.txt', 'real.txt'), ('swayshell/link.txt', '../real.txt')):
            with self.subTest(link=link_rel), tempfile.TemporaryDirectory() as temp:
                repo = Path(temp) / 'repo'
                repo.mkdir()
                subprocess.run([git, 'init', '-q', str(repo)], check=True, capture_output=True)
                (repo / 'real.txt').write_text('ok', encoding='utf-8')
                link = repo / link_rel
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(target)
                subprocess.run([git, '-C', str(repo), 'add', '.'], check=True, capture_output=True)
                with self.assertRaises(ValueError):
                    build(repo, Path(temp) / 'out')

    def test_build_rejects_swayshell_root_collision(self):
        git = shutil.which('git') or '/usr/bin/git'
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / 'repo'
            (repo / 'swayshell').mkdir(parents=True)
            subprocess.run([git, 'init', '-q', str(repo)], check=True, capture_output=True)
            (repo / 'dup.txt').write_text('root', encoding='utf-8')
            (repo / 'swayshell' / 'dup.txt').write_text('swayshell', encoding='utf-8')
            subprocess.run([git, '-C', str(repo), 'add', 'dup.txt'], check=True, capture_output=True)
            out_ok = Path(temp) / 'out-ok'
            build(repo, out_ok)
            self.assertEqual((out_ok / 'dup.txt').read_text(encoding='utf-8'), 'root')
            subprocess.run([git, '-C', str(repo), 'add', 'swayshell/dup.txt'], check=True, capture_output=True)
            with self.assertRaises(FileExistsError):
                build(repo, Path(temp) / 'out-collision')
