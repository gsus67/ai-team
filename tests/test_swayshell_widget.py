"""The SwayShell widget and backend, loaded in Quickshell with stand-ins for the shell's own types."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOST_CORE = Path(os.environ.get('SWAYSHELL_SOURCE') or Path.home() / '.local/share/swayshell-src') / 'shell/core'

# Stands for systemd-run: the first status says a usage writer is at work; each answer counts up.
FAKE_SYSTEMD_RUN = '''#!/bin/sh
echo call >> "$0.log"
n=$(wc -l < "$0.log")
refreshing=false
[ "$n" -eq 1 ] && refreshing=true
printf '{"ok":true,"usageRefreshing":%s,"data":{"usage":[%d],"translations":{},' "$refreshing" "$n"
printf '"memory":{"backupSettings":{"destination":"","hours":24,"keep":7,"enabled":false}},'
printf '"context":{"settings":{},"resolved":{}}}}'
'''

CORE = {
    'BarModule.qml': '''import QtQuick

Item {
  property string icon: ""
  property string tooltip: ""
  property bool hasPanel: false
  signal togglePanel()
}
''',
    # Like the host's runner: nothing is probed until check() or the first run() asks.
    'LocalRunner.qml': '''import QtQuick

Item {
  id: runner
  property string executable: ""
  property int outputLimit: 0
  property int timeoutMs: 0
  property bool checked: false
  property bool exists: false
  property bool busy: false
  property var pendingArgs: null
  signal finished(int code, string data)
  signal probeEnded()
  function check(): void {
    if (!checked && !probe.running) probe.start()
  }
  function run(args): bool {
    if ((checked && !exists) || busy) return false
    if (checked) launch(args)
    else {
      pendingArgs = args
      check()
    }
    return true
  }
  function launch(args): void {
    RunLog.calls.push({ runner: runner, args: args })
  }
  function probed(): void {
    const args = pendingArgs
    pendingArgs = null
    if (args === null) return
    if (exists) launch(args)
    else finished(-1, "")
  }
  Timer {
    id: probe
    interval: 5
    onTriggered: {
      RunLog.probes += 1
      if (RunLog.lapses > 0) {
        RunLog.lapses -= 1
        runner.probed()
        runner.probeEnded()
        return
      }
      runner.exists = true
      runner.checked = true
      runner.probed()
    }
  }
}
''',
    'RunLog.qml': '''pragma Singleton
import QtQuick

QtObject {
  property var calls: []
  property int probes: 0
  property int lapses: 0 // probes left to end without an answer
}
''',
}


def run_quickshell(test, directory):
    """Loads directory/shell.qml offscreen with its own home; the QML prints WIDGET_PASS."""
    quickshell = shutil.which('quickshell')
    if not quickshell:
        test.skipTest('Requires Quickshell')
    environment = {**os.environ, 'HOME': str(directory), 'QT_QPA_PLATFORM': 'offscreen',
                   'QT_QPA_PLATFORMTHEME': '', 'QML_DISABLE_DISK_CACHE': '1'}
    for name in ('CACHE', 'CONFIG', 'DATA', 'STATE', 'RUNTIME'):
        folder = directory / name.lower()
        folder.mkdir(mode=0o700)
        environment[f'XDG_{name}_{"DIR" if name == "RUNTIME" else "HOME"}'] = str(folder)
    # The executable comes from PATH and the config is our own fixture.
    result = subprocess.run([quickshell, '--no-color', '-p', str(directory)], env=environment,  # noqa: S603
                            capture_output=True, text=True, timeout=30, check=False)
    test.assertIn('WIDGET_PASS', result.stdout + result.stderr)


class SwayshellWidgetTests(unittest.TestCase):
    def test_probing_failed_launches_and_the_delayed_usage_status(self):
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
            run_quickshell(self, directory)

    def test_built_module_with_the_host_runner(self):
        if not (HOST_CORE / 'LocalRunner.qml').is_file():
            self.skipTest('Requires the SwayShell sources')
        with tempfile.TemporaryDirectory(prefix='ai-team-host-') as temporary:
            directory = Path(temporary)
            shutil.copytree(HOST_CORE, directory / 'core')
            module = directory / 'Module'
            subprocess.run([sys.executable, '-B', str(ROOT / 'tools/swayshell_module.py'),  # noqa: S603
                            'build', '--out', str(module)], capture_output=True, check=True)
            fake = directory / 'systemd-run'
            fake.write_text(FAKE_SYSTEMD_RUN, encoding='utf-8')
            fake.chmod(0o700)
            backend = module / 'state/AiTeamBackend.qml'
            source = backend.read_text(encoding='utf-8')
            self.assertIn('"/usr/bin/systemd-run"', source)
            backend.write_text(source.replace('"/usr/bin/systemd-run"', f'"{fake}"'), encoding='utf-8')
            shutil.copyfile(ROOT / 'tests/qml/tst_swayshell_host.qml', directory / 'shell.qml')
            run_quickshell(self, directory)


if __name__ == '__main__':
    unittest.main()
