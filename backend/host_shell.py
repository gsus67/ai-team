"""Detect the desktop host and build its native commands."""

import sys
sys.dont_write_bytecode = True  # SwayShell revokes a module whose folder gains any file
import base64
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Literal
import zlib

from i18n import tr
import wsl_host

PLUGIN_ROOT: Path = Path(__file__).resolve().parents[1]
PLUGIN_ID = 'gsus67.ai-team'
MODULE_ID = 'ai-team'
# cmd.exe parses the whole command line: only these characters may reach it.
WSL_DISTRO = re.compile(r'[A-Za-z0-9._-]+')
CMD_SAFE_PATH = re.compile(r'[\w ./+@-]+')
CMD_LIMIT = 8000


@dataclass(frozen=True)
class Host:
    name: Literal['omarchy', 'swayshell', 'none']
    cli: str | None


def config_home(environ: Mapping[str, str]) -> Path:
    return Path(environ.get('XDG_CONFIG_HOME') or Path(environ.get('HOME') or Path.home()) / '.config')


def plugin_installed(environ: Mapping[str, str] = os.environ) -> bool:
    config = config_home(environ)
    return any(os.path.lexists(config / path)
               for path in (f'omarchy/plugins/{PLUGIN_ID}', f'swayshell/modules/{MODULE_ID}'))


def detect(plugin_root: Path = PLUGIN_ROOT, environ: Mapping[str, str] = os.environ,
           which: Callable[[str], str | None] = shutil.which) -> Host:
    config = config_home(environ)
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


def wsl_terminal_command(argv: Sequence[str], environ: Mapping[str, str],
                         which: Callable[[str], str | None]) -> list[str] | None:
    """Windows console running argv in this distro and folder; None without cmd.exe and wsl.exe.

    argv, folder and PATH travel as base64 so that neither cmd.exe nor a Linux shell (--exec) reads them.
    """
    cmd = which('cmd.exe')
    if not cmd or not which('wsl.exe'):
        return None
    distro = environ.get('WSL_DISTRO_NAME', '')
    runner = [sys.executable, str(Path(__file__).resolve())]
    if not WSL_DISTRO.fullmatch(distro):
        raise ValueError(str(tr('WSL_DISTRO_NAME falta o tiene caracteres no admitidos; no se abrió ninguna terminal.')))
    if not all(CMD_SAFE_PATH.fullmatch(path) for path in runner):
        raise ValueError(str(tr('La ruta de Python o de AI Team tiene caracteres que cmd.exe interpretaría; no se abrió ninguna terminal.')))
    data = {'argv': list(argv), 'cwd': os.getcwd(), 'path': environ.get('PATH') or os.defpath}
    payload = base64.urlsafe_b64encode(zlib.compress(json.dumps(data).encode(), 9)).decode().rstrip('=')
    # The full path keeps cmd.exe from running a wsl.exe planted in its current folder.
    command = [cmd, '/c', 'start', '', r'%SystemRoot%\System32\wsl.exe', '-d', distro, '--exec', *runner, payload]
    if len(subprocess.list2cmdline(command)) > CMD_LIMIT:
        raise ValueError(str(tr('El comando es demasiado largo para cmd.exe; no se abrió ninguna terminal.')))
    return command


def run_payload(payload: str) -> None:
    """Linux side of wsl_terminal_command: restore folder and PATH, then replace this process."""
    data = json.loads(zlib.decompress(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4))))
    os.chdir(data['cwd'])
    os.environ['PATH'] = data['path']
    os.execv(data['argv'][0], data['argv'])  # noqa: S606 -- exact argv built by native_launcher, no shell


def terminal_command(host: Host, argv: Sequence[str], *, environ: Mapping[str, str] = os.environ,
                     which: Callable[[str], str | None] = shutil.which) -> list[str] | None:
    if host.name == 'none' and wsl_host.detect(environ, which=which)['wsl']:
        return wsl_terminal_command(argv, environ, which)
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
    if host.name == 'swayshell':
        return str(Path(__file__).resolve().parent / 'sway_cwd.py')
    return which('omarchy-cmd-terminal-cwd') if host.name == 'omarchy' else None


def usage_collector(host: Host, agent: str, environ: Mapping[str, str] = os.environ,
                    which: Callable[[str], str | None] = shutil.which) -> str | None:
    if host.name == 'swayshell':
        return str(Path(__file__).resolve().parent / f'usage_collector_{agent}.py')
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


if __name__ == '__main__':
    run_payload(sys.argv[1])
