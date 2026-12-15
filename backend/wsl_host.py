"""Detección de WSL2 (solo lectura): no instala, no toca Windows ni `.wslconfig`.

Nunca declara la compatibilidad: `verified` es siempre falso hasta una prueba real.
"""
import i18n
from i18n import tr

from collections.abc import Callable, Iterable, Mapping
import os
from pathlib import Path
import re
import shutil

OSRELEASE = Path('/proc/sys/kernel/osrelease')
SYSTEMD = Path('/run/systemd/system')
WINDOWS_DRIVE = re.compile(r'^/mnt/[a-z](/|$)')
LOCAL_URL = re.compile(r'http://127\.0\.0\.1:[0-9]{1,5}/')


def _is_wsl(environ, release):
    return 'microsoft' in release.lower() or bool(environ.get('WSL_DISTRO_NAME') or environ.get('WSL_INTEROP'))


def _read(path):
    try:
        return Path(path).read_text(errors='replace').strip()
    except OSError:
        return ''


def _state_paths(environ):
    home = Path(environ.get('HOME') or Path.home())
    return [home, *(Path(environ[name]) for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME') if environ.get(name))]


def browser_tool(which=shutil.which, *, wsl=False):
    for name in (('wslview', 'cmd.exe', 'xdg-open') if wsl else ('xdg-open',)):
        if which(name):
            return name
    return ''


def browser_command(address, *, which=shutil.which, wsl=False):
    """Argv para abrir una dirección de loopback; en WSL usa el navegador de Windows. None si no hay opción."""
    if not LOCAL_URL.fullmatch(address):
        return None
    name = browser_tool(which, wsl=wsl)
    path = which(name) if name else None
    if not path:
        return None
    return [path, '/c', 'start', '', address] if name == 'cmd.exe' else [path, address]


def detect(environ: Mapping[str, str] = os.environ, *, osrelease: Path = OSRELEASE, systemd: Path = SYSTEMD,
           which: Callable[[str], str | None] = shutil.which, paths: Iterable[Path] | None = None) -> dict:
    release = _read(osrelease)
    info = {'wsl': _is_wsl(environ, release), 'version': '', 'verified': False, 'systemd': False, 'dbus': False,
            'keyring': False, 'browser': '', 'dataOnWindowsDrive': False, 'issues': [], 'detail': ''}
    if not info['wsl']:
        return info
    info['version'] = '2' if 'wsl2' in release.lower() or 'microsoft-standard' in release.lower() else '1' if 'microsoft' in release.lower() else ''
    runtime = environ.get('XDG_RUNTIME_DIR', '')
    info['systemd'] = Path(systemd).is_dir()
    info['dbus'] = bool(environ.get('DBUS_SESSION_BUS_ADDRESS')) or bool(runtime and (Path(runtime) / 'bus').exists())
    info['keyring'] = any(which(name) for name in ('secret-tool', 'gnome-keyring-daemon'))
    info['browser'] = browser_tool(which, wsl=True)
    checked = _state_paths(environ) if paths is None else list(paths)
    info['dataOnWindowsDrive'] = any(WINDOWS_DRIVE.match(os.path.abspath(path)) for path in checked)
    issues = info['issues']
    if not info['systemd']:
        issues.append(tr('systemd no está activo: sin él no hay copias programadas (activa systemd en /etc/wsl.conf).'))
    if not info['dbus']:
        issues.append(tr('Sin D-Bus de sesión: el llavero del sistema no estará disponible.'))
    if not info['keyring']:
        issues.append(tr('Sin llavero (secret-tool o gnome-keyring): las credenciales dependen de cada CLI.'))
    if not info['browser']:
        issues.append(tr('Sin wslview, cmd.exe ni xdg-open: ai-team web open solo imprime la dirección.'))
    if info['dataOnWindowsDrive']:
        issues.append(tr('Hay datos bajo /mnt/c: son más lentos y sin permisos Unix; usa el sistema de archivos de Linux.'))
    info['detail'] = tr('WSL detectado: no verificado hasta probarlo en una instalación real (se espera WSL2).')
    return info
