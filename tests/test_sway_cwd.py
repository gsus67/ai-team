import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import sway_cwd


def node(identifier, *children, focus=None, **extra):
    return {'id': identifier, 'nodes': list(children), 'floating_nodes': [],
            'focus': focus if focus is not None else [child['id'] for child in children], 'focused': False, **extra}


def tree(app_id='foot'):
    """Two outputs; the window used last is on the second one. A panel has the keyboard: nobody is focused."""
    other = node(10, app_id='foot', pid=100)
    used = node(20, app_id=app_id, pid=200)
    floating = node(30, app_id='foot', pid=300)
    workspace = node(3, used, focus=[20, 30])
    workspace['floating_nodes'] = [floating]
    return node(1, node(2, node(4, other)), node(5, workspace), focus=[5, 2])


class SwayCwdTests(unittest.TestCase):
    def test_follows_the_focus_lists_when_no_node_is_focused(self):
        self.assertEqual(sway_cwd.focused(tree())['pid'], 200)

    def test_follows_a_floating_window(self):
        value = tree()
        value['nodes'][1]['nodes'][0]['focus'] = [30, 20]
        self.assertEqual(sway_cwd.focused(value)['pid'], 300)

    def run_main(self, value):
        output = io.StringIO()
        done = subprocess.CompletedProcess([], 0, json.dumps(value), '')
        with patch.object(sway_cwd.subprocess, 'run', return_value=done), \
             patch.object(sway_cwd, 'shell_directory', side_effect=lambda pid: f'/work/{pid}'), \
             contextlib.redirect_stdout(output):
            return sway_cwd.main(), output.getvalue().strip()

    def test_the_plugins_own_terminals_count(self):
        self.assertEqual(self.run_main(tree('ai-team')), (0, '/work/200'))

    def test_another_window_has_no_directory(self):
        self.assertEqual(self.run_main(tree('firefox')), (1, ''))
        self.assertEqual(self.run_main(node(1)), (1, ''))


if __name__ == '__main__':
    unittest.main()
