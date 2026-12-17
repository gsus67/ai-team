from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


def qml_sources(root: Path = ROOT) -> list[Path]:
    swayshell = root / 'swayshell'
    extra = sorted(swayshell.rglob('*.qml')) if swayshell.is_dir() else []
    return sorted(root.glob('*.qml')) + sorted((root / 'ui').glob('*.qml')) + extra


class QmlThemeTests(unittest.TestCase):
    def test_qml_has_no_literal_colors(self):
        pattern = re.compile(r'#[0-9a-fA-F]{3,8}\b|Qt\.rgba?\(|Qt\.hsla?\(|color:\s*"(?!transparent")')
        offenders = [f'{path.relative_to(ROOT)}:{number}' for path in qml_sources(ROOT)
                     for number, line in enumerate(path.read_text().splitlines(), 1)
                     if pattern.search(line)]
        self.assertEqual(offenders, [])

    def test_qml_has_no_literal_font_sizes(self):
        pattern = re.compile(r'pixelSize:\s*\d')
        offenders = [f'{path.relative_to(ROOT)}:{number}' for path in qml_sources(ROOT)
                     for number, line in enumerate(path.read_text().splitlines(), 1)
                     if pattern.search(line)]
        self.assertEqual(offenders, [])
