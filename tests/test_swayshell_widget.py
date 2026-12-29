"""The SwayShell widget and backend, loaded in Quickshell with stand-ins for the shell's own types."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

CORE = {
    'BarModule.qml': '''import QtQuick

Item {
  property string icon: ""
  property string tooltip: ""
  property bool hasPanel: false
  signal togglePanel()
}
''',
    'LocalRunner.qml': '''import QtQuick

Item {
  property string executable: ""
  property int outputLimit: 0
  property int timeoutMs: 0
  property bool checked: true
  property bool exists: true
  property bool busy: false
  signal finished(int code, string data)
  function run(args): bool {
    RunLog.calls.push({ runner: this, args: args })
    return true
  }
}
''',
    'RunLog.qml': '''pragma Singleton
import QtQuick

QtObject {
  property var calls: []
}
''',
}


class SwayshellWidgetTests(unittest.TestCase):
    def test_failed_launches_and_the_delayed_usage_status(self):
        quickshell = shutil.which('quickshell')
        if not quickshell:
            self.skipTest('Requires Quickshell')
        with tempfile.TemporaryDirectory(prefix='ai-team-widget-') as temporary:
            directory = Path(temporary)
            (directory / 'core').mkdir()
            for name, source in CORE.items():
                (directory / 'core' / name).write_text(source, encoding='utf-8')
            module = directory / 'Module'
            shutil.copytree(ROOT / 'swayshell/state', module / 'state')
            shutil.copyfile(ROOT / 'swayshell/Widget.qml', module / 'Widget.qml')
            shutil.copyfile(ROOT / 'ui/I18n.js', module / 'I18n.js')
            shutil.copyfile(ROOT / 'tests/qml/tst_swayshell_widget.qml', directory / 'shell.qml')
            environment = {**os.environ, 'HOME': temporary, 'QT_QPA_PLATFORM': 'offscreen',
                           'QT_QPA_PLATFORMTHEME': '', 'QML_DISABLE_DISK_CACHE': '1'}
            for name in ('CACHE', 'CONFIG', 'DATA', 'STATE', 'RUNTIME'):
                folder = directory / name.lower()
                folder.mkdir(mode=0o700)
                environment[f'XDG_{name}_{"DIR" if name == "RUNTIME" else "HOME"}'] = str(folder)
            # The executable comes from PATH and the config is our own fixture.
            result = subprocess.run([quickshell, '--no-color', '-p', temporary], env=environment,  # noqa: S603
                                    capture_output=True, text=True, timeout=30, check=False)
            output = result.stdout + result.stderr
            self.assertIn('WIDGET_PASS', output)


if __name__ == '__main__':
    unittest.main()
