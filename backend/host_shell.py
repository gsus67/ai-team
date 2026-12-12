"""Detect the desktop host and build its native commands."""

from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
from typing import Literal

PLUGIN_ROOT: Path = Path(__file__).resolve().parents[1]
PLUGIN_ID = 'gsus67.ai-team'
MODULE_ID = 'ai-team'


@dataclass(frozen=True)
class Host:
    name: Literal['omarchy', 'swayshell', 'none']
    cli: str | None


def detect(plugin_root: Path = PLUGIN_ROOT, environ: Mapping[str, str] = os.environ,
           which: Callable[[str], str | None] = shutil.which) -> Host:
    config = Path(environ.get('XDG_CONFIG_HOME') or Path(environ.get('HOME') or Path.home()) / '.config')
    root = plugin_root.resolve()
    if root.is_relative_to((config / 'omarchy/plugins').resolve()):
        cli = which('omarchy')
        return Host('omarchy', os.path.abspath(cli) if cli else None)

    swayshell = config / 'swayshell'
    installed_on_swayshell = root.is_relative_to((swayshell / 'modules').resolve())
    if not installed_on_swayshell:
        cli = which('omarchy')
        if cli:
            return Host('omarchy', os.path.abspath(cli))

    cli = which('swayshellctl')
    if not cli:
        candidate = swayshell / 'app/bin/swayshellctl'
        if candidate.is_file() and os.access(candidate, os.X_OK):
            cli = str(candidate)
    if cli or installed_on_swayshell:
        return Host('swayshell', os.path.abspath(cli) if cli else None)
    return Host('none', None)


def shell_version(host: Host, run: Callable = subprocess.run) -> str:
    if host.name != 'omarchy' or not host.cli:
        return ''
    try:
        result = run([host.cli, 'version'], capture_output=True, text=True, timeout=3)
        return result.stdout.strip() if result.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


def plugin_update_command(host: Host) -> list[str] | None:
    if host.cli:
        if host.name == 'omarchy':
            return [host.cli, 'plugin', 'update', PLUGIN_ID]
        if host.name == 'swayshell':
            return [host.cli, 'module', 'update', MODULE_ID, '--yes']
    return None


def terminal_command(host: Host, argv: Sequence[str]) -> list[str] | None:
    if host.name == 'omarchy' and host.cli:
        return [host.cli, 'launch', 'terminal', *argv]
    if host.name == 'swayshell':
        # A separate unit lets the terminal outlive the backend's transient unit.
        return ['/usr/bin/systemd-run', '--user', '--collect', '--quiet', '-p', 'Type=exec',
                '--expand-environment=no', '--setenv=WAYLAND_DISPLAY', '--setenv=SWAYSOCK',
                '--setenv=DISPLAY', '--setenv=XAUTHORITY', '--setenv=XDG_CURRENT_DESKTOP',
                '--', '/usr/bin/foot', '-a', MODULE_ID, '--', *argv]
    return None


def terminal_cwd_tool(host: Host, which: Callable[[str], str | None] = shutil.which) -> str | None:
    return which('omarchy-cmd-terminal-cwd') if host.name == 'omarchy' else None


def usage_collector(host: Host, agent: str, environ: Mapping[str, str] = os.environ,
                    which: Callable[[str], str | None] = shutil.which) -> str | None:
    if host.name != 'omarchy':
        return None
    command = f'omarchy-agent-usage-{agent}'
    tool = which(command)
    if tool:
        return tool
    fallback = Path(environ.get('OMARCHY_PATH') or '/usr/share/omarchy') / 'bin' / command
    return str(fallback) if fallback.is_file() else None


def prepare_environment(host: Host, environ: MutableMapping[str, str], home: Path) -> None:
    if host.name == 'swayshell':
        local_bin = str(home / '.local/bin')
        path = environ.get('PATH') or os.defpath
        entries = [entry for entry in path.split(os.pathsep) if entry]
        if local_bin not in entries:
            entries.append(local_bin)
        environ['PATH'] = os.pathsep.join(entries)
