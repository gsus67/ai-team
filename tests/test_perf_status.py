import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import harness
import i18n
import local_catalog
import native_tools


class StatusSubprocessCase(unittest.TestCase):
    """`status` must not repeat the same mise queries within one call."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "bin").mkdir()
        node = root / "bin" / "node"  # a real PATH has node; without it other components ask mise for it
        node.write_text("#!/bin/sh\nexit 0\n")
        node.chmod(0o755)
        environment = patch.dict(os.environ, {"LC_ALL": "es", "HOME": str(root), "PATH": str(root / "bin"),
                                              "XDG_CONFIG_HOME": str(root / "config"),
                                              "XDG_DATA_HOME": str(root / "data")}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def test_inventory_is_queried_once(self):
        with patch.object(native_tools, "mise_inventory", return_value=({}, "")) as inventory:
            harness._status({})
        self.assertEqual(inventory.call_count, 1)

    def test_each_standalone_cli_is_detected_once(self):
        names = []
        original = native_tools.detect_tool

        def spy(name, *args, **kwargs):
            names.append(name)
            return original(name, *args, **kwargs)

        with patch.object(native_tools, "mise_inventory", return_value=({}, "")), \
                patch.object(native_tools, "detect_tool", spy):
            harness._status({})
        # claude/codex also back a second profile; the rest must not be looked up twice.
        for name in ("pi", "muse", "agy"):
            self.assertEqual(names.count(name), 1, name)

    def test_snapshot_reuses_given_inventory(self):
        with patch.object(native_tools, "mise_inventory", side_effect=AssertionError("queried again")):
            rows = local_catalog.snapshot({"schemaVersion": 1}, inventory={})
        self.assertTrue(rows)


class SavedPatternsCase(unittest.TestCase):
    def test_patterns_compile_only_when_a_message_can_match(self):
        i18n.saved_patterns.cache_clear()
        i18n._compiled.cache_clear()
        self.assertEqual(i18n.saved_message("texto sin plantilla alguna", "en"), "texto sin plantilla alguna")
        self.assertEqual(i18n._compiled.cache_info().currsize, 0)

    def test_dynamic_message_still_translates(self):
        i18n.saved_patterns.cache_clear()
        i18n._compiled.cache_clear()
        text = "El modelo Idioma no aparece en el catálogo; se usa el predeterminado Calidad."
        self.assertNotEqual(i18n.saved_message(text, "en"), text)
        self.assertLessEqual(i18n._compiled.cache_info().currsize, 5)


if __name__ == "__main__":
    unittest.main()
