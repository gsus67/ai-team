"""Print the working directory of the shell in the focused Sway terminal."""

import json
import os
import subprocess
from pathlib import Path

# 'ai-team' is the app_id of the terminals this plugin opens (host_shell.terminal_command).
TERMINALS = ('foot', 'footclient', 'kitty', 'Alacritty', 'com.mitchellh.ghostty', 'org.wezfurlong.wezterm', 'ai-team')


def focused(tree):
    """The window that has, or last had, the focus.

    While a panel holds the keyboard no node says ``focused``, so the path is taken from each node's
    ``focus`` list (child ids, most recently focused first), starting at the root.
    """
    node = tree
    while node.get('focus'):
        children = {child.get('id'): child for child in [*node.get('nodes', []), *node.get('floating_nodes', [])]}
        child = children.get(node['focus'][0])
        if child is None:
            break
        node = child
    return node


def shell_directory(pid, proc=Path('/proc')):
    children = (proc / str(pid) / 'task' / str(pid) / 'children').read_text().split()
    if not children:
        return None
    return os.readlink(proc / children[0] / 'cwd')


def main():
    tree = subprocess.run(['/usr/bin/swaymsg', '-r', '-t', 'get_tree'], capture_output=True, text=True,  # noqa: S603
                          timeout=2, check=True)
    window = focused(json.loads(tree.stdout))
    if window.get('app_id') in TERMINALS and isinstance(window.get('pid'), int):
        directory = shell_directory(window['pid'])
        if directory:
            print(directory)
            return 0
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
