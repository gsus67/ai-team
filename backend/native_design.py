"""Reviewed design skills, downloaded from their official repositories at pinned commits."""

from collections.abc import Sequence
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import NamedTuple

from i18n import tr
import native_plugins
import native_skills
import shared_memory


class Skill(NamedTuple):
    name: str
    repo: str
    commit: str
    license: str
    purpose: str
    paths: dict[str, str]  # 'claude'|'codex'|'pi' -> folder inside the download
    files: tuple[str, ...] = ()  # single files of the repository
    wrapped: bool = False  # our own SKILL.md, with `files` copied beside it


def _same(path: str) -> dict[str, str]:
    return dict.fromkeys(('claude', 'codex', 'pi'), path)


SKILLS: tuple[Skill, ...] = (
    Skill('frontend-design', 'anthropics/skills', '719bc4d770751e89b8937629f83a2f87bcdef070', 'Apache-2.0',
          tr('Guía para crear interfaces con un diseño cuidado y propio.'), _same('skills/frontend-design')),
    Skill('impeccable', 'pbakaus/impeccable', '98b3a9d307d5e2477bac5fba66b557c8728bf3ad', 'Apache-2.0',
          tr('Órdenes para revisar y pulir el diseño de una interfaz.'),
          {'claude': '.claude/skills/impeccable', 'codex': '.agents/skills/impeccable',
           'pi': '.pi/skills/impeccable'}, ('LICENSE', 'NOTICE.md')),
    Skill('web-interface-guidelines', 'vercel-labs/web-interface-guidelines',
          '434b7f91364665f2f733b310ec54809bf8f37937', 'MIT',
          tr('Reglas para revisar la accesibilidad y el uso de una web.'),
          _same('web-interface-guidelines'), ('command.md', 'LICENSE'), True),
)
BASE = 'https://github.com/'
PROTOCOLS = 'https'
# The only variables of the session that git receives: no GIT_*, askpass or XDG configuration.
PASSTHROUGH = ('PATH', 'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy', 'HTTP_PROXY', 'HTTPS_PROXY',
               'ALL_PROXY', 'NO_PROXY', 'SSL_CERT_FILE', 'SSL_CERT_DIR')


def root() -> Path:
    return shared_memory.data_root() / 'tools/design-skills'


def source(skill: Skill, agent: str) -> Path:
    return root() / skill.name / skill.commit / skill.paths[agent]


def downloaded(skill: Skill) -> bool:
    # The folder only appears by a final rename, so its presence means a complete download.
    folder = root() / skill.name / skill.commit
    return folder.is_dir() and not folder.is_symlink()


def git(*arguments: str, cwd: Path) -> bytes:
    """Run git without the user's configuration; `cwd`'s parent is a temporary HOME."""
    environment = {key: os.environ[key] for key in PASSTHROUGH if key in os.environ}
    environment.update(HOME=str(cwd.parent), LC_ALL='C', GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                       GIT_TERMINAL_PROMPT='0', GIT_ALLOW_PROTOCOL=PROTOCOLS)
    try:
        result = subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *arguments], cwd=cwd,
                                env=environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    except FileNotFoundError as error:
        raise native_plugins.PluginError(tr('Falta git para descargar las skills de diseño.')) from error
    except subprocess.TimeoutExpired as error:
        raise _failed() from error
    if result.returncode:
        raise _failed()
    return result.stdout


def _failed() -> native_plugins.PluginError:
    return native_plugins.PluginError(tr('No se pudo descargar una skill de diseño; comprueba la red y reintenta.'))


def _rejected() -> native_plugins.PluginError:
    return native_plugins.PluginError(tr('Una skill de diseño trae contenido no admitido; no se copia.'))


def checked_tree(listing: bytes, wanted: Sequence[str]) -> list[tuple[str, bool]]:
    """Parse `git ls-tree -r -z`: only plain files inside `wanted`, each of them present."""
    entries = []
    for row in filter(None, listing.split(b'\0')):
        meta, _, raw = row.partition(b'\t')
        try:
            path = raw.decode()
        except UnicodeDecodeError as error:
            raise _rejected() from error
        if (meta.split(b' ')[0] not in (b'100644', b'100755') or not path.isprintable()
                or any(part in ('', '.', '..', '.git') for part in path.split('/'))
                or not any(path == item or path.startswith(item + '/') for item in wanted)):
            raise _rejected()
        entries.append((path, meta.startswith(b'100755')))
    if not all(any(path == item or path.startswith(item + '/') for path, _ in entries) for item in wanted):
        raise _rejected()
    return entries


def wrapper() -> str:
    return ('---\nname: web-interface-guidelines\n'
            'description: Úsala al revisar la accesibilidad y el uso de una interfaz web: foco, teclado, '
            'formularios, animación, texto, rendimiento y estados.\n---\n\n'
            'Lee `command.md`, en la misma carpeta que esta skill, y revisa con sus reglas los archivos de '
            'interfaz que te indiquen; si no te indican ninguno, pregunta cuáles.\n'
            'Usa solo esa copia, fijada y revisada: no descargues la versión en línea de las reglas.\n')


def _folders(path: Path) -> None:
    """Create `path` and its missing parents as 0700, whatever the umask is."""
    if not path.is_dir():
        _folders(path.parent)
        path.mkdir(mode=0o700)
        path.chmod(0o700)


def _copy(origin: Path, destination: Path, executable: bool) -> None:
    if origin.is_symlink() or not origin.is_file():
        raise _rejected()
    content = origin.read_bytes()
    if origin.name == 'SKILL.md':
        _reject_hooks(content)
    _folders(destination.parent)
    mode = 0o700 if executable else 0o600
    with os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), 'wb') as output:
        os.fchmod(output.fileno(), mode)
        output.write(content)


def _reject_hooks(content: bytes) -> None:
    lines = content.decode('utf-8-sig', 'replace').splitlines()
    if not lines or lines[0].rstrip() != '---':
        return
    for line in lines[1:]:
        if line.rstrip() == '---':
            return
        if re.match(r'["\']?hooks["\']?\s*:', line):
            raise native_plugins.PluginError(tr('Una skill de diseño declara hooks; no se copia.'))


def _fetch(skill: Skill) -> None:
    final = root() / skill.name / skill.commit
    _folders(final.parent)
    # Same file system as the destination, so the last step is one rename and a cut leaves nothing.
    with tempfile.TemporaryDirectory(dir=root()) as temporary:
        repository, output = Path(temporary) / 'repository', Path(temporary) / 'output'
        repository.mkdir(mode=0o700)
        _folders(output)
        wanted = list(dict.fromkeys(skill.files if skill.wrapped else (*skill.paths.values(), *skill.files)))
        git('init', '-q', cwd=repository)
        git('remote', 'add', 'origin', BASE + skill.repo, cwd=repository)
        git('sparse-checkout', 'set', '--no-cone', *('/' + path for path in wanted), cwd=repository)
        git('fetch', '--quiet', '--depth', '1', '--filter=blob:none', '--no-tags', '--no-recurse-submodules',
            '--no-auto-maintenance', 'origin', skill.commit, cwd=repository)
        entries = checked_tree(git('ls-tree', '-r', '-z', skill.commit, '--', *wanted, cwd=repository), wanted)
        git('checkout', '--quiet', '--detach', skill.commit, cwd=repository)
        if git('rev-parse', 'HEAD', cwd=repository).decode().strip() != skill.commit:
            raise native_plugins.PluginError(tr('La descarga no coincide con la versión fijada.'))
        target = output
        if skill.wrapped:
            target = output / skill.paths['claude']
            _folders(target)
            native_skills.publish(target, wrapper())
        for path, executable in entries:
            if not {'hooks', 'hooks.json'} & set(path.split('/')):
                _copy(repository / path, target / path, executable)
        os.rename(output, final)


def download() -> None:
    """Fetch the pinned skills that are missing. The only function here that uses the network."""
    for skill in SKILLS:
        if downloaded(skill):
            continue
        try:
            _fetch(skill)
        except OSError as error:
            raise native_plugins.PluginError(tr('No se pudo guardar una skill de diseño.')) from error
