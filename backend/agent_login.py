"""Sesión de cada agente e inicio de sesión de Codex (device-auth) para la web local.

Estado: comandos de solo lectura, con argv fijo y sin shell; solo cuenta el código de salida (la salida se descarta;
solo de Muse se lee stderr en memoria, con un límite de 4 KiB, para comparar un mensaje, y se descarta). Login: un único
trabajo en memoria, atado a la sesión web que lo pidió. De la salida de Codex solo se conservan la URL validada y el
código; nunca la salida cruda, ni en disco ni en registros.
"""

import contextlib
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

from i18n import tr

SIGNED_IN, SIGNED_OUT, UNKNOWN = 'signed-in', 'signed-out', 'unknown'
STATUS_TIMEOUT = 5.0
CACHE_SECONDS = 30.0
LOGIN_SECONDS = 15 * 60  # el código de Codex caduca a los 15 minutos
PARSE_SECONDS = 30.0  # sin URL y código válidos en este plazo, el trabajo falla
TERM_WAIT = 3.0
KILL_WAIT = 2.0
MAX_LINES = 200
MAX_LINE = 2048
MAX_ERR = 4096  # de stderr de Muse solo se guardan en memoria los primeros 4 KiB
# argv tras el binario. Pi no tiene un proveedor único conocido: su estado queda «desconocido».
STATUS = {
    'codex': ('login', 'status'),
    'claude': ('auth', 'status'),
    'muse': ('usage',),
    'antigravity': ('login', '--status'),
}
LOGIN_ARGV = ('login', '--device-auth')
MANUAL_COMMAND = 'codex login --device-auth'
URL = 'https://auth.openai.com/codex/device'
CODE = re.compile(r'[A-Z0-9]{4}-[A-Z0-9]{5}')
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]')
ACTIVE = ('starting', 'waiting')

_cache, _inflight, _lock, _generation = {}, {}, threading.Lock(), 0


def _kill_group(child):
    """Deja vacío el grupo del hijo: SIGTERM, espera al líder, SIGKILL al grupo entero y recoge al líder."""
    for number, wait in ((signal.SIGTERM, TERM_WAIT), (signal.SIGKILL, KILL_WAIT)):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, number)
        with contextlib.suppress(subprocess.TimeoutExpired):
            child.wait(wait)


def _environment():
    """Entorno de las CLI que lanzamos: el del proceso, pero siempre con el perfil base (nunca `.codex-2`, `.claude-2`
    ni lo que otro hilo haya puesto en os.environ mientras tanto, como harness.agent_profile)."""
    env = None
    for _ in range(5):
        with contextlib.suppress(RuntimeError):  # otro hilo cambió el entorno mientras se copiaba
            env = dict(os.environ)
            break
    if env is None:
        env = {name: os.environ[name] for name in ('PATH', 'HOME', 'LANG') if name in os.environ}
    env.pop('CLAUDE_CONFIG_DIR', None)
    env['CODEX_HOME'] = str(Path.home() / '.codex')
    return env


# ── Estado de sesión ─────────────────────────────────────────────────────────

def _drain(stream, box):
    """Lee stderr hasta el final guardando como mucho MAX_ERR bytes (el resto se descarta, sin bloquear al hijo)."""
    try:
        while True:
            chunk = stream.read(1024)
            if not chunk:
                return
            if len(box) < MAX_ERR:
                box += chunk[:MAX_ERR - len(box)]
    except (OSError, ValueError):
        return


def _query(agent, binary, spec):
    want_err = agent == 'muse'
    try:
        child = subprocess.Popen([binary, *spec], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603 -- argv fijo
                                 stderr=subprocess.PIPE if want_err else subprocess.DEVNULL, start_new_session=True,
                                 close_fds=True, env=_environment())
    except (OSError, ValueError):
        return UNKNOWN
    box, reader = bytearray(), None
    if want_err:
        reader = threading.Thread(target=_drain, args=(child.stderr, box), daemon=True)
        reader.start()
    try:
        try:
            code = child.wait(STATUS_TIMEOUT)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            _kill_group(child)
            return UNKNOWN
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, signal.SIGKILL)  # también en éxito: un nieto no se queda vivo ni retiene stderr
    finally:
        if reader:
            reader.join(1.0)
            with contextlib.suppress(OSError, ValueError):
                child.stderr.close()
    if code == 0:
        return SIGNED_IN
    if code == 1 and (not want_err or b'not logged in' in bytes(box).lower()):
        return SIGNED_OUT  # Muse usa 1 también para otros fallos: solo vale con su mensaje
    return UNKNOWN


def session_state(agent, binary):
    """signed-in | signed-out | unknown, por código de salida; sin sesión web, sin error propagado. También se guarda
    «unknown» (p. ej. por tiempo agotado) para no repetir una CLI colgada en cada lectura; un resultado calculado antes
    de un invalidate() se devuelve pero no se guarda."""
    spec = STATUS.get(agent)
    if not spec or not binary:
        return UNKNOWN
    with _lock:
        generation = _generation
    state = _query(agent, binary, spec)
    with _lock:
        if generation == _generation:
            _cache[(agent, binary)] = (time.monotonic(), state)
    return state


def _refresh(key):
    try:
        session_state(*key)
    finally:
        with _lock:
            if _inflight.get(key) is threading.current_thread():  # solo retira la propia: invalidate() pudo dejar paso a otra
                del _inflight[key]


def session_states(rows):
    """{id: estado} para las filas del panel. Una consulta nueva (o ya en curso) sin valor guardado espera como mucho
    lo que tarda la CLI en acabar o morir; una caducada (>30 s) se sirve de la memoria y se renueva en segundo plano.
    Los demás agentes quedan «unknown»."""
    keys = {}
    for row in rows:
        agent, binary = row.get('id'), row.get('binary') if row.get('installation') == 'installed' else ''
        if agent in STATUS and isinstance(binary, str) and binary:
            keys[agent] = (agent, binary)
    for attempt in range(3):  # un invalidate() solapado deja sin guardar la consulta esperada: se espera a la siguiente
        waiting = []
        with _lock:
            for key in keys.values():
                hit, running = _cache.get(key), _inflight.get(key)
                if attempt and hit:
                    continue
                if running is None:
                    if hit and time.monotonic() - hit[0] <= CACHE_SECONDS:
                        continue
                    running = _inflight[key] = threading.Thread(target=_refresh, args=(key,), daemon=True)
                    running.start()  # bajo el lock: quien lo encuentre en _inflight ya puede esperarlo
                if hit is None:
                    waiting.append(running)
        for thread in waiting:
            thread.join(STATUS_TIMEOUT + TERM_WAIT + KILL_WAIT + 1)
        if not waiting:
            break
    with _lock:
        return {agent: _cache.get(key, (0, UNKNOWN))[1] for agent, key in keys.items()}


def invalidate():
    global _generation
    with _lock:
        _cache.clear()
        _inflight.clear()  # una consulta en curso es anterior al cambio: su resultado no se guarda, así que nadie debe esperarla
        _generation += 1


# ── Lectura de la salida de Codex ────────────────────────────────────────────

def valid_url(text):
    """La URL de verificación solo si es, carácter por carácter, https://auth.openai.com/codex/device."""
    return text if isinstance(text, str) and text == URL else None


def clean(line):
    return ''.join(c for c in ANSI.sub('', line) if c == '\t' or ord(c) >= 32).strip()


class Job:
    """Un `codex login --device-auth` en curso. Estado y proceso solo en memoria."""

    def __init__(self, owner, binary, ttl, parse_wait, finished):
        self.owner, self.binary, self.phase = owner, binary, 'starting'
        self.url = self.code = self.message = None
        self.child, self._finished, self._closing = None, finished, False
        self._lock = threading.Lock()
        self._done = threading.Event()  # el cierre (SIGTERM, espera, SIGKILL y fase final) terminó de verdad
        self._timers = [threading.Timer(ttl, self._end, ('expired', tr('El código caducó. Inicia sesión de nuevo.'))),
                        threading.Timer(parse_wait, self._parse_timeout)]
        for timer in self._timers:
            timer.daemon = True

    def _open(self):
        """¿Sigue en marcha y sin que nadie haya empezado a cerrarlo? (llamar con self._lock o aceptando una lectura suelta)."""
        return self.phase in ACTIVE and not self._closing

    def begin(self):
        """Lanza el proceso salvo que el trabajo ya se haya cerrado (el hijo se publica bajo el lock: o lo ve _end, o no nace)."""
        with self._lock:
            if not self._open():
                return False
            self.child = subprocess.Popen([self.binary, *LOGIN_ARGV], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,  # noqa: S603 -- argv fijo
                                          stderr=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace',
                                          start_new_session=True, close_fds=True, env=_environment())
        for timer in self._timers:
            timer.start()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()
        return True

    def _end(self, phase, message=None):
        """Cierra una sola vez: reserva el cierre y borra URL y código, mata al hijo y su grupo y solo entonces publica la fase final."""
        with self._lock:
            if not self._open():
                return False
            self._closing = True
            self.url = self.code = None
        try:
            for timer in self._timers:
                timer.cancel()
            if self.child is not None:
                _kill_group(self.child)
            with self._lock:
                self.phase, self.message = phase, message
            self._finished()
        finally:
            self._done.set()
        return True

    def wait_closed(self, timeout):
        """Espera a que el cierre iniciado por cualquiera (cancelar, caducar, fallar) haya terminado; True si terminó."""
        return self._done.wait(timeout)

    def _fail(self):
        self._end('failed', tr('El inicio de sesión no pudo completarse.'))

    def _parse_timeout(self):
        if self.phase == 'starting':
            self._fail()

    def cancel(self):
        return self._end('cancelled', tr('Inicio de sesión cancelado.'))

    def _read(self):
        expect_code = False
        try:
            for count, raw in enumerate(iter(lambda: self.child.stdout.readline(MAX_LINE), '')):
                if count >= MAX_LINES or not self._open():
                    break
                line = clean(raw)
                if not line:
                    continue
                found = re.search(r'https?://\S*', line)
                if found:
                    url = valid_url(found.group())
                    if not url:
                        return self._fail()
                    with self._lock:
                        if self._open():
                            self.url = url
                elif expect_code and not CODE.fullmatch(line):
                    return self._fail()
                elif CODE.fullmatch(line) and self.code is None:
                    with self._lock:
                        if self._open():
                            self.code = line
                expect_code = 'one-time code' in line.lower() and not found
                with self._lock:
                    if self.phase == 'starting' and not self._closing and self.url and self.code:
                        self.phase = 'waiting'
        except (OSError, ValueError):
            return self._fail()
        finally:
            with contextlib.suppress(OSError, ValueError):
                self.child.stdout.close()

    def _watch(self):
        """Espera al proceso (no a que se cierre su salida, que un nieto podría retener): con código 0 y sesión comprobada es «done»; todo lo demás, fallo."""
        code = self.child.wait()
        if self._open() and code == 0:
            invalidate()
            if session_state('codex', self.binary) == SIGNED_IN and self._end('done', tr('Sesión iniciada.')):
                return
        self._fail()

    def view(self):
        with self._lock:
            phase = 'starting' if self._closing and self.phase in ACTIVE else self.phase  # cerrándose: aún sin fase final
            view = {'agent': 'codex', 'phase': phase}
            if phase == 'waiting':
                view.update(url=self.url, code=self.code)
            elif phase != 'starting':
                view['message'] = self.message
                if phase == 'failed':
                    view['command'] = MANUAL_COMMAND
            return view


class Logins:
    """Como mucho un trabajo a la vez, visible solo para la sesión web que lo pidió."""

    def __init__(self, resolve=None, ttl=LOGIN_SECONDS, parse_wait=PARSE_SECONDS, finished=None):
        self._resolve, self._ttl, self._parse_wait, self._on_finished = resolve or _codex_binary, ttl, parse_wait, finished
        self._job, self._lock = None, threading.Lock()
        self._starting, self._closed, self._revoked = False, False, set()

    def start(self, owner, confirm):
        """('ok', vista) | ('busy',) | ('confirm',) | ('missing',) | ('revoked',): confirm hace falta si ya hay sesión;
        revoked, si la sesión web se cerró (o el servidor paró) antes de que el trabajo existiera."""
        binary = self._resolve()
        if not binary:
            return ('missing',)
        with self._lock:
            if self._closed or owner in self._revoked:
                return ('revoked',)
            if self._starting or (self._job and self._job.phase in ACTIVE):
                return ('busy',)
            self._starting = True  # reserva el hueco sin tener el lock durante la consulta de estado (puede tardar segundos)
        try:
            if not confirm and session_state('codex', binary) == SIGNED_IN:
                return ('confirm',)
            job = Job(owner, binary, self._ttl, self._parse_wait, self._finished)
            with self._lock:
                if self._closed or owner in self._revoked:
                    return ('revoked',)
                self._job = job  # publicado antes de lanzar: un cierre posterior lo encuentra y lo cancela
            try:
                started = job.begin()
            except OSError:
                with self._lock:
                    if self._job is job:
                        self._job = None
                return ('missing',)
            with self._lock:
                revoked = self._closed or owner in self._revoked or not started
            if revoked:
                job.cancel()
                return ('revoked',)
            return ('ok', job.view())
        finally:
            with self._lock:
                self._starting = False

    def _finished(self):
        invalidate()  # el estado de sesión de Codex cambió: la próxima lectura lo consulta de nuevo
        if self._on_finished:
            self._on_finished()

    def view(self, owner):
        job = self._job
        return job.view() if job and job.owner == owner else None

    def cancel(self, owner):
        """Cancela el trabajo propio si sigue activo (su vista final se queda para la persona); si ya terminó, lo olvida."""
        job = self._job
        if job and job.owner == owner and not job.cancel():
            job.wait_closed(TERM_WAIT + KILL_WAIT + 2)  # quien lo cierra ya (caducidad) aún puede estar matando: stop() debe verlo
            with self._lock:
                if self._job is job:
                    self._job = None

    def release(self, owner):
        """La sesión web termina: se revoca (un inicio en curso de esa sesión no llega a lanzarse) y su trabajo se cancela y se olvida."""
        with self._lock:
            if len(self._revoked) > 256:
                self._revoked.clear()
            self._revoked.add(owner)
            job = self._job if self._job and self._job.owner == owner else None
        if job:
            job.cancel()
            job.wait_closed(TERM_WAIT + KILL_WAIT + 2)
            with self._lock:
                if self._job is job:
                    self._job = None

    def stop(self):
        with self._lock:
            self._closed = True
            job = self._job
        if job:
            job.cancel()  # si release/caducidad ya iniciaron el cierre, devuelve False al instante: se espera a que acabe
            job.wait_closed(TERM_WAIT + KILL_WAIT + 2)


def _codex_binary():
    import harness
    inventory, _ = harness.mise_inventory()
    tool = harness.agent_tool('codex', inventory)
    return tool['binary'] if tool.get('installation') == 'installed' else ''
