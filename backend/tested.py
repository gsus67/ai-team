#!/usr/bin/env python3
"""Optional role «tested»: N Claude haiku agents try the app in isolation and report; never on by default.

Each agent runs through context_run.py (role ``tested``, so context policy and token ledger apply) with its own
focus, a temporary HOME/XDG and synthetic data. Test commands (server and client together) go through one
bwrap sandbox without network when bwrap exists; otherwise the report says «cooperativo»: only instructed.
"""

import sys
sys.dont_write_bytecode = True  # SwayShell revokes a module whose folder gains any file
import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import context_policy
import team
import usage_guard
from i18n import tr

MODEL, EFFORT = 'haiku', 'medium'
GRACE, HIDDEN = 2, ('/mnt', '/srv', '/root')  # seconds between SIGTERM and SIGKILL; host dirs never exposed
SAFE_PATH, SAFE_LANG, TIMEOUT = '/usr/local/bin:/usr/bin:/bin', 'C.UTF-8', 1800
DEFAULT, CONFIRM_ABOVE, MAXIMUM, BATCH = 2, 5, 50, 5
FIELDS = ('status', 'references', 'tests', 'error', 'pending')
LIVE, STOP = set(), False  # pids of agents alive (each in its own session); plain bool: set by a signal handler, so no locks
XDG = ('XDG_STATE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME')


class TestedError(Exception):
    __test__ = False


def focus(index):
    """Distinct focus for agent ``index`` (0..49): 10 areas x 5 angles."""
    areas = ('instalación y activación', 'memoria y exportación', 'respaldos y restauración', 'panel y ajustes',
             'equipo y papeles', 'contexto y consumo', 'interfaz web local', 'idioma y traducciones',
             'actualizaciones', 'entradas inválidas y errores')
    angles = ('camino feliz', 'datos vacíos', 'datos enormes o raros', 'repetir y cancelar', 'permisos y rutas')
    return f'{areas[index % len(areas)]}, {angles[index // len(areas) % len(angles)]}'


def prompt(area, script):
    return (f'Eres un probador. Foco: {area}. Prueba esta app en tu foco, datos sintéticos. '
            f"Cada comando, también arrancar un servidor, va como {script} bash -c '...' "
            '(servidor y cliente en una invocación). Solo loopback, sin credenciales, sin tocar ~/.claude, ~/.codex* ni ~/.pi, '
            'sin editar. Actúa como usuario del producto: no leas el código; usa README, `--help` y la app (botones, '
            'rutas, errores). Informe de cinco campos (status, references, tests, error, '
            'pending); en references, pantalla, ruta o comando, no archivo:línea.')


def enabled(config):
    return config.get('testedEnabled') is True


def isolation():
    return 'bwrap' if shutil.which('bwrap') else 'cooperativo'


def prefix(mode, cwd, home):
    """Prefix for test commands: no network, clean env, throwaway HOME/XDG, only ``cwd`` visible (read-only) under /home."""
    variables = {'PATH': SAFE_PATH, 'LANG': SAFE_LANG, 'HOME': str(home),
                 **{name: str(Path(home) / name.lower()) for name in XDG}}
    if mode == 'bwrap':
        return ['bwrap', '--unshare-all', '--die-with-parent', '--clearenv', '--ro-bind', '/', '/',
                '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/var/tmp', '--tmpfs', '/home',  # noqa: S108 - mount points inside the sandbox
                *(arg for path in HIDDEN if os.path.isdir(path) for arg in ('--tmpfs', path)),
                '--ro-bind', str(cwd), str(cwd), '--dev', '/dev', '--proc', '/proc', '--dir', str(home),
                *(arg for name in XDG for arg in ('--dir', variables[name])),
                *(arg for pair in variables.items() for arg in ('--setenv', *pair))]
    return ['env', '-i', *(f'{name}={value}' for name, value in variables.items())]


def write_script(directory, prefix_argv):
    """Private (0700) launcher ``<script> bash -c '...'``: runs the command behind the isolation prefix."""
    path = Path(directory) / 'run-test'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(descriptor, 'w') as handle:
        handle.write(f'#!/bin/sh\nexec {shlex.join(prefix_argv)} "$@"\n')
    return path


def permissions(script):
    """Native flags: restricted (no user/project/local settings, no MCP), four tools, Bash only through ``script``."""
    return ['--restricted', '--tools', 'Bash,Read,Glob,Grep', '--strict-mcp-config', '--permission-mode', 'manual',
            '--allowedTools', f'Bash({script}:*)', 'Read', 'Glob', 'Grep', '--disallowedTools', 'Edit', 'Write', 'NotebookEdit']


def command(cwd, task, script, settings=None):
    # env -u: an inherited CLAUDE_CONFIG_DIR must not redirect the agent to another profile.
    return ['env', '-u', 'CLAUDE_CONFIG_DIR', '/usr/bin/python3', str(Path(__file__).with_name('context_run.py').resolve()),
            *(['--settings', str(settings)] if settings else []), '--agent', 'claude', '--role', team.TESTED, '--cwd', str(cwd),
            '--', 'claude', '-p', task, '--model', MODEL, '--effort', EFFORT, *permissions(script)]


def descendants(*roots):
    """PIDs below any of ``roots`` (any session), from the parent links in /proc/*/stat."""
    parents = {}
    for entry in Path('/proc').iterdir():
        if entry.name.isdigit():
            try:
                parents[int(entry.name)] = int(entry.joinpath('stat').read_text().rsplit(')', 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
    found, todo = [], list(roots)
    while todo:
        parent = todo.pop()
        children = [pid for pid, ppid in parents.items() if ppid == parent and pid not in found]
        found += children
        todo += children
    return found


def alive(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] != 'Z'
    except (OSError, IndexError):
        return False


def terminate(root, known=()):
    """SIGTERM the group, every descendant (even after setsid) of the root and of the ``known`` pids, wait ``GRACE`` s, then SIGKILL the rest.

    Residual limit: with no subreaper, an orphan reparented to init between two polls (<1 s) before ever being seen
    is not tracked, so it can survive; ``known`` (the transitive closure of what was seen) is what is guaranteed.
    """
    victims = {root, *known}
    victims |= set(descendants(*victims))
    for number in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(root, number)
        except OSError:
            pass
        for pid in victims:
            try:
                os.kill(pid, number)
            except OSError:
                pass
        if number == signal.SIGTERM:
            deadline = time.monotonic() + GRACE
            while any(alive(pid) for pid in victims) and time.monotonic() < deadline:
                time.sleep(0.05)
                victims |= set(descendants(*victims))  # also those born (or setsid-ed) while the group was dying
            victims |= set(descendants(*victims))


def spawn_group(command, *, timeout, **kwargs):
    """subprocess.run in its own session; on timeout the group and all descendants are terminated, not only the child."""
    kwargs.pop('check', None)
    kwargs.pop('capture_output', None)
    with subprocess.Popen(command, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs) as process:
        LIVE.add(process.pid)
        seen, deadline = set(), time.monotonic() + timeout
        try:
            while True:  # short waits: a signal is noticed within a second, even while an orphan holds the pipes
                if STOP:
                    terminate(process.pid, seen)
                    out, err = process.communicate(timeout=GRACE)
                    break
                seen = {pid for pid in seen if alive(pid)}
                seen |= set(descendants(process.pid, *seen))  # kept for when they are reparented
                left = deadline - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    out, err = process.communicate(timeout=min(1, left))
                    break
                except subprocess.TimeoutExpired:
                    pass
        except subprocess.TimeoutExpired:
            terminate(process.pid, seen)
            try:
                process.communicate(timeout=GRACE)
            except subprocess.TimeoutExpired:
                pass  # a survivor holds the pipes: leaving the ``with`` closes them
            raise
        finally:
            LIVE.discard(process.pid)
        return subprocess.CompletedProcess(command, process.returncode, out, err)


def dangerous(cwd):
    """True when ``cwd`` is /, HOME or one of its ancestors (the sandbox would expose or hide the whole account)."""
    home = Path(os.environ.get('HOME') or Path.home()).resolve()
    path = Path(cwd).resolve()
    return path == Path(path.anchor) or path == home or path in home.parents


def one(index, mode, cwd, spawn, settings):
    with tempfile.TemporaryDirectory(prefix='ai-team-tested-') as temporary:
        home = Path('/home/tester') if mode == 'bwrap' else Path(temporary)
        for name in XDG if mode != 'bwrap' else ():  # under bwrap the sandbox's own tmpfs holds HOME
            (Path(temporary) / name.lower()).mkdir()
        area = focus(index)
        try:
            script = write_script(temporary, prefix(mode, cwd, home))
            done = spawn(command(cwd, prompt(area, script), script, settings), stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=TIMEOUT, check=False, cwd=cwd)
            report = json.loads(done.stdout.strip().splitlines()[-1])
            if set(report) != set(FIELDS) or any(not isinstance(value, str) for value in report.values()):
                raise ValueError
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            report = dict(zip(FIELDS, ('failed', '', '', str(tr('El agente de pruebas no entregó el informe de cinco campos.')), '')))
        return {**report, 'references': report['references'] or area}


def merge(values):
    """Lines of every report, one per normalized text (case, spaces and final punctuation ignored)."""
    seen = {}
    for value in values:
        for line in value.splitlines():
            seen.setdefault(re.sub(r'\s+', ' ', line).strip(' .;').casefold(), line.strip())
    return '\n'.join(line for key, line in seen.items() if key)


def blocked(limit, limits):
    """Reason not to launch more, or '': session quota past ``limit`` % or unknown (no margin is assumed)."""
    try:
        rows = limits('claude', '')
        used = [(round(row['percent'] * 100), row['label']) for row in rows or ()]
    except Exception:  # noqa: BLE001 - unknown quota never launches work.
        used = []
    if not used:
        return str(tr('Cuota desconocida: no se lanzan más agentes.'))
    over = next(((percent, label) for percent, label in used if percent >= limit), None)
    return str(tr('{label} va por el {used} % y el límite es {limit} %: no se lanzan más agentes.',
                  label=over[1], used=over[0], limit=limit)) if over else ''


def interrupt(number, frame):
    """SIGINT/SIGTERM/SIGHUP: agents live in their own sessions and never get the signal, so terminate them here."""
    global STOP
    STOP = True
    for pid in list(LIVE):
        terminate(pid)


def run(config, cwd, parallel=DEFAULT, **kwargs):
    """Merged five-field report; see ``execute``."""
    return execute(config, cwd, parallel, **kwargs)[0]


def execute(config, cwd, parallel=DEFAULT, *, confirm=False, spawn=None, limits=None, settings=None):
    """Run ``parallel`` agents in batches: (report naming the isolation used, launched at least one and not all failed)."""
    spawn, limits = spawn or spawn_group, limits or usage_guard.read_limits
    if not enabled(config):
        raise TestedError(tr('El rol de pruebas está desactivado.'))
    if type(parallel) is not int or not 1 <= parallel <= MAXIMUM:
        raise TestedError(tr('El paralelismo debe estar entre 1 y {maximo}.', maximo=MAXIMUM))
    if parallel > CONFIRM_ABOVE and confirm is not True:
        raise TestedError(tr('Más de {limite} agentes necesitan confirmación explícita (--yes).', limite=CONFIRM_ABOVE))
    if not context_policy.resolve(config, team.TESTED)['enabled']:
        raise TestedError(tr('La política de contexto está desactivada: el rol de pruebas no se lanza.'))
    if dangerous(cwd):
        raise TestedError(tr('La carpeta de pruebas no puede ser HOME, un ancestro de HOME ni /.'))
    mode, reports, stopped = isolation(), [], ''
    global STOP
    STOP = False
    names = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    previous = []
    if threading.current_thread() is threading.main_thread():
        for number in names:  # an ignored signal (nohup, background job) stays ignored
            old = signal.getsignal(number)
            previous.append(signal.signal(number, old if old == signal.SIG_IGN else interrupt))
    try:
        for start in range(0, parallel, BATCH):
            stopped = blocked(team.usage_guard(config)['percent'], limits)
            if stopped or STOP:  # a signal during the quota check must stop the batch before Popen
                break
            batch = range(start, min(start + BATCH, parallel))
            with ThreadPoolExecutor(len(batch)) as pool:
                futures = [pool.submit(one, index, mode, cwd, spawn, settings) for index in batch]
                reports += [future.result() for future in futures]
            if STOP:
                break
    finally:
        for number, handler in zip(names, previous):
            signal.signal(number, handler)
    if STOP:
        raise TestedError(tr('Interrumpido por una señal: agentes terminados, no se lanzan más lotes.'))
    failed = sum(report['status'] == 'failed' for report in reports)
    note = tr('CLI y lecturas fuera del sandbox; solo los comandos con prefijo van aislados.') if mode == 'bwrap' else tr(
        'Cooperativo: sin sandbox, solo se instruye al agente.')
    status = str(tr('{n} de {total} agentes ejecutados, {failed} fallidos. Aislamiento: {modo}.',
                    n=len(reports), total=parallel, failed=failed, modo=mode))
    return {'status': f'{status} {note}',
            'references': merge(report['references'] for report in reports),
            'tests': merge(report['tests'] for report in reports),
            'error': merge([*(report['error'] for report in reports), stopped]),
            'pending': merge(report['pending'] for report in reports)}, failed < len(reports)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('run', 'enable', 'disable'))
    parser.add_argument('--parallel', type=int, default=DEFAULT)
    parser.add_argument('--yes', action='store_true', help=str(tr('Confirmar más de 5 agentes.')))
    parser.add_argument('--cwd', default='.')
    args = parser.parse_args(argv)
    import harness
    try:
        if args.action != 'run':
            with harness.config_lock():
                config = harness.load_config()
                config['testedEnabled'] = args.action == 'enable'
                harness.save_config(config)
            return 0
        report, succeeded = execute(harness.load_config(), Path(args.cwd).resolve(strict=True), args.parallel, confirm=args.yes)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if succeeded else 1
    except (TestedError, context_policy.ContextPolicyError, harness.HarnessError, OSError) as error:
        print(json.dumps(dict(zip(FIELDS, ('failed', '', '', str(error), ''))), ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    import i18n
    with i18n.using(i18n.configured_language()):
        sys.exit(main())
