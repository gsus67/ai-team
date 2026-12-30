import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DesignUiTests(unittest.TestCase):
    """Static wiring checks; the live behaviour is covered by tools/preview.py --smoke."""

    def test_design_page_shows_informative_rows_and_notice(self):
        source = (ROOT / 'ui/DesignPage.qml').read_text()
        row = re.search(r'CompactRow \{[^}]*objectName: "design-skill-" \+ [^}]*\}', source, re.S)
        self.assertIsNotNone(row)
        self.assertIn('switchVisible: false', row[0])
        self.assertIn('navigationEnabled: false', row[0])
        for wanted in ('modelData.purpose', 'modelData.license', 'modelData.repo', 'modelData.commit',
                       'objectName: "design-notice"', 'root.info.notice'):
            self.assertIn(wanted, source)
        self.assertEqual(source.count('Text {'), source.count('textFormat: Text.PlainText'))

    def test_home_row_and_page_are_wired_to_design(self):
        content = (ROOT / 'ui/HarnessContent.qml').read_text()
        self.assertIn('root.page === "design" ? "design"', content)
        self.assertIn('design: "󰏘"', content)
        self.assertIn('design: root.tr("Diseño")', content)
        self.assertIn('modelData.id === "design" ? ["design-all", action]', content)
        page = re.search(r'DesignPage \{.*?\n      \}', content, re.S)
        self.assertIsNotNone(page)
        self.assertIn('objectName: "design-page"', page[0])
        self.assertIn('visible: root.page === "design"', page[0])
        self.assertIn('info: root.snapshot.design', page[0])


if __name__ == '__main__':
    unittest.main()
