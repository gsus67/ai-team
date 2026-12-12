import contextlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import safe_updates


class BrandingTests(unittest.TestCase):
    def test_readme_titles_are_ai_team(self):
        for name in ('README.md', 'README.es.md'):
            with self.subTest(name=name):
                lines = (ROOT / name).read_text(encoding='utf-8').splitlines()
                self.assertEqual(lines[0], '# AI Team')

    def test_readme_taglines_have_no_omarchy_brand(self):
        for name in ('README.md', 'README.es.md'):
            with self.subTest(name=name):
                lines = (ROOT / name).read_text(encoding='utf-8').splitlines()
                self.assertNotIn('Omarchy', lines[4])

    def test_agents_title_has_no_omarchy(self):
        lines = (ROOT / 'AGENTS.md').read_text(encoding='utf-8').splitlines()
        self.assertEqual(lines[0], '# AI Team — instrucciones de desarrollo')

    def test_update_metadata_user_agent_is_ai_team(self):
        request = None

        def fake_urlopen(sent_request, *, timeout):
            nonlocal request
            request = sent_request
            raise OSError('network unavailable')

        with patch.object(urllib.request, 'urlopen', fake_urlopen):
            with contextlib.suppress(Exception):
                safe_updates.metadata('https://example.invalid')

        self.assertIsNotNone(request)
        self.assertEqual(request.get_header('User-agent'), 'AI-Team')
