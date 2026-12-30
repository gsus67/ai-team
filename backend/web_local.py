#!/usr/bin/env python3
"""Interfaz web local y segura: `ai-team web start|stop|status|open`.

Cliente fino de harness.py: lee `panel_snapshot` y escribe solo mediante una tabla
cerrada acción → argv. Solo 127.0.0.1, apagado por defecto, sin servicio residente:
el proceso se cierra tras 30 min sin uso o al parar. Sin frameworks, CDN ni telemetría.
"""

import sys
sys.dont_write_bytecode = True  # SwayShell revokes a module whose folder gains any file
import i18n
from i18n import tr
import wsl_host

import argparse
import contextlib
import hashlib
import hmac
import io
import http.cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import threading
import time

import agent_login
import atomic_files
import native_plugins
from runtime_guard import BusyError, lease
import setup_wizard
import team
import usage_start

HOST = '127.0.0.1'
IDLE_SECONDS = 30 * 60
CODE_TTL_SECONDS = 10 * 60
MAX_ATTEMPTS = 5
MAX_BODY = 16 * 1024
SOCKET_TIMEOUT = 10
REQUEST_DEADLINE = 10  # plazo absoluto de cabeceras + cuerpo; SOCKET_TIMEOUT solo acota cada operación
MAX_CONNECTIONS = 16
MAX_SESSIONS = 4
SESSION_MAX_AGE = 8 * 3600
SNAPSHOT_TTL = 2.0
START_TIMEOUT = 8.0
ACTION_GRACE = 5.0  # al parar, tiempo que se espera a una acción en curso antes de terminar su grupo de procesos
TERM_WAIT = 3.0  # y lo que se espera tras SIGTERM antes de SIGKILL
KILL_WAIT = 2.0  # y lo que se espera a que el grupo quede vacío tras SIGKILL
STOP_TIMEOUT = 25.0  # `stop` espera al servidor: cierre del login (~7 s) + drain de acciones (~13 s) + holgura
COOKIE = 'aiteam_session'  # prefijo: la cookie lleva el puerto, porque las cookies no se aíslan por puerto
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 8
WEB_DIR = Path(__file__).resolve().parents[1] / 'web'
BACKUP_NAME = re.compile(r'ai-team-memory-\d{8}T\d{6}Z-[a-f0-9]{12}\.zip')
TOKEN_PATTERN = re.compile(r'[0-9a-f]{64}')
SESSION_PATTERN = re.compile(r'[A-Za-z0-9_-]{20,80}')
STALE_COOKIE_PATTERN = re.compile(COOKIE + r'_[0-9]{1,5}')
MAX_COOKIE_HEADER = 4096
STATIC = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/index.html': ('index.html', 'text/html; charset=utf-8'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
}
SECURITY_HEADERS = (
    ('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"),
    ('X-Content-Type-Options', 'nosniff'),
    ('Cache-Control', 'no-store'),
    ('Pragma', 'no-cache'),
    ('Referrer-Policy', 'no-referrer'),
    ('X-Frame-Options', 'DENY'),
    ('Cross-Origin-Resource-Policy', 'same-origin'),
    ('Cross-Origin-Opener-Policy', 'same-origin'),
)


def now():
    """Reloj para plazos: CLOCK_BOOTTIME sigue contando mientras el equipo está suspendido."""
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):
        return time.monotonic()


def domain_errors():
    """Errores propios de los módulos del plugin (no heredan de OSError ni ValueError)."""
    found = [native_plugins.PluginError, team.TeamError, usage_start.UsageStartError]
    for name in ('harness', '__main__'):  # harness.py corre como __main__ cuando llega por la CLI
        error = getattr(sys.modules.get(name), 'HarnessError', None)
        if isinstance(error, type) and error not in found:
            found.append(error)
    return tuple(found)


class WebError(Exception):
    def __init__(self, status, message):
        super().__init__(str(message))
        self.status = status
        self.message = message


# ── Acciones: tabla cerrada acción → argv ────────────────────────────────────

def _visible_agents():
    import harness
    return tuple(agent for agent in harness.AGENTS if agent not in harness.HIDDEN_FROM_SELECTOR)


def _enum(*values):
    return lambda value: type(value) is str and value in values


def _enum_of(provider):
    return lambda value: type(value) is str and value in provider()


def _boolean(value):
    return type(value) is bool


def _integer(low, high):
    return lambda value: type(value) is int and low <= value <= high


def _flag(value):
    return 'true' if value else 'false'


def _actions():
    import usage_start
    return {
        'set-language': ({'language': _enum('system', 'es', 'en')}, lambda p: ['set-language', p['language']]),
        'set-agent': ({'agent': _enum_of(_visible_agents), 'enabled': _boolean},
                      lambda p: ['set-agent', p['agent'], _flag(p['enabled'])]),
        'set-default-agent': ({'agent': lambda v: type(v) is str and (v == 'none' or v in _visible_agents())},
                              lambda p: ['set-default-agent', p['agent']]),
        # Abre la terminal local con la CLI de ese agente; el harness exige que esté instalado y seleccionado.
        'agent-open': ({'agent': _enum_of(_visible_agents)}, lambda p: ['launch', p['agent']]),
        'component': ({'component': _enum('superpowers', 'memory', 'local-tools', 'team', 'design'),
                       'action': _enum('enable', 'disable', 'verify')},
                      lambda p: [p['component'] + '-all', p['action']]),
        'usage-guard': ({'enabled': _boolean, 'percent': _integer(50, 99)},
                        lambda p: ['usage-guard', _flag(p['enabled']), str(p['percent'])]),
        'usage-window': ({'days': lambda v: type(v) is int and v in usage_start.WINDOW_DAYS},
                         lambda p: ['usage-window', str(p['days'])]),
        'team-github': ({'enabled': _boolean}, lambda p: ['team-github', _flag(p['enabled'])]),
        'team-specialty': ({'enabled': _boolean}, lambda p: ['team-specialty', _flag(p['enabled'])]),
        'team-tested': ({'enabled': _boolean}, lambda p: ['team-tested', _flag(p['enabled'])]),
        'team-second-coder': ({'enabled': _boolean}, lambda p: ['team-second-coder', _flag(p['enabled'])]),
        'team-recommend': ({}, lambda p: ['team-recommend']),
        'reconcile-selected': ({}, lambda p: ['reconcile-selected']),
        'runtime-update': ({'component': _enum('memory', 'core')}, lambda p: ['runtime-update', p['component']]),
        'memory-backup': ({}, lambda p: ['memory-backup']),
        'memory-schedule': ({'enabled': _boolean}, lambda p: ['memory-schedule', _flag(p['enabled'])]),
        'memory-doctor': ({}, lambda p: ['memory-doctor']),
    }


# Restaurar no usa rutas libres: el archivo se elige por nombre entre los respaldos del destino ya configurado.
RESTORE_ACTIONS = ('memory-preview', 'memory-restore')
# El inicio de sesión no pasa por el harness: es un proceso hijo vivo de la sesión web que lo pidió (agent_login.py).
LOGIN_ACTIONS = {
    'agent-login-start': {'agent': _enum('codex'), 'confirm': _boolean},
    'agent-login-cancel': {},
}


def action_argv(name, params):
    """argv exacto de una acción o WebError 400; nunca construye argv desde texto libre."""
    table = _actions()
    if name not in table:
        raise WebError(400, tr('Acción no admitida.'))
    schema, build = table[name]
    if not isinstance(params, dict) or set(params) != set(schema) or not all(schema[key](params[key]) for key in schema):
        raise WebError(400, tr('Parámetros no válidos.'))
    return build(params)


# ── Datos que se envían al navegador ─────────────────────────────────────────

SECRET_KEY = re.compile(r'(token|secret|passw|credential|api[_-]?key|authorization|cookie|bearer|private[_-]?key)', re.I)
SECRET_VALUE = re.compile(
    r'(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xai-[A-Za-z0-9]{16,}'
    r'|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}|Bearer\s+[A-Za-z0-9._~+/=-]{12,}'
    r'|(?i:(?:api[_-]?key|token|secret|password)\s*[=:]\s*)\S{6,})')
REDACTED = '[…]'


def sanitize(value, home=None):
    """Quita valores con aspecto de secreto y acorta la carpeta personal; recursivo."""
    home = str(Path.home()) if home is None else home
    if isinstance(value, dict):
        return {key: sanitize(item, home) for key, item in value.items()
                if not (isinstance(key, str) and SECRET_KEY.search(key) and isinstance(item, (str, list, dict)))}
    if isinstance(value, (list, tuple)):
        return [sanitize(item, home) for item in value]
    if isinstance(value, str):
        text = SECRET_VALUE.sub(REDACTED, value)
        if home and home != '/':  # en cualquier posición, pero no dentro de otra ruta (/home/ana2, /otra/home/ana)
            text = re.sub(r'(?<![\w.~-])' + re.escape(home.rstrip('/')) + r'(?![\w-])', '~', text)
        return text
    return value


def _pick(row, keys):
    return {key: row[key] for key in keys if key in row}


def project(snapshot, sessions=None):
    """Lista blanca del panel_snapshot: solo lo que la web muestra o necesita para actuar."""
    team = snapshot.get('team', {}) if isinstance(snapshot.get('team'), dict) else {}
    memory = snapshot.get('memory', {}) if isinstance(snapshot.get('memory'), dict) else {}
    design = snapshot.get('design', {}) if isinstance(snapshot.get('design'), dict) else {}
    sessions = sessions or {}
    view = {
        'language': snapshot.get('language', 'es'), 'languagePreference': snapshot.get('languagePreference', 'system'),
        'pluginVersion': snapshot.get('pluginVersion', ''), 'needsReconnect': bool(snapshot.get('needsReconnect')),
        'needsReconcile': bool(snapshot.get('needsReconcile')), 'warning': snapshot.get('warning', ''),
        'host': _pick(snapshot.get('host', {}), ('name', 'available', 'detail', 'canOpenTerminal')),
        'summary': snapshot.get('summary', {}),
        'agents': [{**_pick(row, ('id', 'name', 'installation', 'version', 'enabled', 'setupState', 'missingComponents', 'setupIssues')),
                    'session': sessions.get(row.get('id'), agent_login.UNKNOWN)}
                   for row in snapshot.get('agents', [])],
        'components': [{**_pick(row, ('id', 'name', 'enabled', 'selectedCount', 'connectedCount', 'activeCount', 'detail')),
                        # blocked/failed: solo booleanos (el texto del último error no sale del servidor)
                        'targets': [{**_pick(t, ('agent', 'name', 'installed', 'enabled', 'verified', 'available', 'detail')),
                                     'blocked': bool(t.get('blocked')), 'failed': bool(t.get('lastError'))}
                                    for t in row.get('targets', [])]}
                       for row in snapshot.get('components', [])],
        'goals': [_pick(row, ('id', 'name', 'enabled', 'state', 'line')) for row in snapshot.get('goals', [])],
        'launcher': _pick(snapshot.get('launcher', {}), ('defaultAgent', 'defaultAgentName', 'canLaunch', 'detail')),
        'team': {**_pick(team, ('enabled', 'githubFlow', 'specialtyPrompts', 'testedEnabled', 'secondCoder', 'warnings', 'usageGuard')),
                 'roles': {name: _pick(role, ('agent', 'model', 'effort')) for name, role in team.get('roles', {}).items()
                           if isinstance(role, dict)}},
        'memory': {**_pick(memory, ('integration', 'engine', 'backupSettings', 'backupState', 'timer')),
                   'projectCount': len(memory.get('projects', []))},
        'design': {'rows': [_pick(row, ('name', 'purpose', 'license', 'repo', 'commit', 'status'))
                            for row in design.get('rows', [])],
                   'notice': design.get('notice', '')},
        'usage': [_pick(row, ('id', 'name', 'tier', 'five', 'weekly', 'detail')) for row in snapshot.get('usage', [])],
        'usageWindowDays': snapshot.get('roleUsage', {}).get('windowDays') if isinstance(snapshot.get('roleUsage'), dict) else None,
    }
    return sanitize(view)


def list_backups():
    """Nombres de respaldos del destino configurado; nunca rutas."""
    import harness
    import memory_backups
    try:
        folder = memory_backups._destination(memory_backups.settings(harness.load_config()))
    except (OSError, ValueError, KeyError, TypeError, harness.HarnessError, memory_backups.BackupError):
        return []
    names = [path.name for path in folder.iterdir() if BACKUP_NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink()]
    return sorted(names, reverse=True)[:30]


def backup_path(name):
    if type(name) is not str or not BACKUP_NAME.fullmatch(name) or name not in list_backups():
        raise WebError(400, tr('Elige un respaldo de la lista.'))
    import harness
    import memory_backups
    return str(memory_backups._destination(memory_backups.settings(harness.load_config())) / name)


# ── Estado de seguridad (sin HTTP) ───────────────────────────────────────────

class WebState:
    """Código de un solo uso, sesiones en memoria y caducidad; todo con reloj inyectable."""

    def __init__(self, code, *, clock=now, idle=IDLE_SECONDS, code_ttl=CODE_TTL_SECONDS,
                 max_attempts=MAX_ATTEMPTS, max_sessions=MAX_SESSIONS, session_max_age=SESSION_MAX_AGE):
        self._clock, self.idle, self.max_attempts = clock, idle, max_attempts
        self._code_hash = hashlib.sha256(self.normalize(code).encode()).digest()
        self._code_expires = clock() + code_ttl
        self._failures = 0
        self._sessions = {}
        self._max_sessions, self._max_age = max_sessions, session_max_age
        self.max_age = session_max_age
        self._last_use = clock()
        self._busy = 0
        self._lock = threading.Lock()

    @staticmethod
    def normalize(code):
        return re.sub(r'[\s-]', '', code).upper()

    def _code_usable(self):
        return self._code_hash is not None and self._failures < self.max_attempts and self._clock() < self._code_expires

    def login(self, candidate):
        """('ok', sid, csrf) | ('bad', remaining) | ('closed',): el código se gasta al acertar o tras demasiados fallos."""
        with self._lock:
            if not self._code_usable():
                return ('closed',)
            guess = hashlib.sha256(self.normalize(candidate)[:64].encode()).digest()
            if not hmac.compare_digest(guess, self._code_hash):
                self._failures += 1
                if self._failures >= self.max_attempts:
                    self._code_hash = None
                    return ('closed',)
                return ('bad', self.max_attempts - self._failures)
            self._code_hash = None  # un solo uso
            self._purge()
            while len(self._sessions) >= self._max_sessions:
                self._sessions.pop(next(iter(self._sessions)))
            sid, csrf, now = secrets.token_urlsafe(32), secrets.token_urlsafe(32), self._clock()
            self._sessions[sid] = {'csrf': csrf, 'created': now, 'last': now}
            self._last_use = now
            return ('ok', sid, csrf)

    def _purge(self):
        now = self._clock()
        for sid, session in list(self._sessions.items()):
            if now - session['last'] > self.idle or now - session['created'] > self._max_age:
                del self._sessions[sid]

    def session(self, sid):
        with self._lock:
            self._purge()
            session = self._sessions.get(sid) if isinstance(sid, str) else None
            if session is None:
                return None
            session['last'] = self._last_use = self._clock()
            return dict(session)

    def logout(self, sid):
        with self._lock:
            self._sessions.pop(sid, None)

    def revoke_all(self):
        with self._lock:
            self._sessions.clear()
            self._code_hash = None

    def touch(self):
        with self._lock:
            self._last_use = self._clock()

    @property
    def busy(self):
        with self._lock:
            return self._busy

    def working(self, delta):
        with self._lock:
            self._busy += delta
            self._last_use = self._clock()

    def should_close(self):
        """Sin uso durante el tiempo máximo, o inútil: sin código válido y sin sesiones."""
        with self._lock:
            if self._busy:
                return False
            self._purge()
            return (self._clock() - self._last_use > self.idle
                    or (not self._sessions and not self._code_usable()))


# ── Servidor HTTP ────────────────────────────────────────────────────────────

def make_listener(port=0, host=HOST):
    if host != HOST:
        raise ValueError(tr('Solo se permite 127.0.0.1.'))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        sock.listen(MAX_CONNECTIONS)
    except OSError:
        sock.close()
        raise
    return sock


class Snapshots:
    """panel_snapshot compartido entre hilos, con una caída breve para no repetir consultas."""

    def __init__(self, source=None, ttl=SNAPSHOT_TTL, sessions=None):
        self._source, self._ttl, self._lock, self._value, self._at = source, ttl, threading.Lock(), None, 0.0
        self._generation = 0
        # Con el origen real se consulta el estado de sesión de las CLI; con uno inyectado (pruebas) solo si se pasa `sessions`.
        self._sessions = agent_login.session_states if source is None and sessions is None else sessions

    def get(self):
        with self._lock:  # panel_snapshot toca os.environ: una sola llamada a la vez
            if self._value is not None and now() - self._at <= self._ttl:
                return self._value
            source = self._source
            if source is None:
                import harness
                source = harness.panel_snapshot
            raw = source()
            generation = self._generation
        rows = raw.get('agents', []) if isinstance(raw, dict) and isinstance(raw.get('agents'), list) else []
        # El estado de sesión puede esperar a una CLI colgada: se consulta sin el lock para no bloquear las demás lecturas.
        value = project(raw, self._sessions(rows) if self._sessions else None)
        with self._lock:
            if generation == self._generation:
                self._value, self._at = value, now()
        return value

    def invalidate(self):
        with self._lock:
            self._value = None
            self._generation += 1


class Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False

    def __init__(self, sock, state, *, runner=None, snapshots=None, lock_path=None, logins=None):
        host, port = sock.getsockname()[:2]
        if host != HOST:
            raise ValueError(tr('Solo se permite 127.0.0.1.'))
        super().__init__((host, port), Handler, bind_and_activate=False)
        self.socket.close()
        self.socket, self.server_address = sock, (host, port)
        self.state = state
        self.runner = runner or self.run_action
        self.snapshots = snapshots or Snapshots()
        self.lock_path = lock_path
        self.logins = logins or agent_login.Logins(finished=self.snapshots.invalidate)
        self.previews = {}
        self.allowed_hosts = frozenset({f'127.0.0.1:{port}', f'localhost:{port}'})
        self.allowed_origins = frozenset(f'http://{name}' for name in self.allowed_hosts)
        self.cookie_name = f'{COOKIE}_{port}'
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.closing = False
        self._children, self._children_lock, self._lock_fd = set(), threading.Lock(), None

    def process_request(self, request, client_address):
        if client_address[0] != HOST or not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        pass  # sin trazas ni registros

    def server_close(self):
        self.logins.stop()  # un inicio de sesión en curso no sobrevive al servidor
        super().server_close()

    def close_all(self):
        self.state.revoke_all()
        self.shutdown_and_close()

    def shutdown_and_close(self):
        self.closing = True  # desde aquí no empieza ninguna acción nueva
        threading.Thread(target=self.shutdown, daemon=True).start()

    # Acciones: el harness hijo hereda el bloqueo, así que sigue protegido mientras viva
    def run_action(self, argv):
        return setup_wizard.run_step(argv, runner=self._spawn)

    def _spawn(self, command):
        fd = self._lock_fd
        with self._children_lock:
            child = subprocess.Popen(  # noqa: S603 -- harness.py con argv de la tabla cerrada
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                start_new_session=True, close_fds=True, pass_fds=() if fd is None else (fd,))
            self._children.add(child)
        try:
            try:
                out, err = child.communicate(timeout=setup_wizard.STEP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                raise subprocess.TimeoutExpired(command, setup_wizard.STEP_TIMEOUT_SECONDS) from None
            return subprocess.CompletedProcess(command, child.returncode, out, err)
        finally:
            # el bloqueo se libera al volver: ningún proceso del grupo puede seguir vivo (los nietos no lo heredan)
            try:
                self._terminate(child)
            finally:
                with self._children_lock:
                    self._children.discard(child)

    @staticmethod
    def _group_alive(pgid):
        """¿Queda algún miembro vivo en el grupo? Los zombis no cuentan: en un contenedor el PID 1 puede no recogerlos."""
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError):
            return False
        try:
            entries = os.listdir('/proc')
        except OSError:
            return True  # sin /proc no se puede distinguir: se mantiene la comprobación por señal
        if str(os.getpid()) not in entries:
            return True  # /proc vacío o de otro espacio de nombres (chroot sin montar): no se puede comprobar
        target = str(pgid).encode()
        for entry in entries:
            if not entry.isdigit():
                continue
            try:
                stat = Path(f'/proc/{entry}/stat').read_bytes()  # el nombre del proceso son bytes crudos, no UTF-8
            except (OSError, ValueError):
                continue  # terminó mientras se recorría
            fields = stat.rpartition(b')')[2].split()  # tras el nombre: estado, ppid, pgrp, ..., num_threads (17)
            if len(fields) < 18 or fields[2] != target:
                continue
            # un líder zombi con otros hilos vivos (terminó su hilo principal) sigue ejecutando código
            if fields[0] != b'Z' or fields[17] not in (b'0', b'1'):
                return True
        return False

    @staticmethod
    def _terminate(child):
        """Deja vacío el grupo del hijo: SIGTERM, SIGKILL al grupo entero si sigue vivo, y recoge al líder."""
        pgid = child.pid
        for number, wait in ((signal.SIGTERM, TERM_WAIT), (signal.SIGKILL, KILL_WAIT)):
            child.poll()  # recoge al líder, que de otro modo cuenta como miembro del grupo
            if not Server._group_alive(pgid):
                break
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pgid, number)
            deadline = now() + wait
            while now() < deadline:
                child.poll()
                if not Server._group_alive(pgid):
                    break
                time.sleep(0.02)
        child.wait()

    def drain(self, grace=ACTION_GRACE):
        """Espera a las acciones en curso; si siguen, termina sus grupos de procesos."""
        deadline = now() + grace
        while self.state.busy and now() < deadline:
            time.sleep(0.05)
        if not self.state.busy:
            return
        with self._children_lock:
            children = list(self._children)
        terminators = [threading.Thread(target=self._terminate, args=(child,)) for child in children]
        for thread in terminators:
            thread.start()
        for thread in terminators:
            thread.join(TERM_WAIT + KILL_WAIT + 1)
        deadline = now() + 2
        while self.state.busy and now() < deadline:
            time.sleep(0.05)


class _DeadlineReader(io.RawIOBase):
    """Lee del socket con un plazo absoluto: cada recv recibe solo el tiempo que queda, así que
    un cliente que gotea bytes no puede retener un hueco más allá del plazo de la petición."""

    def __init__(self, sock, deadline, each):
        super().__init__()
        self._sock, self._deadline, self._each = sock, deadline, each

    def readable(self):
        return True

    def readinto(self, buffer):
        remaining = self._deadline - now()
        if remaining <= 0:
            raise TimeoutError  # plazo de la petición agotado: handle_one_request cierra la conexión
        self._sock.settimeout(min(remaining, self._each))
        return self._sock.recv_into(buffer)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    timeout = SOCKET_TIMEOUT
    deadline_seconds = REQUEST_DEADLINE
    server_version = 'ai-team'
    sys_version = ''

    def setup(self):
        super().setup()
        self.rfile.close()
        self.rfile = io.BufferedReader(_DeadlineReader(self.connection, now() + self.deadline_seconds, self.timeout))

    def log_message(self, *args):
        pass

    def log_request(self, *args):
        pass

    # Respuestas
    def _send(self, status, body, content_type, extra=()):
        self.connection.settimeout(self.timeout)  # la lectura dejó el tiempo que sobraba del plazo
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        for name, value in (*SECURITY_HEADERS, *extra):
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        """Errores propios de http.server (400/414/431/501/505...): mismas cabeceras de seguridad, sin cuerpo HTML."""
        self.connection.settimeout(self.timeout)
        if self.request_version == 'HTTP/0.9':
            self.request_version = 'HTTP/1.0'  # si no, http.server no envía cabeceras
        self.send_response(code)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', '0')
        self.send_header('Connection', 'close')
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        self.end_headers()
        self.close_connection = True

    def _json(self, status, payload, extra=()):
        language = getattr(self, 'language', 'es')
        body = json.dumps(i18n.localize(payload, language), ensure_ascii=False).encode()
        self._send(status, body, 'application/json; charset=utf-8', extra)

    def _fail(self, status, message, **extra):
        self._json(status, {'ok': False, 'error': message, **extra})

    # Comprobaciones previas: Host y Origin por lista exacta; sin CORS
    def _checked(self):
        server = self.server
        if self.client_address[0] != HOST or self.headers.get('Host') not in server.allowed_hosts:
            self._fail(403, tr('Host no permitido.'))
            return False
        origin = self.headers.get('Origin')
        if (origin is not None and origin not in server.allowed_origins) or (origin is None and self.command == 'POST'):
            self._fail(403, tr('Origen no permitido.'))
            return False
        if self.headers.get('Sec-Fetch-Site') not in (None, 'same-origin', 'none'):
            self._fail(403, tr('Origen no permitido.'))
            return False
        return True

    def _expired_cookies(self):
        """Set-Cookie con Max-Age=0 para las cookies de sesión de otros puertos que el navegador aún envía."""
        header = self.headers.get('Cookie', '')
        if len(header) > MAX_COOKIE_HEADER:
            return ()
        try:
            jar = http.cookies.SimpleCookie(header)
        except http.cookies.CookieError:
            return ()
        stale = sorted(name for name in jar if name != self.server.cookie_name and STALE_COOKIE_PATTERN.fullmatch(name))
        return tuple(('Set-Cookie', f'{name}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0') for name in stale)

    def _session(self):
        header = self.headers.get('Cookie', '')
        if len(header) > MAX_COOKIE_HEADER:
            return None, None
        try:
            jar = http.cookies.SimpleCookie(header)
        except http.cookies.CookieError:
            return None, None
        morsel = jar.get(self.server.cookie_name)
        sid = morsel.value if morsel else None
        if sid is None or not SESSION_PATTERN.fullmatch(sid):
            return None, None
        return sid, self.server.state.session(sid)

    def _body(self):
        if 'Transfer-Encoding' in self.headers:
            raise WebError(400, tr('Solicitud no válida.'))
        length = self.headers.get('Content-Length', '')
        if not length.isdecimal() or len(length) > 9:
            raise WebError(411, tr('Falta la longitud del cuerpo.'))
        if int(length) > MAX_BODY:
            raise WebError(413, tr('Cuerpo demasiado grande.'))
        media = self.headers.get('Content-Type', '').split(';')[0].strip().lower()
        if media != 'application/json':
            raise WebError(415, tr('Se esperaba JSON.'))
        raw = self.rfile.read(int(length))
        if len(raw) != int(length):
            raise WebError(400, tr('Solicitud no válida.'))
        try:
            value = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise WebError(400, tr('JSON no válido.')) from None
        if not isinstance(value, dict):
            raise WebError(400, tr('JSON no válido.'))
        return value

    def _language(self):
        self.language = configured_language()

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (TimeoutError, ConnectionError, BrokenPipeError):
            self.close_connection = True

    def _dispatch(self):
        self._language()
        if not self._checked():
            return
        path = self.path.split('?', 1)[0]
        try:
            if self.command in ('GET', 'HEAD') and path in STATIC:
                name, content_type = STATIC[path]
                return self._send(200, (WEB_DIR / name).read_bytes(), content_type)
            if self.command == 'GET':
                return self._get(path)
            if self.command == 'POST':
                return self._post(path)
            self._send(405, b'', 'text/plain; charset=utf-8', (('Allow', 'GET, HEAD, POST'),))
        except WebError as error:
            self._fail(error.status, error.message)
        except TimeoutError:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError, *domain_errors()):
            self._fail(500, tr('No se pudo completar la operación.'))

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _dispatch

    def _get(self, path):
        server = self.server
        if path == '/api/health':
            return self._json(200, {'ok': True})
        if path == '/api/i18n':
            return self._json(200, {'ok': True, 'language': self.language, 'table': i18n.table(self.language)})
        sid, session = self._session()
        if path == '/api/session':
            return self._json(200, {'ok': True, 'authenticated': bool(session), **({'csrf': session['csrf']} if session else {})})
        if session is None:
            raise WebError(401, tr('Inicia sesión con el código.'))
        if path == '/api/state':
            if self.path.partition('?')[2] == 'fresh=1':  # «Actualizar vista»: vuelve a consultar también las sesiones de las CLI
                agent_login.invalidate()
                server.snapshots.invalidate()
            login = server.logins.view(sid)  # antes que la instantánea: el estado devuelto nunca es más antiguo que la fase (el cliente aún refresca con fresh=1 al terminar)
            return self._json(200, {'ok': True, 'state': server.snapshots.get(), 'login': login})
        if path == '/api/backups':
            return self._json(200, {'ok': True, 'backups': list_backups()})
        raise WebError(404, tr('No encontrado.'))

    def _post(self, path):
        server = self.server
        body = self._body()
        if path == '/api/login':
            if set(body) != {'code'} or type(body['code']) is not str or len(body['code']) > 64:
                raise WebError(400, tr('Parámetros no válidos.'))
            outcome = server.state.login(body['code'])
            if outcome[0] == 'ok':
                cookie = f'{server.cookie_name}={outcome[1]}; HttpOnly; SameSite=Strict; Path=/; Max-Age={server.state.max_age}'
                return self._json(200, {'ok': True, 'csrf': outcome[2]}, (('Set-Cookie', cookie), *self._expired_cookies()))
            if outcome[0] == 'bad':
                return self._fail(403, tr('Código incorrecto.'), remaining=outcome[1])
            return self._fail(403, tr('El código ya no es válido. Para uno nuevo ejecuta ai-team web stop y ai-team web start.'), closed=True)
        sid, session = self._session()
        if session is None:
            raise WebError(401, tr('Inicia sesión con el código.'))
        if not hmac.compare_digest(self.headers.get('X-CSRF-Token', '').encode(), session['csrf'].encode()):
            raise WebError(403, tr('Falta el token CSRF.'))
        if path == '/api/logout':
            server.state.logout(sid)
            server.logins.release(sid)
            return self._json(200, {'ok': True}, (('Set-Cookie', f'{server.cookie_name}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'),))
        if path == '/api/action':
            if set(body) != {'action', 'params'} or type(body['action']) is not str or not isinstance(body['params'], dict):
                raise WebError(400, tr('Parámetros no válidos.'))
            if body['action'] in LOGIN_ACTIONS:
                return self._login(body['action'], body['params'], sid)
            return self._json(200, self._act(body['action'], body['params']))
        raise WebError(404, tr('No encontrado.'))

    def _login(self, name, params, sid):
        schema = LOGIN_ACTIONS[name]
        if set(params) != set(schema) or not all(schema[key](params[key]) for key in schema):
            raise WebError(400, tr('Parámetros no válidos.'))
        logins = self.server.logins
        if name == 'agent-login-cancel':
            logins.cancel(sid)
            return self._json(200, {'ok': True, 'login': logins.view(sid)})
        if self.server.closing:
            raise WebError(503, tr('El servidor se está cerrando.'))
        outcome = logins.start(sid, params['confirm'])
        if outcome[0] == 'ok':
            return self._json(200, {'ok': True, 'login': outcome[1]})
        if outcome[0] == 'confirm':
            return self._fail(409, tr('Ya hay una sesión iniciada; iniciar otra la reemplaza. Confirma para continuar.'), needsConfirm=True)
        if outcome[0] == 'busy':
            raise WebError(409, tr('Ya hay un inicio de sesión en curso.'))
        if outcome[0] == 'revoked':
            raise WebError(401, tr('La sesión terminó. Vuelve a entrar con un código.'))
        raise WebError(409, tr('No se encontró la CLI de Codex.'))

    def _act(self, name, params):
        server = self.server
        if name in RESTORE_ACTIONS:
            argv = self._restore_argv(name, params)
        else:
            argv = action_argv(name, params)
        lock = server.lock_path or (runtime_dir() / 'action.lock')
        server.state.working(1)
        try:
            if server.closing:
                raise WebError(503, tr('El servidor se está cerrando.'))
            with lease(lock, exclusive=True) as fd:
                server._lock_fd = fd
                try:
                    outcome = server.runner(argv)
                finally:
                    server._lock_fd = None
        except BusyError as error:
            raise WebError(409, error.args[0] if error.args else tr('Hay una operación en curso.')) from None
        finally:
            server.state.working(-1)
            server.snapshots.invalidate()
        # El texto lo escribió el harness hijo (o run_step) en su idioma: se pasa al idioma configurado ahora.
        result = {'ok': bool(outcome.get('ok')), 'error': i18n.saved_message(outcome.get('error', ''), self.language),
                  'message': i18n.saved_message(outcome.get('message', ''), self.language)}
        operation = outcome.get('operation') if isinstance(outcome.get('operation'), dict) else {}
        try:
            result['state'] = server.snapshots.get() if result['ok'] or outcome.get('data') else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, *domain_errors()):
            result['state'] = None  # la acción ya se hizo: no se convierte en error por no poder releer el estado
        result = sanitize(result)
        if name == 'memory-preview' and result['ok'] and isinstance(operation.get('restorePreview'), dict):
            # El token de vista previa no es una credencial: la UI lo devuelve para confirmar esa misma restauración.
            preview = operation['restorePreview']
            server.previews = {'name': params['name'], 'token': preview.get('token')}
            result['preview'] = _pick(preview, ('token', 'newCount', 'identicalCount', 'conflictCount', 'projectCount'))
        if name == 'memory-restore' and result['ok']:
            server.previews = {}
        return result

    def _restore_argv(self, name, params):
        previews = self.server.previews
        if name == 'memory-preview':
            if set(params) != {'name'}:
                raise WebError(400, tr('Parámetros no válidos.'))
            return ['memory-preview', backup_path(params['name'])]
        if (set(params) != {'name', 'token', 'confirm'} or params['confirm'] is not True
                or type(params['token']) is not str or not TOKEN_PATTERN.fullmatch(params['token'])):
            raise WebError(400, tr('Parámetros no válidos.'))
        if not previews or previews.get('name') != params['name'] or not hmac.compare_digest(
                str(previews.get('token')).encode(), params['token'].encode()):
            raise WebError(409, tr('Primero revisa la vista previa de ese respaldo.'))
        return ['memory-restore', backup_path(params['name']), params['token']]


# ── Proceso: start / stop / status / open ───────────────────────────────────

def runtime_dir():
    base = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
    if not base.is_absolute():
        raise native_plugins.PluginError(tr('XDG_STATE_HOME debe ser una ruta absoluta.'))
    return base / 'omarchy-ai-team' / 'web'


def configured_language():
    """Idioma elegido en settings.json, leído sin validar todo lo demás."""
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    try:
        with open(base / 'omarchy-ai-team' / 'settings.json', 'rb') as handle:
            preference = json.loads(handle.read(1024 * 1024)).get('language', 'system')
    except (OSError, ValueError, AttributeError):
        preference = 'system'
    return i18n.resolve(preference if preference in ('system', 'es', 'en') else 'system')


def _info_path():
    return runtime_dir() / 'server.json'


def new_code():
    return ''.join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def display_code(code):
    return code[:4] + '-' + code[4:]


def _is_ours(pid):
    """El pid sigue vivo y es nuestro servidor (nunca se envían señales a un proceso ajeno)."""
    try:
        if Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z':
            return False
        if Path(f'/proc/{pid}').stat().st_uid != os.getuid():
            return False
        arguments = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
    except (OSError, IndexError):
        return False
    return any(Path(os.fsdecode(a)).name == 'web_local.py' for a in arguments) and b'serve' in arguments


def read_info():
    """Solo lee: borrar server.json es cosa de start/stop con control.lock; status no puede pisar lo que start acaba de publicar."""
    try:
        value = json.loads(_info_path().read_text())
        pid, port = value['pid'], value['port']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if type(pid) is not int or type(port) is not int or not _is_ours(pid):
        return None
    return {'pid': pid, 'port': port, 'startedAt': value.get('startedAt', 0)}


def _healthy(port):
    try:
        with socket.create_connection((HOST, port), timeout=1) as connection:
            connection.sendall(f'GET /api/health HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n'.encode())
            return b' 200 ' in connection.recv(64)
    except OSError:
        return False


def start(*, idle_seconds=IDLE_SECONDS, code_ttl=CODE_TTL_SECONDS):
    """Arranca el servidor; devuelve (info, código | None). No hay código si ya estaba en marcha."""
    directory = runtime_dir()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with lease(directory / 'control.lock', exclusive=True):
        current = read_info()
        if current:
            return current, None
        listener = make_listener()
        try:
            code = new_code()
            child = subprocess.Popen(  # noqa: S603 -- ejecutable y argumentos fijos; el código viaja por stdin, no por argv ni entorno
                [sys.executable, str(Path(__file__).resolve()), 'serve', '--fd', str(listener.fileno()),
                 '--idle-seconds', str(idle_seconds), '--code-ttl', str(code_ttl)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                pass_fds=(listener.fileno(),), start_new_session=True, close_fds=True)
            try:
                child.stdin.write((code + '\n').encode())
                child.stdin.close()
                port = listener.getsockname()[1]
                atomic_files.atomic_write(_info_path(), json.dumps({'pid': child.pid, 'port': port, 'startedAt': int(time.time())}))
            except BaseException:  # sin server.json nadie podría pararlo: no se deja un servidor huérfano
                _kill(child)
                raise
        finally:
            listener.close()
        deadline = now() + START_TIMEOUT
        while now() < deadline:
            if child.poll() is not None:
                _info_path().unlink(missing_ok=True)
                raise native_plugins.PluginError(tr('El servidor web no pudo arrancar.'))
            if _healthy(port):
                threading.Thread(target=child.wait, daemon=True).start()  # recoge al hijo si seguimos vivos (pruebas)
                return {'pid': child.pid, 'port': port, 'startedAt': int(time.time())}, code
            time.sleep(0.05)
        _kill(child)
        _info_path().unlink(missing_ok=True)
        raise native_plugins.PluginError(tr('El servidor web no respondió a tiempo.'))


def _kill(child):
    child.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        child.wait(STOP_TIMEOUT)


def stop():
    """Para el servidor si es nuestro; devuelve True si había uno. Sin proceso restante al volver."""
    directory = runtime_dir()
    if not directory.is_dir():
        return False
    with lease(directory / 'control.lock', exclusive=True):
        info = read_info()
        if not info:
            _info_path().unlink(missing_ok=True)  # restos de un servidor que ya no existe (con el bloqueo tomado)
            return False
        pid = info['pid']
        os.kill(pid, signal.SIGTERM)
        deadline = now() + STOP_TIMEOUT
        while now() < deadline and _reap_alive(pid):
            time.sleep(0.05)
        if _reap_alive(pid):
            os.kill(pid, signal.SIGKILL)
            while _reap_alive(pid) and now() < deadline + STOP_TIMEOUT:
                time.sleep(0.05)
        _info_path().unlink(missing_ok=True)
        return True


def _reap_alive(pid):
    try:
        os.waitpid(pid, os.WNOHANG)  # solo existe si somos su padre (pruebas en proceso)
    except ChildProcessError:
        pass
    return _is_ours(pid)


def url(port):
    return f'http://{HOST}:{port}/'


def open_browser(address):
    command = wsl_host.browser_command(address, wsl=wsl_host.detect()['wsl'])
    if not command:
        return False
    try:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:  # p. ej. «Exec format error» si falla la interop de WSL
        return False
    return True


def _announce(info, code, out):
    print(tr('Servidor web local: {url}', url=url(info['port'])), file=out)
    if code:
        print(tr('Código de acceso (un solo uso, válido {minutos} min): {code}', minutos=CODE_TTL_SECONDS // 60, code=display_code(code)), file=out)
    else:
        print(tr('Ya estaba en marcha. Si el código ya se usó, ejecuta ai-team web stop y ai-team web start.'), file=out)
    print(tr('Se cierra tras {minutos} min sin uso. Parar: ai-team web stop', minutos=IDLE_SECONDS // 60), file=out)


def main(argv=None, *, out=None):
    out = sys.stdout if out is None else out
    parser = argparse.ArgumentParser(prog='ai-team web', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('start', 'stop', 'status', 'open'):
        commands.add_parser(name)
    serve_parser = commands.add_parser('serve', help=argparse.SUPPRESS)
    serve_parser.add_argument('--fd', type=int, required=True)
    serve_parser.add_argument('--idle-seconds', type=float, default=IDLE_SECONDS)
    serve_parser.add_argument('--code-ttl', type=float, default=CODE_TTL_SECONDS)
    args = parser.parse_args(argv)
    try:
        if args.command == 'serve':
            return serve(args.fd, args.idle_seconds, args.code_ttl)
        if args.command in ('start', 'open'):
            info, code = start()
            _announce(info, code, out)
            if args.command == 'open' and not open_browser(url(info['port'])):
                print(tr('No hay navegador que abrir desde aquí: abre la dirección en tu navegador.'), file=out)
            return 0
        if args.command == 'stop':
            print(tr('Servidor web parado; las sesiones quedaron revocadas.') if stop() else tr('El servidor web no estaba en marcha.'), file=out)
            return 0
        info = read_info()
        if info:
            print(tr('En marcha: {url}', url=url(info['port'])), file=out)
            return 0
        print(tr('Parado.'), file=out)
        return 3
    except (OSError, ValueError, *domain_errors()) as error:
        message = str(error) if isinstance(error, (BusyError, native_plugins.PluginError)) else tr('No se pudo completar la operación.')
        print(message, file=sys.stderr)
        return 1


def serve(fd, idle_seconds, code_ttl):
    """Proceso del servidor: el código llega por stdin y vive solo en memoria."""
    os.umask(0o077)
    code = sys.stdin.readline(64).strip()
    if not code:
        return 1
    # Familia, tipo y protocolo explícitos: con proto=-1 CPython consulta SO_PROTOCOL,
    # que WSL1 puede rechazar con Errno 92.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM, 0, fileno=fd)
    state = WebState(code, idle=idle_seconds, code_ttl=code_ttl)
    server = Server(listener, state)
    stop_event = threading.Event()

    def watchdog():
        while not stop_event.wait(1.0):
            if state.should_close():
                server.shutdown_and_close()
                return

    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_: server.shutdown_and_close())
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        stop_event.set()
        state.revoke_all()
        server.logins.stop()  # antes de drain: un login en curso (y su hijo) acaba de verdad antes de esperar a las acciones
        server.drain()  # el bloqueo de acciones no se libera mientras viva un harness hijo
        server.server_close()
        try:
            if json.loads(_info_path().read_text()).get('pid') == os.getpid():
                _info_path().unlink(missing_ok=True)
        except (OSError, ValueError, AttributeError):
            pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
