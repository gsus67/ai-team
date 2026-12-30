import json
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

    def test_web_offers_to_retry_a_design_that_is_not_connected(self):
        # Runs without node; tests/web_dom_check.js clicks the button where node exists.
        source = ' '.join((ROOT / 'web/app.js').read_text().split())
        self.assertIn("component.id === 'design' && component.enabled && component.connectedCount < "
                      "component.selectedCount ? action(tr('Conectar pendientes'), 'component', "
                      "{ component: component.id, action: 'enable' }) : null", source)

    def test_docs_and_notice_say_what_ai_team_does_about_hooks_and_usage_data(self):
        spanish = ('AI Team no conecta hooks', 'los instalaría si', 'no compartir datos de uso', 'aunque')
        english = ('AI Team connects no hooks', 'would install them if', 'not to share usage data', 'even if')
        for name, pieces in (('README.es.md', spanish), ('AGENTS.md', spanish), ('README.md', english)):
            text = ' '.join((ROOT / name).read_text().split())
            for piece in pieces:
                with self.subTest(file=name, piece=piece):
                    self.assertIn(piece, text)
        table = json.loads((ROOT / 'translations/en.json').read_text())
        source = (ROOT / 'backend/harness.py').read_text()
        notice = ''.join(re.findall(r"'((?:[^'\\]|\\.)*)'", re.search(r"'notice': tr\((.*?)\)\}", source, re.S)[1]))
        for piece in spanish:
            with self.subTest(file='notice', piece=piece):
                self.assertIn(piece, notice)
        for piece in english:
            with self.subTest(file='notice en', piece=piece):
                self.assertIn(piece, table[notice])


if __name__ == '__main__':
    unittest.main()
