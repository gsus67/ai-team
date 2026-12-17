import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tools.swayshell_module import rewrite_imports


ROOT = Path(__file__).resolve().parents[1]


class TeamEffortUiTests(unittest.TestCase):
    def test_direct_click_selects_row_after_reload(self):
        shell = Path(os.environ.get("OMARCHY_PATH", "/usr/share/omarchy")) / "shell"
        if not (shell / "Ui/qmldir").is_file():
            self.skipTest("Requires the Omarchy UI")
        self.run_effort_fixture(shell)

    def test_swayshell_shim_emits_one_command_per_click(self):
        shell = Path(os.environ.get("SWAYSHELL_SHELL", ROOT.parent / "swayshell/shell"))
        if not (shell / "core/qmldir").is_file():
            self.skipTest("Requires SwayShell core (set SWAYSHELL_SHELL)")
        self.run_effort_fixture(shell, sway=True)

    def run_effort_fixture(self, shell, *, sway=False):
        quickshell = shutil.which("quickshell")
        if not quickshell:
            self.skipTest("Requires Quickshell")

        with tempfile.TemporaryDirectory(prefix="ai-team-effort-") as temp:
            directory = Path(temp)
            plugin = directory / "Plugin"
            if sway:
                (directory / "core").symlink_to(shell.resolve() / "core", target_is_directory=True)
                plugin.mkdir()
                (plugin / "shim").symlink_to(ROOT / "swayshell/shim", target_is_directory=True)
                for name in ("TeamPage.qml", "RoomyDropdown.qml", "WrapButtonGroup.qml", "CompactRow.qml"):
                    source = (ROOT / "ui" / name).read_text(encoding="utf-8")
                    (plugin / name).write_text(rewrite_imports(source), encoding="utf-8")
                shutil.copyfile(ROOT / "ui/I18n.js", plugin / "I18n.js")
            else:
                for name in ("Commons", "Ui"):
                    (directory / name).symlink_to(shell / name, target_is_directory=True)
                plugin.symlink_to(ROOT / "ui", target_is_directory=True)
            shutil.copyfile(ROOT / "tests/qml/tst_team_effort.qml", directory / "shell.qml")
            env = {**os.environ, "HOME": temp, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "", "QT_QUICK_CONTROLS_STYLE": "Basic",
                   "QML_DISABLE_DISK_CACHE": "1", "TEAM_EFFORT_SWAY": str(int(sway))}
            for name in ("CACHE", "CONFIG", "DATA", "STATE", "RUNTIME"):
                folder = directory / name.lower()
                folder.mkdir(mode=0o700)
                env[f"XDG_{name}_{'DIR' if name == 'RUNTIME' else 'HOME'}"] = str(folder)
            # The executable comes from PATH and the config is our own fixture.
            result = subprocess.run([quickshell, "--no-color", "-p", temp], env=env,  # noqa: S603
                                    capture_output=True, text=True, timeout=15)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("TEAM_EFFORT_PASS", output)
