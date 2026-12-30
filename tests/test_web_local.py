import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tests'))

import agent_login
import state_confinement
import web_local
from fake_codex import CODE as DEVICE_CODE, FakeCodex, alive
from runtime_guard import lease

CODE = 'ABCD2345'
FREE_PATH = '/' + 'srv/libre'  # ruta que nunca debe aceptarse
FAKE_SNAPSHOT = {
    'language': 'es', 'languagePreference': 'system', 'pluginVersion': '9.9.9', 'needsReconnect': False, 'needsReconcile': False,
    'host': {'name': 'omarchy', 'available': True, 'detail': '', 'cli': '/usr/bin/omarchy', 'canOpenTerminal': True},
    'agents': [{'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': True, 'binary': '/usr/bin/claude',
                'version': '1', 'setupState': 'ready', 'missingComponents': [], 'setupIssues': []}],
    'components': [{'id': 'memory', 'name': 'Memoria', 'enabled': True, 'targets': [], 'detail': ''}],
    'goals': [], 'launcher': {'defaultAgent': '', 'detail': ''}, 'team': {'roles': {}, 'usageGuard': {'enabled': True, 'percent': 90}},
    'memory': {'projects': [], 'path': '/somewhere/secret/path', 'backupSettings': {}}, 'usage': [], 'summary': {'text': 'ok'},
}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def listening_addresses(port):
    """(dirección hexadecimal local) de cada socket TCP en escucha con ese puerto, según /proc/net/tcp*."""
    found = []
    for name in ('tcp', 'tcp6'):
        try:
            lines = Path('/proc/net', name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            address, local_port = fields[1].rsplit(':', 1)
            if fields[3] == '0A' and int(local_port, 16) == port:
                found.append(address)
    return found


def proc_state(pid):
    """Estado del proceso según /proc (p. ej. 'Z' zombi); None si no se puede leer."""
    try:
        return Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[0]
    except (OSError, IndexError):
        return None


class WebCase(unittest.TestCase):
    runner_calls = None

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        state_confinement.isolate_env(self, self.root)
        self.clock = Clock()
        self.calls = []
        self.state = web_local.WebState(CODE, clock=self.clock)
        self.outcome = {'ok': True, 'message': 'Hecho.', 'error': '', 'data': {}, 'operation': None}
        self.start_server()

    def start_server(self, runner=None, snapshots=None, tracked=False, logins=None):
        listener = web_local.make_listener()
        self.server = web_local.Server(listener, self.state, runner=None if tracked else runner or self.run_step,
                                       snapshots=snapshots or web_local.Snapshots(source=lambda: FAKE_SNAPSHOT),
                                       lock_path=self.root / 'action.lock', logins=logins)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self.addCleanup(self.stop_server, self.server, thread)

    @staticmethod
    def stop_server(server, thread):
        server.shutdown()
        server.server_close()
        thread.join(5)

    def run_step(self, argv):
        self.calls.append(argv)
        return dict(self.outcome)

    # HTTP crudo: controlamos Host y Origin a mano
    def request(self, method, path, body=None, *, host='default', origin='default', cookie=None, csrf=None, headers=None, raw=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        self.addCleanup(connection.close)
        sent = dict(headers or {})
        sent['Host'] = f'127.0.0.1:{self.port}' if host == 'default' else host
        if origin == 'default':
            origin = f'http://127.0.0.1:{self.port}' if method == 'POST' else None
        if origin is not None:
            sent['Origin'] = origin
        if cookie:
            sent['Cookie'] = f'{web_local.COOKIE}_{self.port}={cookie}'
        if csrf:
            sent['X-CSRF-Token'] = csrf
        payload = raw
        if body is not None:
            payload = json.dumps(body).encode()
            sent.setdefault('Content-Type', 'application/json')
        connection.request(method, path, payload, sent)
        response = connection.getresponse()
        data = response.read()
        try:
            parsed = json.loads(data) if response.getheader('Content-Type', '').startswith('application/json') else data
        except ValueError:
            parsed = data
        return response, parsed

    def login(self, code=CODE):
        response, data = self.request('POST', '/api/login', {'code': code})
        cookie = (response.getheader('Set-Cookie') or '').split(';')[0].partition('=')[2]
        return response, data, cookie

    def session(self):
        response, data, cookie = self.login()
        self.assertEqual(response.status, 200, data)
        return cookie, data['csrf']

    def act(self, name, params=None, *, cookie, csrf):
        return self.request('POST', '/api/action', {'action': name, 'params': params or {}}, cookie=cookie, csrf=csrf)


class AccessTests(WebCase):
    def test_without_the_one_time_code_there_is_no_access(self):
        for method, path, body in (('GET', '/api/state', None), ('GET', '/api/backups', None),
                                   ('POST', '/api/action', {'action': 'team-recommend', 'params': {}}),
                                   ('POST', '/api/logout', {})):
            response, _ = self.request(method, path, body)
            self.assertEqual(response.status, 401, path)
        response, _ = self.request('GET', '/api/state', cookie='A' * 43)  # cookie inventada
        self.assertEqual(response.status, 401)
        self.assertEqual(self.calls, [])

    def test_the_code_is_single_use_and_the_cookie_is_locked_down(self):
        response, data, cookie = self.login()
        self.assertEqual(response.status, 200)
        flags = response.getheader('Set-Cookie')
        self.assertIn('HttpOnly', flags)
        self.assertIn('SameSite=Strict', flags)
        self.assertIn(f'Max-Age={web_local.SESSION_MAX_AGE}', flags)  # no es una cookie de sesión eterna del navegador
        self.assertTrue(flags.startswith(f'{web_local.COOKIE}_{self.port}='))
        self.assertGreaterEqual(len(cookie), 40)
        self.assertNotIn(CODE, json.dumps(data))
        again, payload, _ = self.login()
        self.assertEqual(again.status, 403)
        self.assertTrue(payload['closed'])
        # la sesión creada sigue funcionando
        self.assertEqual(self.request('GET', '/api/state', cookie=cookie)[0].status, 200)

    def test_the_session_cookie_is_isolated_per_port(self):
        _, _, cookie = self.login()
        other = f'{web_local.COOKIE}_{self.port + 1}'  # cookie de otro servidor local: cookies no se aíslan por puerto
        sent = {'Cookie': f'{other}={cookie}'}
        self.assertFalse(self.request('GET', '/api/session', headers=sent)[1]['authenticated'])
        self.assertFalse(self.request('GET', '/api/session', headers={'Cookie': f'{web_local.COOKIE}={cookie}'})[1]['authenticated'])
        self.assertTrue(self.request('GET', '/api/session', cookie=cookie)[1]['authenticated'])

    def test_login_expires_session_cookies_left_by_other_ports(self):
        prefix = web_local.COOKIE
        stale = [f'{prefix}_{port}=' + 'A' * 43 for port in (40001, 40002)]
        headers = {'Cookie': '; '.join([*stale, 'otra=1', f'{prefix}_x=1'])}
        response, _ = self.request('POST', '/api/login', {'code': CODE}, headers=headers)
        cookies = response.msg.get_all('Set-Cookie')
        self.assertEqual(response.status, 200)
        self.assertTrue(cookies[0].startswith(f'{prefix}_{self.port}='))
        expired = sorted(item.partition('=')[0] for item in cookies[1:])
        self.assertEqual(expired, [f'{prefix}_40001', f'{prefix}_40002'])  # ni 'otra' ni nombres ajenos
        for item in cookies[1:]:
            self.assertIn('Max-Age=0', item)
            self.assertIn('Path=/', item)

    def test_a_failed_login_expires_nothing_and_the_cookie_header_limit_is_4096(self):
        prefix = web_local.COOKIE
        response, _ = self.request('POST', '/api/login', {'code': 'MALO'}, headers={'Cookie': f'{prefix}_40001=' + 'A' * 43})
        self.assertIsNone(response.getheader('Set-Cookie'))
        cookie, _ = self.session()
        extra = '; '.join(f'{prefix}_{40000 + n}=' + 'A' * 43 for n in range(40))
        big = f'{prefix}_{self.port}={cookie}; ' + extra
        self.assertGreater(len(big), 1024)
        self.assertLessEqual(len(big), 4096)
        self.assertEqual(self.request('GET', '/api/state', headers={'Cookie': big})[0].status, 200)
        self.assertEqual(self.request('GET', '/api/state', headers={'Cookie': big + '; x=' + 'y' * 4096})[0].status, 401)

    def test_logout_clears_the_cookie_with_the_same_name(self):
        cookie, csrf = self.session()
        response, _ = self.request('POST', '/api/logout', {}, cookie=cookie, csrf=csrf)
        header = response.getheader('Set-Cookie')
        self.assertTrue(header.startswith(f'{web_local.COOKIE}_{self.port}=;'))
        self.assertIn('Max-Age=0', header)

    def test_the_code_accepts_lowercase_and_hyphen_but_never_a_wrong_one(self):
        self.assertEqual(self.login('abcd-2345')[0].status, 200)

    def test_limited_attempts_burn_the_code_even_for_the_right_one(self):
        for left in (4, 3, 2, 1):
            response, data, _ = self.login('WRONG123')
            self.assertEqual((response.status, data['remaining']), (403, left))
        response, data, _ = self.login('WRONG123')
        self.assertTrue(data['closed'])
        response, data, cookie = self.login(CODE)
        self.assertEqual(response.status, 403)
        self.assertEqual(cookie, '')

    def test_the_code_expires(self):
        self.clock.now += web_local.CODE_TTL_SECONDS + 1
        response, data, _ = self.login()
        self.assertEqual(response.status, 403)
        self.assertTrue(data['closed'])

    def test_login_validates_its_schema(self):
        for body in ({}, {'code': 5}, {'code': CODE, 'extra': 1}, {'code': 'X' * 65}):
            self.assertEqual(self.request('POST', '/api/login', body)[0].status, 400, body)

    def test_sessions_expire_after_inactivity(self):
        cookie, _ = self.session()
        self.clock.now += web_local.IDLE_SECONDS - 5
        self.assertEqual(self.request('GET', '/api/state', cookie=cookie)[0].status, 200)  # renueva
        self.clock.now += web_local.IDLE_SECONDS + 5
        self.assertEqual(self.request('GET', '/api/state', cookie=cookie)[0].status, 401)

    def test_logout_and_revoke_all_end_sessions(self):
        cookie, csrf = self.session()
        self.assertEqual(self.request('POST', '/api/logout', {}, cookie=cookie, csrf=csrf)[0].status, 200)
        self.assertEqual(self.request('GET', '/api/state', cookie=cookie)[0].status, 401)
        self.state._code_hash = None
        other = self.state.session('nope')
        self.assertIsNone(other)

    def test_revoking_everything_invalidates_live_sessions(self):
        cookie, _ = self.session()
        self.state.revoke_all()
        self.assertEqual(self.request('GET', '/api/state', cookie=cookie)[0].status, 401)

    def test_server_closes_when_idle_or_useless(self):
        self.assertFalse(self.state.should_close())
        self.clock.now += web_local.IDLE_SECONDS + 1
        self.assertTrue(self.state.should_close())
        self.clock.now = 1000.0
        self.state._last_use = 1000.0
        self.session()
        self.assertFalse(self.state.should_close())  # sesión viva
        self.state.working(1)
        self.clock.now += web_local.IDLE_SECONDS * 3
        self.assertFalse(self.state.should_close())  # una operación en curso no cuenta como inactividad
        self.state.working(-1)
        self.assertTrue(self.state.should_close())  # la sesión caducó mientras tanto: sin sesiones ni código, no sirve de nada

    def test_a_burned_code_without_sessions_makes_the_server_useless(self):
        for _ in range(web_local.MAX_ATTEMPTS):
            self.login('WRONG123')
        self.assertTrue(self.state.should_close())


class NetworkTests(WebCase):
    def test_binds_only_to_loopback(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.assertEqual(listening_addresses(self.port), ['0100007F'])
        with self.assertRaises(ValueError):
            web_local.make_listener(host='0.0.0.0')  # noqa: S104 -- se comprueba que se rechaza
        wide = socket.socket()
        self.addCleanup(wide.close)
        wide.bind(('0.0.0.0', 0))  # noqa: S104 -- socket ajeno para comprobar que Server lo rechaza
        with self.assertRaises(ValueError):
            web_local.Server(wide, self.state)

    def test_host_must_match_the_exact_list(self):
        for host in ('evil.example', f'evil.example:{self.port}', '127.0.0.1', 'localhost', f'127.0.0.1:{self.port + 1}',
                     f'0.0.0.0:{self.port}', f'[::1]:{self.port}', f'127.0.0.1:{self.port}.evil.example'):
            self.assertEqual(self.request('GET', '/api/health', host=host)[0].status, 403, host)
        self.assertEqual(self.request('GET', '/api/health', host=f'localhost:{self.port}')[0].status, 200)

    def test_origin_must_match_the_exact_list_and_posts_need_one(self):
        for origin in ('http://evil.example', 'null', f'http://127.0.0.1:{self.port + 1}', f'https://127.0.0.1:{self.port}',
                       f'http://127.0.0.1:{self.port}/'):
            self.assertEqual(self.request('POST', '/api/login', {'code': 'X'}, origin=origin)[0].status, 403, origin)
            self.assertEqual(self.request('GET', '/api/session', origin=origin)[0].status, 403, origin)
        self.assertEqual(self.request('POST', '/api/login', {'code': 'X'}, origin=None)[0].status, 403)
        self.assertEqual(self.request('GET', '/api/session', origin=f'http://localhost:{self.port}')[0].status, 200)

    def test_cross_site_fetch_metadata_is_refused(self):
        self.assertEqual(self.request('GET', '/api/session', headers={'Sec-Fetch-Site': 'cross-site'})[0].status, 403)
        self.assertEqual(self.request('GET', '/api/session', headers={'Sec-Fetch-Site': 'same-origin'})[0].status, 200)

    def test_no_cors_headers_and_no_preflight(self):
        response, _ = self.request('GET', '/api/session', origin=f'http://127.0.0.1:{self.port}')
        self.assertFalse([name for name, _ in response.getheaders() if name.lower().startswith('access-control')])
        response, _ = self.request('OPTIONS', '/api/action', origin=f'http://127.0.0.1:{self.port}')
        self.assertEqual(response.status, 405)
        self.assertFalse([name for name, _ in response.getheaders() if name.lower().startswith('access-control')])

    def test_security_headers_everywhere(self):
        for path in ('/', '/app.js', '/style.css', '/api/session', '/nada'):
            response, _ = self.request('GET', path)
            headers = {name.lower(): value for name, value in response.getheaders()}
            self.assertEqual(headers['x-content-type-options'], 'nosniff', path)
            self.assertIn('no-store', headers['cache-control'], path)
            csp = headers['content-security-policy']
            self.assertTrue(csp.startswith("default-src 'self'"), path)
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertNotIn('unsafe-inline', csp)
            self.assertNotIn('unsafe-eval', csp)
        response, _ = self.request('GET', '/', cookie=None)
        self.assertIn('text/html', response.getheader('Content-Type'))

    def test_static_files_come_from_a_closed_table(self):
        for path in ('/../backend/web_local.py', '/..%2fbackend/web_local.py', '/web/app.js', '/etc/passwd', '//etc/passwd'):
            self.assertIn(self.request('GET', path)[0].status, (401, 403, 404), path)

    def test_nothing_is_logged(self):
        import io
        errors, output = io.StringIO(), io.StringIO()
        with patch.object(sys, 'stderr', errors), patch.object(sys, 'stdout', output):
            cookie, csrf = self.session()
            self.request('GET', '/api/state', cookie=cookie)
            self.request('GET', '/api/state')
            self.request('POST', '/api/login', raw=b'{', headers={'Content-Type': 'application/json'})
        self.assertEqual(errors.getvalue() + output.getvalue(), '')


class LimitTests(WebCase):
    def post_raw(self, headers, body=b'', path='/api/login'):
        connection = socket.create_connection(('127.0.0.1', self.port), timeout=10)
        self.addCleanup(connection.close)
        lines = [f'POST {path} HTTP/1.1', f'Host: 127.0.0.1:{self.port}', f'Origin: http://127.0.0.1:{self.port}', *headers, '', '']
        connection.sendall('\r\n'.join(lines).encode() + body)
        data = b''
        while chunk := connection.recv(4096):
            data += chunk
        return int(data.split(b' ', 2)[1])

    def test_body_size_and_framing_limits(self):
        self.assertEqual(self.post_raw(['Content-Type: application/json', f'Content-Length: {web_local.MAX_BODY + 1}']), 413)
        self.assertEqual(self.post_raw(['Content-Type: application/json']), 411)
        self.assertEqual(self.post_raw(['Content-Type: application/json', 'Content-Length: abc']), 411)
        self.assertEqual(self.post_raw(['Content-Type: application/json', 'Transfer-Encoding: chunked'], b'0\r\n\r\n'), 400)
        self.assertEqual(self.post_raw(['Content-Type: text/plain', 'Content-Length: 2'], b'{}'), 415)
        self.assertEqual(self.post_raw(['Content-Type: application/json', 'Content-Length: 1'], b'{'), 400)
        self.assertEqual(self.post_raw(['Content-Type: application/json', 'Content-Length: 2'], b'[]'), 400)

    def raw_status(self, request, *, read_all=True):
        connection = socket.create_connection(('127.0.0.1', self.port), timeout=10)
        self.addCleanup(connection.close)
        connection.sendall(request)
        data = b''
        while chunk := connection.recv(65536):
            data += chunk
        head = data.split(b'\r\n\r\n', 1)[0].decode('latin-1')
        return int(head.split(' ', 2)[1]), head

    def test_errors_raised_by_http_server_itself_carry_the_security_headers(self):
        host = f'Host: 127.0.0.1:{self.port}\r\n'
        cases = {
            400: b'GARBAGE\r\n\r\n',
            414: b'GET /' + b'a' * 70000 + b' HTTP/1.0\r\n' + host.encode() + b'\r\n',
            431: b'GET / HTTP/1.0\r\n' + host.encode() + b''.join(b'X-%d: 1\r\n' % n for n in range(120)) + b'\r\n',
            501: b'FOO / HTTP/1.0\r\n' + host.encode() + b'\r\n',
            505: b'GET / HTTP/2.0\r\n' + host.encode() + b'\r\n',
        }
        for status, request in cases.items():
            with self.subTest(status=status):
                code, head = self.raw_status(request)
                self.assertEqual(code, status)
                lowered = head.lower()
                for name, value in web_local.SECURITY_HEADERS:
                    self.assertIn(f'{name.lower()}: {value.lower()}', lowered)
                self.assertNotIn('<html', lowered)

    def test_a_client_dripping_bytes_cannot_hold_a_slot_past_the_request_deadline(self):
        with patch.object(web_local.Handler, 'deadline_seconds', 0.8), patch.object(web_local.Handler, 'timeout', 5):
            connection = socket.create_connection(('127.0.0.1', self.port), timeout=10)
            self.addCleanup(connection.close)
            started, closed = time.monotonic(), False
            try:
                for byte in b'GET /api/health HTTP/1.0\r\nX-Slow: ' + b'a' * 100:
                    connection.sendall(bytes([byte]))
                    time.sleep(0.2)  # cada recv llega a tiempo: solo el plazo absoluto lo corta
                    if time.monotonic() - started > 6:
                        break
            except OSError:
                closed = True
            if not closed:
                closed = connection.recv(10) == b''
        self.assertTrue(closed)
        self.assertLess(time.monotonic() - started, 5)

    def test_sixteen_dripping_connections_do_not_block_a_normal_request(self):
        with patch.object(web_local.Handler, 'deadline_seconds', 1.0), patch.object(web_local.Handler, 'timeout', 5):
            droppers = [socket.create_connection(('127.0.0.1', self.port), timeout=10) for _ in range(web_local.MAX_CONNECTIONS)]
            for connection in droppers:
                self.addCleanup(connection.close)
                connection.sendall(b'G')
            deadline = time.monotonic() + 8
            status = None
            while time.monotonic() < deadline and status != 200:
                for connection in droppers:
                    with contextlib.suppress(OSError):
                        connection.sendall(b'E')  # gotean para que el tiempo por recv nunca venza
                time.sleep(0.3)
                with contextlib.suppress(OSError, http.client.HTTPException):
                    status = self.request('GET', '/api/health')[0].status
        self.assertEqual(status, 200)

    def test_a_body_right_at_the_limit_is_read(self):
        base = len(json.dumps({'code': 'AAAA2222', 'p': ''}))
        raw = json.dumps({'code': 'AAAA2222', 'p': 'x' * (web_local.MAX_BODY - base)}).encode()
        self.assertEqual(len(raw), web_local.MAX_BODY)
        response, _ = self.request('POST', '/api/login', raw=raw, headers={'Content-Type': 'application/json'})
        self.assertEqual(response.status, 400)  # esquema: sobra una clave, pero el cuerpo se leyó

    def test_idle_connections_time_out(self):
        with patch.object(web_local.Handler, 'timeout', 0.4):
            connection = socket.create_connection(('127.0.0.1', self.port), timeout=5)
            self.addCleanup(connection.close)
            started = time.monotonic()
            self.assertEqual(connection.recv(10), b'')  # el servidor cerró
            self.assertLess(time.monotonic() - started, 4)

    def test_connection_count_is_capped(self):
        with patch.object(web_local, 'MAX_CONNECTIONS', 2):
            self.start_server()
        held = [socket.create_connection(('127.0.0.1', self.port), timeout=5) for _ in range(2)]
        for connection in held:
            self.addCleanup(connection.close)
        time.sleep(0.3)  # los dos hilos ya tienen su hueco
        extra = socket.create_connection(('127.0.0.1', self.port), timeout=5)
        self.addCleanup(extra.close)
        self.assertEqual(extra.recv(10), b'')  # sobrepasa el tope: cerrado sin atender
        held[0].close()
        time.sleep(0.8)
        response, _ = self.request('GET', '/api/health')
        self.assertEqual(response.status, 200)


class ErrorHandlingTests(WebCase):
    @staticmethod
    def plugin_error_classes():
        import harness
        import native_plugins
        import team
        import usage_start
        return (harness.HarnessError, native_plugins.PluginError, team.TeamError, usage_start.UsageStartError)

    def test_a_corrupt_settings_file_gives_a_generic_500_not_a_dropped_connection(self):
        config = Path(os.environ['XDG_CONFIG_HOME']) / 'omarchy-ai-team'
        config.mkdir(parents=True, exist_ok=True)
        (config / 'settings.json').write_text('{esto no es json')
        self.start_server(snapshots=web_local.Snapshots(sessions=lambda rows: {}))  # panel_snapshot real, sin consultar CLI de sesión
        cookie, _ = self.session()
        response, data = self.request('GET', '/api/state', cookie=cookie)
        self.assertEqual(response.status, 500)
        self.assertEqual(set(data), {'ok', 'error'})  # genérico: sin traza ni detalle
        self.assertFalse(data['ok'])
        self.assertNotIn('Traceback', json.dumps(data))
        self.assertNotIn(str(config), json.dumps(data))
        self.assertEqual(self.request('GET', '/api/health')[0].status, 200)  # el servidor sigue atendiendo

    def test_every_plugin_error_type_is_caught_by_the_api(self):
        for error in self.plugin_error_classes():
            def broken(error=error):
                raise error('detalle interno /home/x con traza')
            self.state = web_local.WebState(CODE, clock=self.clock)  # el código es de un solo uso
            self.start_server(snapshots=web_local.Snapshots(source=broken))
            cookie, _ = self.session()
            response, data = self.request('GET', '/api/state', cookie=cookie)
            self.assertEqual((response.status, data['ok']), (500, False), error)
            self.assertNotIn('detalle', json.dumps(data))

    def test_an_action_that_worked_is_not_turned_into_an_error_when_the_state_cannot_be_read(self):
        def broken():
            raise web_local.native_plugins.PluginError('roto')
        self.start_server(snapshots=web_local.Snapshots(source=broken))
        cookie, csrf = self.session()
        response, data = self.act('team-github', {'enabled': True}, cookie=cookie, csrf=csrf)
        self.assertEqual((response.status, data['ok'], data['state']), (200, True, None))

    def test_the_cli_reports_a_failed_start_cleanly_for_every_error_type(self):
        for error in self.plugin_error_classes():
            with self.subTest(error=error.__name__), patch.object(web_local, 'start', side_effect=error('secreto /home/x/y')):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(web_local.main(['start'], out=io.StringIO()), 1)
                self.assertNotIn('Traceback', err.getvalue())
                self.assertTrue(err.getvalue().strip())
        # la clase de harness.py lanzado como script (__main__) también se reconoce
        main_module = types.ModuleType('__main__')
        main_module.HarnessError = type('HarnessError', (Exception,), {})
        with patch.dict(sys.modules, {'__main__': main_module}):
            self.assertIn(main_module.HarnessError, web_local.domain_errors())


class ActionTests(WebCase):
    def test_every_action_maps_to_one_fixed_argv(self):
        cookie, csrf = self.session()
        table = {
            ('set-language', ('language', 'en')): ['set-language', 'en'],
            ('set-agent', ('agent', 'claude'), ('enabled', True)): ['set-agent', 'claude', 'true'],
            ('set-agent', ('agent', 'pi'), ('enabled', False)): ['set-agent', 'pi', 'false'],
            ('set-default-agent', ('agent', 'none')): ['set-default-agent', 'none'],
            ('component', ('component', 'team'), ('action', 'verify')): ['team-all', 'verify'],
            ('component', ('component', 'design'), ('action', 'enable')): ['design-all', 'enable'],
            ('usage-guard', ('enabled', True), ('percent', 85)): ['usage-guard', 'true', '85'],
            ('usage-window', ('days', 30)): ['usage-window', '30'],
            ('team-github', ('enabled', True)): ['team-github', 'true'],
            ('team-second-coder', ('enabled', False)): ['team-second-coder', 'false'],
            ('team-specialty', ('enabled', True)): ['team-specialty', 'true'],
            ('team-tested', ('enabled', False)): ['team-tested', 'false'],
            ('team-recommend',): ['team-recommend'],
            ('reconcile-selected',): ['reconcile-selected'],
            ('runtime-update', ('component', 'core')): ['runtime-update', 'core'],
            ('memory-backup',): ['memory-backup'],
            ('memory-schedule', ('enabled', True)): ['memory-schedule', 'true'],
            ('memory-doctor',): ['memory-doctor'],
            ('agent-open', ('agent', 'claude')): ['launch', 'claude'],
            ('agent-open', ('agent', 'pi')): ['launch', 'pi'],
        }
        for key, expected in table.items():
            self.calls.clear()
            response, data = self.act(key[0], dict(key[1:]), cookie=cookie, csrf=csrf)
            self.assertEqual(response.status, 200, (key, data))
            self.assertEqual(self.calls, [expected], key)
            self.assertTrue(data['ok'])

    def test_invalid_actions_and_parameters_never_reach_the_runner(self):
        cookie, csrf = self.session()
        bad = [('nope', {}), ('set-language', {}), ('set-language', {'language': 'fr'}), ('set-language', {'language': 'en', 'x': 1}),
               ('set-agent', {'agent': 'claude', 'enabled': 'true'}), ('set-agent', {'agent': 'claude-2', 'enabled': True}),
               ('set-agent', {'agent': '--help', 'enabled': True}), ('usage-guard', {'enabled': True, 'percent': True}),
               ('usage-guard', {'enabled': True, 'percent': 100}), ('usage-window', {'days': 14}), ('usage-window', {'days': '7'}),
               ('component', {'component': 'agent-install', 'action': 'enable'}), ('runtime-update', {'component': 'all'}),
               ('memory-backup', {'scheduled': True}), ('launch', {'agent': 'claude'}), ('authenticate-profile', {'agent': 'claude'}),
               ('memory-configure', {'destination': FREE_PATH}), ('memory-export', {}), ('setup', {}), ('agent-install', {'agent': 'pi'}),
               ('agent-open', {}), ('agent-open', {'agent': 'claude-2'}), ('agent-open', {'agent': '--role'}),
               ('agent-open', {'agent': 'claude; calc'}), ('agent-open', {'agent': ['claude']}),
               ('agent-open', {'agent': 'claude', 'role': 'code'})]
        for name, params in bad:
            response, data = self.act(name, params, cookie=cookie, csrf=csrf)
            self.assertEqual(response.status, 400, (name, params))
        for body in ({'action': 'team-recommend'}, {'params': {}}, {'action': 5, 'params': {}}, {'action': 'x', 'params': []},
                     {'action': 'team-recommend', 'params': {}, 'extra': 1}):
            self.assertEqual(self.request('POST', '/api/action', body, cookie=cookie, csrf=csrf)[0].status, 400, body)
        self.assertEqual(self.calls, [])

    def test_the_table_exposes_no_accounts_free_paths_or_destinations(self):
        names = set(web_local._actions()) | set(web_local.RESTORE_ACTIONS)
        for forbidden in ('launch', 'launch-default', 'authenticate-profile', 'pi-auth', 'memory-configure', 'memory-export',
                          'agent-install', 'agent-uninstall', 'setup', 'launcher-menu', 'prepare-agent'):
            self.assertNotIn(forbidden, names)
        for _, build in web_local._actions().values():
            self.assertTrue(callable(build))

    def test_csrf_is_required_on_every_post(self):
        cookie, csrf = self.session()
        body = {'action': 'team-recommend', 'params': {}}
        for token in (None, 'wrong', csrf[:-1] + ('A' if csrf[-1] != 'A' else 'B'), ''):
            response, data = self.request('POST', '/api/action', body, cookie=cookie, csrf=token)
            self.assertEqual(response.status, 403, token)
        self.assertEqual(self.request('POST', '/api/logout', {}, cookie=cookie)[0].status, 403)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.request('POST', '/api/action', body, cookie=cookie, csrf=csrf)[0].status, 200)

    def test_opening_an_agent_requires_csrf_and_same_origin(self):
        cookie, csrf = self.session()
        body = {'action': 'agent-open', 'params': {'agent': 'claude'}}
        self.assertEqual(self.request('POST', '/api/action', body, cookie=cookie)[0].status, 403)
        self.assertEqual(self.request('POST', '/api/action', body, cookie=cookie, csrf=csrf, origin='http://evil.test')[0].status, 403)
        self.assertEqual(self.calls, [])

    def test_csrf_token_is_only_given_to_a_session(self):
        response, data = self.request('GET', '/api/session')
        self.assertEqual(data, {'ok': True, 'authenticated': False})
        cookie, csrf = self.session()
        self.assertEqual(self.request('GET', '/api/session', cookie=cookie)[1]['csrf'], csrf)

    def test_busy_returns_409_and_nothing_runs(self):
        cookie, csrf = self.session()
        with lease(self.root / 'action.lock', exclusive=True):
            response, data = self.act('team-recommend', cookie=cookie, csrf=csrf)
        self.assertEqual(response.status, 409)
        self.assertFalse(data['ok'])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.act('team-recommend', cookie=cookie, csrf=csrf)[0].status, 200)

    def test_failures_are_reported_without_leaking_secrets(self):
        cookie, csrf = self.session()
        self.outcome = {'ok': False, 'message': '', 'error': 'fallo con ' + 'token' + '=abcdef123456 y ' + 'sk' + '-abcdefghijklmnopqrstuv', 'data': None}
        response, data = self.act('team-recommend', cookie=cookie, csrf=csrf)
        self.assertEqual(response.status, 200)
        self.assertFalse(data['ok'])
        self.assertNotIn('abcdef123456', data['error'])
        self.assertNotIn('sk-abcdefghijklmnopqrstuv', data['error'])

    def test_restore_needs_the_preview_token_a_listed_backup_and_confirmation(self):
        cookie, csrf = self.session()
        name = 'ai-team-memory-20260101T000000Z-aaaaaaaaaaaa.zip'
        token = 'a' * 64
        paths = {name: str(self.root / name)}
        def only_listed(value):
            if type(value) is not str or value not in paths:
                raise web_local.WebError(400, 'no listado')
            return paths[value]

        with patch.object(web_local, 'list_backups', lambda: list(paths)), patch.object(web_local, 'backup_path', only_listed):
            # sin vista previa previa → 409
            response, _ = self.act('memory-restore', {'name': name, 'token': token, 'confirm': True}, cookie=cookie, csrf=csrf)
            self.assertEqual(response.status, 409)
            # rutas libres o nombres fuera de la lista → 400
            for bad in ('/etc/passwd', '../x.zip', name + 'x', 5):
                self.assertEqual(self.act('memory-preview', {'name': bad}, cookie=cookie, csrf=csrf)[0].status, 400, bad)
            self.assertEqual(self.act('memory-preview', {'name': name, 'path': FREE_PATH}, cookie=cookie, csrf=csrf)[0].status, 400)
            self.assertEqual(self.calls, [])
            self.outcome = {'ok': True, 'message': 'Vista previa', 'error': '', 'data': {},
                            'operation': {'restorePreview': {'token': token, 'newCount': 2, 'identicalCount': 1, 'conflictCount': 0,
                                                             'projectCount': 1, 'archive': '/secret/path.zip'}}}
            response, data = self.act('memory-preview', {'name': name}, cookie=cookie, csrf=csrf)
            self.assertEqual(response.status, 200)
            self.assertEqual(self.calls[-1], ['memory-preview', paths[name]])
            self.assertEqual(data['preview'], {'token': token, 'newCount': 2, 'identicalCount': 1, 'conflictCount': 0, 'projectCount': 1})
            # sin confirmación, con otro token o con campos extra → rechazo sin ejecutar
            self.calls.clear()
            for params in ({'name': name, 'token': token, 'confirm': False}, {'name': name, 'token': token},
                           {'name': name, 'token': 'b' * 64, 'confirm': True}, {'name': name, 'token': 'zz', 'confirm': True},
                           {'name': name, 'token': token, 'confirm': True, 'projectPath': FREE_PATH}):
                response, _ = self.act('memory-restore', params, cookie=cookie, csrf=csrf)
                self.assertIn(response.status, (400, 409), params)
            self.assertEqual(self.calls, [])
            self.outcome = {'ok': True, 'message': 'Restaurado', 'error': '', 'data': {}, 'operation': None}
            response, data = self.act('memory-restore', {'name': name, 'token': token, 'confirm': True}, cookie=cookie, csrf=csrf)
            self.assertEqual(response.status, 200)
            self.assertEqual(self.calls, [['memory-restore', paths[name], token]])
            # el token se gasta: no se puede restaurar dos veces con la misma vista previa
            self.assertEqual(self.act('memory-restore', {'name': name, 'token': token, 'confirm': True}, cookie=cookie, csrf=csrf)[0].status, 409)

    def test_backup_listing_only_returns_names_of_regular_files_in_the_destination(self):
        folder = self.root / 'dest'
        folder.mkdir()
        good = 'ai-team-memory-20260101T000000Z-aaaaaaaaaaaa.zip'
        (folder / good).write_bytes(b'x')
        (folder / 'ai-team-memory-20260102T000000Z-bbbbbbbbbbbb.zip').symlink_to(folder / good)
        (folder / 'otro.zip').write_bytes(b'x')
        import harness
        import memory_backups
        with patch.object(harness, 'load_config', lambda: {}), patch.object(memory_backups, 'settings', lambda config: {}), \
                patch.object(memory_backups, '_destination', lambda settings: folder):
            self.assertEqual(web_local.list_backups(), [good])
            self.assertEqual(web_local.backup_path(good), str(folder / good))
            with self.assertRaises(web_local.WebError):
                web_local.backup_path('otro.zip')


class ShutdownTests(WebCase):
    """`stop` con una acción en curso: el harness hijo no puede sobrevivir al servidor ni al bloqueo."""

    def setUp(self):
        super().setUp()
        self.sleeper = self.root / 'sleeper.py'
        self.sleeper.write_text('import time\ntime.sleep(60)\n')
        patcher = patch.object(web_local.setup_wizard, 'HARNESS_SCRIPT', self.sleeper)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.start_server(tracked=True)  # runner real: lanza HARNESS_SCRIPT (aquí, un script que duerme)

    def wait_for_child(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with self.server._children_lock:
                children = list(self.server._children)
            if children:
                return children[0]
            time.sleep(0.05)
        self.fail('la acción no llegó a lanzar su proceso')

    def action_in_thread(self):
        cookie, csrf = self.session()
        result = {}

        def run():
            response, data = self.act('team-github', {'enabled': True}, cookie=cookie, csrf=csrf)
            result.update(status=response.status, data=data)

        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join, 15)
        return thread, result

    def test_stop_during_an_action_ends_the_child_before_the_lock_is_released(self):
        thread, result = self.action_in_thread()
        child = self.wait_for_child()
        self.assertIsNone(child.poll())
        with self.assertRaises(web_local.BusyError), lease(self.root / 'action.lock', exclusive=True):
            pass  # mientras la acción vive, nadie más la ejecuta
        self.server.shutdown_and_close()
        self.server.drain(grace=0.3)
        thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertIsNotNone(child.poll())  # el grupo del hijo terminó y ya está recogido
        self.assertEqual(self.state.busy, 0)
        self.assertFalse(result['data']['ok'])
        with lease(self.root / 'action.lock', exclusive=True):
            pass  # y solo entonces el bloqueo queda libre

    def stubborn_grandchild(self):
        """El harness lanza un nieto que ignora SIGTERM (sin el descriptor del bloqueo) y se queda dormido."""
        pidfile = self.root / 'grandchild.pid'
        self.sleeper.write_text(
            'import signal, subprocess, sys, time\n'
            'code = "import os, signal, time\\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\\n'
            f'open({str(pidfile)!r}, \'w\').write(str(os.getpid()))\\ntime.sleep(60)"\n'
            'subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,\n'
            '                 stderr=subprocess.DEVNULL, close_fds=True)\n'
            'time.sleep(60)\n')
        return pidfile

    def wait_for_pid(self, pidfile):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if pidfile.exists() and pidfile.read_text():
                pid = int(pidfile.read_text())
                self.addCleanup(self.kill_quietly, pid)
                return pid
            time.sleep(0.05)
        self.fail('el nieto no arrancó')

    @staticmethod
    def kill_quietly(pid):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)

    @staticmethod
    def is_gone(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        # en un contenedor el PID 1 no recoge zombis: un proceso muerto sigue existiendo en estado Z
        if proc_state(pid) == 'Z':
            return True
        if proc_state(pid) is not None:
            return False
        # carrera: el zombi se recogió entre os.kill y la lectura de /proc
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    @unittest.skipUnless(Path('/proc/self/stat').exists(), 'necesita /proc')
    def test_a_group_with_only_zombies_counts_as_empty(self):
        leader = subprocess.Popen(['true'], start_new_session=True)  # sin recoger: queda zombi y líder del grupo
        self.addCleanup(leader.wait)
        deadline = time.monotonic() + 10
        while proc_state(leader.pid) != 'Z':
            self.assertLess(time.monotonic(), deadline, 'el líder no pasó a zombi')
            time.sleep(0.01)
        self.assertFalse(web_local.Server._group_alive(leader.pid))

    @staticmethod
    def stat_line(name, state, pgid, threads=1):
        """Línea de /proc/<pid>/stat: tras el nombre van estado, ppid, pgrp, session y 11 campos, prioridad y nice hasta num_threads."""
        return b'4242 (' + name + b') ' + f'{state} 1 {pgid} {pgid} 0 0 0 0 0 0 0 0 0 0 0 20 0 {threads} 0'.encode()

    def fake_proc(self, stats):
        """Simula /proc: {pid: bytes de stat}; el PID propio se añade como proceso de otro grupo."""
        stats = {str(os.getpid()): self.stat_line(b'python', 'S', 1), **{str(k): v for k, v in stats.items()}}

        def read_bytes(path):
            try:
                return stats[path.parent.name]
            except KeyError:
                raise FileNotFoundError(path) from None

        return (patch.object(web_local.os, 'killpg'), patch.object(web_local.os, 'listdir', return_value=list(stats)),
                patch.object(web_local.Path, 'read_bytes', read_bytes))

    def alive_with(self, stats, pgid=4242):
        patches = self.fake_proc(stats)
        with patches[0], patches[1], patches[2]:
            return web_local.Server._group_alive(pgid)

    def test_a_process_name_that_is_not_utf8_does_not_abort_the_scan(self):
        self.assertTrue(self.alive_with({'4242': self.stat_line(b'\xff\xfe\x80', 'S', 4242)}))
        self.assertFalse(self.alive_with({'4242': self.stat_line(b'\xff\x80', 'Z', 4242)}))

    def test_a_name_with_parentheses_and_spaces_is_parsed_after_the_last_parenthesis(self):
        self.assertTrue(self.alive_with({'4242': self.stat_line(b'a) Z (b', 'S', 4242)}))

    def test_an_empty_proc_counts_the_group_as_alive(self):
        with patch.object(web_local.os, 'killpg'), patch.object(web_local.os, 'listdir', return_value=[]):
            self.assertTrue(web_local.Server._group_alive(4242))

    def test_a_zombie_leader_with_other_threads_counts_as_alive(self):
        self.assertTrue(self.alive_with({'4242': self.stat_line(b'app', 'Z', 4242, 3)}))
        self.assertFalse(self.alive_with({'4242': self.stat_line(b'app', 'Z', 4242, 1)}))

    def test_a_group_with_a_live_member_is_alive(self):
        leader = subprocess.Popen(['sleep', '30'], start_new_session=True)
        self.addCleanup(leader.wait)
        self.addCleanup(leader.kill)
        self.assertTrue(web_local.Server._group_alive(leader.pid))

    def test_stop_kills_a_grandchild_that_ignores_sigterm_before_the_lock_is_released(self):
        pid = self.wait_for_pid_after(self.stubborn_grandchild())
        self.assertFalse(self.is_gone(pid))
        with self.assertRaises(web_local.BusyError), lease(self.root / 'action.lock', exclusive=True):
            pass
        self.server.shutdown_and_close()
        self.server.drain(grace=0.3)
        self.thread.join(20)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(self.is_gone(pid))  # SIGKILL al grupo entero, no solo al líder
        self.assertEqual(self.state.busy, 0)
        with lease(self.root / 'action.lock', exclusive=True):
            pass

    def test_the_step_timeout_also_kills_a_grandchild_that_ignores_sigterm(self):
        pidfile = self.stubborn_grandchild()
        with patch.object(web_local.setup_wizard, 'STEP_TIMEOUT_SECONDS', 1), patch.object(web_local, 'TERM_WAIT', 0.3):
            thread, result = self.action_in_thread()
            pid = self.wait_for_pid(pidfile)
            thread.join(20)
        self.assertFalse(thread.is_alive())
        self.assertTrue(self.is_gone(pid))
        self.assertFalse(result['data']['ok'])
        with lease(self.root / 'action.lock', exclusive=True):
            pass

    def wait_for_pid_after(self, pidfile):
        self.thread, _ = self.action_in_thread()
        return self.wait_for_pid(pidfile)

    def test_drain_waits_for_a_short_action_without_killing_it(self):
        self.sleeper.write_text('import json\nprint(json.dumps({"ok": True, "message": "Hecho."}))\n')
        thread, result = self.action_in_thread()
        deadline = time.monotonic() + 10
        while not result and time.monotonic() < deadline and not self.state.busy:
            time.sleep(0.01)
        self.server.drain(grace=10)
        thread.join(10)
        self.assertTrue(result['data']['ok'])

    def spawn_quietly(self, command):
        with contextlib.suppress(subprocess.SubprocessError, OSError):
            self.server._spawn(command)

    def test_the_action_lock_stays_held_by_the_child_even_if_the_server_goes_away(self):
        lock = self.root / 'held.lock'
        with lease(lock, exclusive=True) as fd:
            self.server._lock_fd = fd
            thread = threading.Thread(target=self.spawn_quietly, args=([sys.executable, str(self.sleeper)],))
            thread.start()
            child = self.wait_for_child()
        self.addCleanup(lambda: child.poll() is None and (child.kill(), child.wait()))
        with self.assertRaises(web_local.BusyError), lease(lock, exclusive=True):
            pass  # el servidor soltó su descriptor, pero el hijo conserva el bloqueo
        self.server._terminate(child)
        thread.join(10)
        with lease(lock, exclusive=True):
            pass

    def test_no_new_action_starts_once_the_server_is_closing(self):
        cookie, csrf = self.session()
        self.server.closing = True
        response, data = self.act('team-github', {'enabled': True}, cookie=cookie, csrf=csrf)
        self.assertEqual((response.status, data['ok']), (503, False))
        self.assertEqual(self.server._children, set())
        self.assertEqual(self.state.busy, 0)


class DataTests(WebCase):
    def test_state_is_a_whitelisted_and_sanitized_projection(self):
        cookie, _ = self.session()
        response, data = self.request('GET', '/api/state', cookie=cookie)
        state = data['state']
        dumped = json.dumps(state)
        for hidden in ('/usr/bin/claude', '/somewhere/secret/path'):
            self.assertNotIn(hidden, dumped)
        self.assertEqual(state['agents'][0]['id'], 'claude')

    def test_sanitize_removes_secret_keys_values_and_the_home_folder(self):
        home = str(Path.home())
        raw = {'apiKey': 'sk-abcdefghijklmnopqrstuvwxyz', 'nested': [{'accessToken': 'x1', 'tokens': 5, 'ok': 'bien'}],
               'text': 'usa ghp_abcdefghijklmnopqrstuvwxyz0123 y Bearer abcdefghijklmnop', 'path': home + '/proyecto',
               'cookie': 'a=b', 'password': 'p', 'enabled': True, 'detail': 'password=hunter22'}
        clean = web_local.sanitize(raw)
        dumped = json.dumps(clean)
        for secret in ('sk-abcdef', 'ghp_abc', 'abcdefghijklmnop', 'x1', 'hunter22', 'a=b'):
            self.assertNotIn(secret, dumped)
        self.assertEqual(clean['nested'][0]['tokens'], 5)  # contadores numéricos se conservan
        self.assertEqual(clean['path'], '~/proyecto')
        self.assertTrue(clean['enabled'])

    def test_sanitize_replaces_the_home_folder_anywhere_in_the_text(self):
        home = '/home/ana'
        clean = web_local.sanitize({
            'a': 'falló al leer /home/ana/.config/x y /home/ana/.local', 'b': 'ruta=/home/ana.', 'c': 'file:///home/ana/p',
            'd': '(/home/ana)', 'e': '/home/ana', 'f': ['en /home/ana/a, luego /home/ana/b'],
            'otra': '/home/ana2/x y /srv/home/ana/x y /home/ana-x', 'sin': 'nada que ocultar'}, home)
        self.assertEqual(clean['a'], 'falló al leer ~/.config/x y ~/.local')
        self.assertEqual((clean['b'], clean['c'], clean['d'], clean['e']), ('ruta=~.', 'file://~/p', '(~)', '~'))
        self.assertEqual(clean['f'], ['en ~/a, luego ~/b'])
        self.assertEqual(clean['otra'], '/home/ana2/x y /srv/home/ana/x y /home/ana-x')  # otra carpeta: intacta
        self.assertNotIn(home + '/', json.dumps({k: v for k, v in clean.items() if k != 'otra'}))
        self.assertEqual(web_local.sanitize('/home/ana/x', '/'), '/home/ana/x')

    def test_deadlines_use_the_boottime_clock(self):
        self.assertAlmostEqual(web_local.now(), time.clock_gettime(time.CLOCK_BOOTTIME), delta=1)
        self.assertIs(web_local.WebState(CODE)._clock, web_local.now)
        with patch.object(time, 'monotonic', side_effect=AssertionError('plazo con CLOCK_MONOTONIC')):
            web_local.WebState(CODE).should_close()
            web_local.Snapshots(source=lambda: FAKE_SNAPSHOT).get()

    def test_projection_redacts_secrets_planted_in_whitelisted_fields(self):
        snapshot = json.loads(json.dumps(FAKE_SNAPSHOT))
        snapshot['agents'][0]['name'] = 'Claude sk-abcdefghijklmnopqrstuvwxyz'
        snapshot['agents'][0]['credentials'] = {'token': 'abc'}
        view = web_local.project(snapshot)
        self.assertNotIn('sk-abcdefghijklmnopqrstuvwxyz', json.dumps(view))
        self.assertNotIn('credentials', view['agents'][0])

    def test_projection_limits_design_to_its_rows_and_notice(self):
        row = {'name': 'impeccable', 'purpose': 'p', 'license': 'Apache-2.0', 'repo': 'a/b', 'commit': '1234567',
               'status': 'Conectada'}
        snapshot = dict(FAKE_SNAPSHOT, design={'rows': [dict(row, path='/srv/x')], 'notice': 'aviso', 'root': '/srv/y'})
        self.assertEqual(web_local.project(snapshot)['design'], {'rows': [row], 'notice': 'aviso'})
        self.assertEqual(web_local.project(FAKE_SNAPSHOT)['design'], {'rows': [], 'notice': ''})

    def test_real_panel_snapshot_projection_exposes_no_secret_or_local_path(self):
        import harness
        view = web_local.project(harness.panel_snapshot())
        dumped = json.dumps(view)
        self.assertNotIn(str(Path.home()), dumped)
        self.assertNotIn('translations', view)
        self.assertEqual(web_local.sanitize(view), view)
        self.assertLess(len(dumped), 60000)

    def test_i18n_table_follows_the_saved_language(self):
        config = Path(os.environ['XDG_CONFIG_HOME']) / 'omarchy-ai-team'
        config.mkdir(parents=True)
        (config / 'settings.json').write_text(json.dumps({'schemaVersion': 1, 'language': 'en'}))
        response, data = self.request('GET', '/api/i18n')
        self.assertEqual(data['language'], 'en')
        self.assertEqual(data['table']['Agentes'], 'Agents')
        (config / 'settings.json').write_text(json.dumps({'schemaVersion': 1, 'language': 'es'}))
        self.assertEqual(self.request('GET', '/api/i18n')[1]['table'], {})
        self.assertEqual(self.request('GET', '/api/i18n')[1]['language'], 'es')

    def test_server_messages_are_localized(self):
        config = Path(os.environ['XDG_CONFIG_HOME']) / 'omarchy-ai-team'
        config.mkdir(parents=True)
        (config / 'settings.json').write_text(json.dumps({'schemaVersion': 1, 'language': 'en'}))
        _, data = self.request('GET', '/api/state')
        self.assertEqual(data['error'], 'Sign in with the code.')


    def test_errors_from_run_step_follow_the_configured_language(self):
        config = Path(os.environ['XDG_CONFIG_HOME']) / 'omarchy-ai-team'
        config.mkdir(parents=True, exist_ok=True)
        settings = config / 'settings.json'
        cookie, csrf = self.session()
        for language, error, expected in (
                ('en', 'No se pudo ejecutar el subcomando: boom', 'Could not run subcommand: boom'),
                ('en', 'El subcomando terminó con salida 7.', 'The subcommand exited with code 7.'),
                ('es', 'Could not run subcommand: boom', 'No se pudo ejecutar el subcomando: boom'),
                ('en', 'Mensaje desconocido del harness', 'Mensaje desconocido del harness')):
            settings.write_text(json.dumps({'schemaVersion': 1, 'language': language}))
            self.outcome = {'ok': False, 'message': '', 'error': error, 'data': None, 'operation': None}
            _, data = self.act('team-github', {'enabled': True}, cookie=cookie, csrf=csrf)
            self.assertEqual(data['error'], expected, language)


class StaticAssetTests(unittest.TestCase):
    def test_the_page_has_no_inline_code_and_the_script_avoids_dangerous_sinks(self):
        page = (ROOT / 'web/index.html').read_text()
        self.assertEqual(re.findall(r'<script\b[^>]*>', page), ['<script src="/app.js">'])
        self.assertNotRegex(page, r'<style|\sstyle=|\son[a-z]+=|javascript:|https?://')
        script = (ROOT / 'web/app.js').read_text()
        for sink in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function', 'localStorage',
                     'sessionStorage', 'indexedDB', 'document.cookie', 'srcdoc'):
            self.assertNotIn(sink, script)
        self.assertNotRegex(script, r'https?://')
        self.assertNotRegex((ROOT / 'web/style.css').read_text(), r'@import|url\(|https?://|#[0-9a-fA-F]{3,8}\b')

    def test_the_script_labels_every_role_id_and_reloads_the_texts_after_a_language_change(self):
        import team
        script = (ROOT / 'web/app.js').read_text()
        for role in team.ALL_ROLES:
            self.assertRegex(script, rf"\b{role}: tr\('[^']+'\)", role)  # el id llega sin traducir
        self.assertIn("row(grow(roleLabel(name)", script)
        self.assertRegex(script, r"action === 'set-language' && data\.ok;\s+if \(languageChanged\) await loadTable\(\)")
        self.assertEqual(script.count("api('/api/i18n')"), 1)  # una sola carga de la tabla, reutilizada al empezar y al cambiar

    def test_every_visible_script_string_is_translated(self):
        import translation_guard
        self.assertEqual(translation_guard.check(ROOT), [])

    def test_navigation_uses_a_closed_list_of_hash_routes_and_marks_the_current_page(self):
        script = (ROOT / 'web/app.js').read_text()
        self.assertIn("const PAGES = ['portada', 'equipo', 'consumo', 'memoria', 'ajustes'];", script)
        self.assertIn('PAGES.includes(name) ? name : PAGES[0]', script)  # un # desconocido cae en la portada
        self.assertIn("state.agents.find((agent) => agent.id === sub)", script)  # el agente sale de la lista del estado
        self.assertIn("el('nav', { 'aria-label': tr('Navegación') }", script)
        self.assertIn("'aria-current': route.page === page ? 'page' : false", script)
        self.assertIn("addEventListener('hashchange'", script)
        self.assertRegex(script, r"if \(target\) target\.focus\(\)")  # el foco se recupera tras repintar
        # el hash nunca se pinta: solo se compara con la lista cerrada
        self.assertNotRegex(script, r'location\.hash[^;\n]*\b(text|href)\b')
        css = (ROOT / 'web/style.css').read_text()
        self.assertRegex(css, r'\.shell \{[^}]*grid-template-columns: 6\.5rem')  # barra lateral estrecha en ancho
        self.assertRegex(css, r'@media \(max-width: 44rem\) \{[^@]*?\bnav \{[^}]*flex-direction: row')  # fila superior en estrecho
        self.assertNotRegex(css, r'\.content \{[^}]*max-width')  # la columna toma el ancho natural de main
        self.assertRegex(css, r'\nmain \{[^}]*max-width: 46rem')
        self.assertNotRegex(css, r'(body|main) \{[^}]*min-height')  # sin altura mínima: la ventana puede ajustarse
        self.assertIn('const FIT_REM = 46;', script)  # mismo ancho que main en el CSS
        self.assertIn('(display-mode: ', script)
        self.assertIn('window.resizeTo(width, window.outerHeight)', script)
        self.assertIn('window.resizeTo(window.outerWidth, height)', script)
        self.assertNotRegex(script, r"addEventListener\('resize'")  # no reacciona a su propio resize

    @unittest.skipUnless(shutil.which('node'), 'node no está instalado')
    def test_focus_notice_and_scroll_behave_on_route_change_login_and_actions(self):
        # Ejecuta el app.js real con un DOM mínimo (tests/web_dom_check.js).
        result = subprocess.run(['node', str(ROOT / 'tests/web_dom_check.js'), str(ROOT / 'web/app.js')],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('OK', result.stdout)

    def test_the_stylesheet_supports_forced_colors_and_wraps_the_narrow_nav(self):
        css = (ROOT / 'web/style.css').read_text()
        self.assertRegex(css, r'@media \(forced-colors: active\) \{[^@]*aria-current[^@]*Highlight[^@]*HighlightText')
        self.assertRegex(css, r'@media \(forced-colors: active\) \{[^@]*aria-pressed="true"')
        self.assertRegex(css, r'@media \(max-width: 44rem\) \{[^@]*?\bnav \{[^}]*flex-wrap: wrap')
        self.assertNotRegex(css, r'overflow-x')

    def test_state_badges_carry_text_and_not_only_color(self):
        script = (ROOT / 'web/app.js').read_text()
        for kind, text in (('ok', 'Instalado'), ('warn', 'No instalado'), ('ok', 'Conectado'), ('warn', 'Pendiente'), ('bad', 'Error')):
            self.assertIn(f"badge('{kind}', tr('{text}'))", script)
        self.assertIn("el('span', { class: 'badge ' + kind, text })", script)
        css = (ROOT / 'web/style.css').read_text()
        for kind in ('ok', 'warn', 'bad'):
            self.assertRegex(css, rf'\.badge\.{kind}::before \{{ content: ')  # además del color, un glifo

    @staticmethod
    def _palettes():
        css = (ROOT / 'web/style.css').read_text()
        dark_at = css.index('@media (prefers-color-scheme: dark)')
        light_block = css[:dark_at]
        dark_block = css[dark_at:css.index('\n}\n', dark_at)]

        def rgb(value):
            if value == 'white':
                return (1.0, 1.0, 1.0)
            h, s, l = (float(n) for n in re.fullmatch(r'hsl\((\d+) (\d+)% (\d+)%\)', value).groups())
            h, s, l = h / 360, s / 100, l / 100
            q = l * (1 + s) if l < 0.5 else l + s - l * s
            p = 2 * l - q

            def channel(t):
                t %= 1
                return p + (q - p) * 6 * t if t < 1 / 6 else q if t < 1 / 2 else p + (q - p) * (2 / 3 - t) * 6 if t < 2 / 3 else p
            return (channel(h + 1 / 3), channel(h), channel(h - 1 / 3))

        light = {name: rgb(value) for name, value in re.findall(r'--([\w-]+): (hsl\([^)]*\)|white);', light_block)}
        dark = {**light, **{name: rgb(value) for name, value in re.findall(r'--([\w-]+): (hsl\([^)]*\)|white);', dark_block)}}
        return {'claro': light, 'oscuro': dark}

    @staticmethod
    def _contrast(a, b):
        def luminance(color):
            return sum(weight * (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4) for weight, c in zip((0.2126, 0.7152, 0.0722), color))
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    def test_the_palette_meets_wcag_aa_in_light_and_dark(self):
        text_pairs = [('fg', 'bg'), ('fg', 'card'), ('muted', 'bg'), ('muted', 'card'), ('fg', 'control'), ('fg', 'control-hover'),
                      ('fg', 'notice'), ('fg', 'danger'), ('on-accent', 'accent'), ('on-accent', 'accent-hover'), ('accent', 'bg'), ('accent', 'card'),
                      ('ok', 'ok-bg'), ('warn', 'warn-bg'), ('bad', 'bad-bg'), ('fg', 'line')]
        ui_pairs = [('control-border', 'bg'), ('control-border', 'card'), ('accent', 'bg'), ('bad', 'danger')]
        for scheme, palette in self._palettes().items():
            for first, second in text_pairs:
                self.assertGreaterEqual(self._contrast(palette[first], palette[second]), 4.5, f'{scheme}: {first}/{second}')
            for first, second in ui_pairs:
                self.assertGreaterEqual(self._contrast(palette[first], palette[second]), 3.0, f'{scheme}: {first}/{second}')

    def test_the_windows_launcher_opens_the_app_window_at_640_by_680_and_stays_crlf_ascii(self):
        raw = (ROOT / 'windows/ai-team-web.cmd').read_bytes()
        raw.decode('ascii')
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        lines = [line for line in raw.decode().split('\r\n') if '--app=%URL%' in line]
        self.assertEqual(len(lines), 1)
        self.assertIn('--window-size=640,680', lines[0])

    def test_the_windows_launcher_installs_wsl_only_after_a_yes_and_never_runs_sudo(self):
        lines = (ROOT / 'windows/ai-team-web.cmd').read_bytes().decode('ascii').split('\r\n')
        offers = [i for i, line in enumerate(lines) if line.startswith('"%CHOICE%" /c SN ')]
        self.assertEqual(len(offers), 2)
        for i in offers:
            self.assertEqual(lines[i + 1], 'if not "%errorlevel%"=="1" goto end')
        elevated = [i for i, line in enumerate(lines) if 'RunAs' in line]
        self.assertEqual(len(elevated), 1)
        self.assertIn("'--install','-d','Ubuntu-24.04'", lines[elevated[0]])
        self.assertLess(offers[0], elevated[0])
        self.assertLess(lines.index('if "%MODE%"=="stop" goto end'), offers[0])
        self.assertLess(offers[1], lines.index('"%WSLEXE%" --install -d Ubuntu-24.04'))
        # A too old Python has its own exit code, so only that case gets the offer.
        self.assertIn('if "%errorlevel%"=="7" goto oldpy', lines)
        self.assertEqual(sum(line.count('exit 7;') for line in lines), 1)
        for target in re.findall(r'\bgoto (\w+)', '\n'.join(lines)):
            self.assertIn(f':{target}', lines)
        # sudo only shows up as text: comments, echo lines and quoted bash strings.
        for line in lines:
            if not line.startswith(('rem ', 'echo ')):
                self.assertNotRegex(re.sub(r"'[^']*'", '', line), r'\bsudo\b')

    def test_the_windows_launcher_refreshes_only_a_tarball_install_and_keeps_it_on_failure(self):
        lines = (ROOT / 'windows/ai-team-web.cmd').read_bytes().decode('ascii').split('\r\n')
        sets = [line for line in lines if line.startswith('set "P1=')]
        snippet = ' '.join(line[len('set "P1='):-1].removeprefix('%P1% ').replace('%PB%', '') for line in sets)
        self.assertNotIn('"', snippet)
        self.assertNotIn('%', snippet)
        self.assertNotRegex(re.sub(r"'[^']*'", '', snippet), r'\bsudo\b')
        guard = 'if [ -x $d/bin/ai-team ] && [ ! -L $d ] && [ ! -e $d/.git ]; then'
        self.assertIn(guard, snippet)
        update = snippet[snippet.index(guard):snippet.index('command -v ai-team >/dev/null 2>&1 && exit 0;')]
        self.assertIn('curl -fsSL --connect-timeout 15 --max-time 60 ', update)
        self.assertIn('mv -T $d $d.old.$$', update)
        self.assertIn('mv -T $d.old.$$ $d', update)
        self.assertIn('could not check for updates', update)
        self.assertNotRegex(update, r'\bexit\b')


class ProcessTests(unittest.TestCase):
    """Servidor real en otro proceso, con HOME/XDG temporales."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        state_confinement.isolate_env(self, self.root)
        self.addCleanup(self.cleanup_server)

    def cleanup_server(self):
        with contextlib.suppress(Exception):  # limpieza de la prueba
            web_local.stop()

    def start(self, **kwargs):
        info, code = web_local.start(**kwargs)
        self.assertTrue(code)
        return info, code

    def http(self, info, method, path, body=None, cookie=None, csrf=None):
        connection = http.client.HTTPConnection('127.0.0.1', info['port'], timeout=10)
        headers = {'Host': f"127.0.0.1:{info['port']}", 'Origin': f"http://127.0.0.1:{info['port']}"}
        if cookie:
            headers['Cookie'] = f"{web_local.COOKIE}_{info['port']}={cookie}"
        if csrf:
            headers['X-CSRF-Token'] = csrf
        payload = json.dumps(body).encode() if body is not None else None
        if payload:
            headers['Content-Type'] = 'application/json'
        try:
            connection.request(method, path, payload, headers)
            response = connection.getresponse()
            return response, json.loads(response.read() or b'null')
        finally:
            connection.close()

    @staticmethod
    def alive(pid):
        return web_local._is_ours(pid)

    def test_start_serve_login_stop_leaves_nothing_behind(self):
        info, code = self.start()
        pid, port = info['pid'], info['port']
        self.assertTrue(self.alive(pid))
        self.assertEqual(listening_addresses(port), ['0100007F'])
        # el código nunca está en argv, entorno ni archivos
        plain = code.encode()
        self.assertNotIn(plain, Path(f'/proc/{pid}/cmdline').read_bytes())
        self.assertNotIn(plain, Path(f'/proc/{pid}/environ').read_bytes())
        for path in (self.root).rglob('*'):
            if path.is_file():
                self.assertNotIn(plain, path.read_bytes(), str(path))
        # sin código no hay acceso; con él, sesión
        self.assertEqual(self.http(info, 'GET', '/api/state')[0].status, 401)
        response, data = self.http(info, 'POST', '/api/login', {'code': code})
        self.assertEqual(response.status, 200, data)
        cookie = response.getheader('Set-Cookie').split(';')[0].partition('=')[2]
        self.assertEqual(self.http(info, 'GET', '/api/session', cookie=cookie)[1]['authenticated'], True)
        self.assertEqual(web_local.read_info()['pid'], pid)
        # un segundo start no abre otro servidor ni da otro código
        again, new_code = web_local.start()
        self.assertEqual((again['pid'], new_code), (pid, None))
        self.assertTrue(web_local.stop())
        self.assertFalse(self.alive(pid))
        with self.assertRaises(OSError):
            socket.create_connection(('127.0.0.1', port), timeout=1)
        self.assertIsNone(web_local.read_info())
        self.assertFalse((web_local.runtime_dir() / 'server.json').exists())
        self.assertFalse(web_local.stop())

    def test_a_restart_does_not_resurrect_old_sessions(self):
        info, code = self.start()
        response, _ = self.http(info, 'POST', '/api/login', {'code': code})
        cookie = response.getheader('Set-Cookie').split(';')[0].partition('=')[2]
        web_local.stop()
        info2, code2 = self.start()
        self.assertEqual(self.http(info2, 'GET', '/api/session', cookie=cookie)[1]['authenticated'], False)
        self.assertNotEqual(code, code2)

    def test_closes_by_itself_after_inactivity(self):
        info, code = self.start(idle_seconds=2)
        self.http(info, 'POST', '/api/login', {'code': code})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and self.alive(info['pid']):
            try:
                os.waitpid(info['pid'], os.WNOHANG)
            except ChildProcessError:
                pass
            time.sleep(0.2)
        self.assertFalse(self.alive(info['pid']))
        self.assertIsNone(web_local.read_info())

    def test_closes_when_the_code_expires_unused(self):
        info, _ = self.start(code_ttl=1)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and self.alive(info['pid']):
            try:
                os.waitpid(info['pid'], os.WNOHANG)
            except ChildProcessError:
                pass
            time.sleep(0.2)
        self.assertFalse(self.alive(info['pid']))

    def test_status_never_deletes_what_a_concurrent_start_just_published(self):
        directory = web_local.runtime_dir()
        directory.mkdir(parents=True, mode=0o700)
        info_path = directory / 'server.json'
        info_path.write_text(json.dumps({'pid': 2 ** 22 + 1, 'port': 1}))  # resto de un servidor anterior
        fresh = json.dumps({'pid': os.getpid(), 'port': 4242, 'startedAt': 1})

        def start_publishes_while_status_checks(pid):
            web_local.atomic_files.atomic_write(info_path, fresh)  # start publica entre la lectura y la comprobación
            return False

        with patch.object(web_local, '_is_ours', side_effect=start_publishes_while_status_checks):
            self.assertIsNone(web_local.read_info())
        self.assertEqual(info_path.read_text(), fresh)

    def test_status_leaves_a_stale_file_and_stop_cleans_it_under_the_lock(self):
        directory = web_local.runtime_dir()
        directory.mkdir(parents=True, mode=0o700)
        info_path = directory / 'server.json'
        info_path.write_text(json.dumps({'pid': 2 ** 22 + 1, 'port': 1}))
        self.assertIsNone(web_local.read_info())
        self.assertTrue(info_path.exists())  # estado solo de lectura
        with lease(directory / 'control.lock', exclusive=True), self.assertRaises(web_local.BusyError):
            web_local.stop()  # con start/stop en curso, stop no toca nada
        self.assertTrue(info_path.exists())
        self.assertFalse(web_local.stop())
        self.assertFalse(info_path.exists())

    def test_a_failed_publication_does_not_leave_an_orphan_server(self):
        children = []
        real_popen = subprocess.Popen

        def recording(*args, **kwargs):
            children.append(real_popen(*args, **kwargs))
            return children[-1]

        with patch.object(web_local.subprocess, 'Popen', side_effect=recording), \
                patch.object(web_local.atomic_files, 'atomic_write', side_effect=OSError('disco lleno')):
            with self.assertRaises(OSError):
                web_local.start()
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll())  # matado y recogido
        self.assertFalse(web_local._is_ours(children[0].pid))
        self.assertIsNone(web_local.read_info())

    def test_stop_never_signals_an_unrelated_process(self):
        sleeper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])  # noqa: S603
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)  # se mata y se recoge: sin ResourceWarning
        directory = web_local.runtime_dir()
        directory.mkdir(parents=True, mode=0o700)
        (directory / 'server.json').write_text(json.dumps({'pid': sleeper.pid, 'port': 1}))
        self.assertFalse(web_local.stop())
        self.assertIsNone(sleeper.poll())

    def test_cli_commands_through_harness_and_the_wrapper(self):
        environment = {**os.environ, 'LC_ALL': 'es_ES.UTF-8'}
        for command in ([sys.executable, str(ROOT / 'backend/harness.py')], [str(ROOT / 'bin/ai-team')]):
            done = subprocess.run([*command, 'web', 'status'], capture_output=True, text=True, env=environment, timeout=60, check=False)  # noqa: S603
            self.assertEqual((done.returncode, done.stdout.strip()), (3, 'Parado.'), done)
        self.assertTrue(os.access(ROOT / 'bin/ai-team', os.X_OK))

    def test_a_web_change_is_seen_by_the_cli_and_the_panel_snapshot(self):
        import harness
        # A swayshellctl on PATH would make the CLI `status` below start the real usage writer unit.
        path = patch.dict(os.environ, {'PATH': '/usr/bin'})
        path.start()
        self.addCleanup(path.stop)
        state = web_local.WebState(CODE)
        listener = web_local.make_listener()
        server = web_local.Server(listener, state, lock_path=self.root / 'action.lock',
                                  snapshots=web_local.Snapshots(sessions=lambda rows: {}))  # runner real: harness.py; nunca las CLI de sesión
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        info = {'port': server.server_address[1]}
        response, _ = self.http(info, 'POST', '/api/login', {'code': CODE})
        cookie = response.getheader('Set-Cookie').split(';')[0].partition('=')[2]
        csrf = self.http(info, 'GET', '/api/session', cookie=cookie)[1]['csrf']
        response, data = self.http(info, 'POST', '/api/action', {'action': 'team-github', 'params': {'enabled': True}}, cookie=cookie, csrf=csrf)
        self.assertEqual((response.status, data['ok']), (200, True), data)
        self.assertTrue(data['state']['team']['githubFlow'])
        done = subprocess.run([sys.executable, str(ROOT / 'backend/harness.py'), 'status'], capture_output=True, text=True, timeout=120, check=False)  # noqa: S603
        self.assertTrue(json.loads(done.stdout)['data']['team']['githubFlow'])
        settings_path = Path(os.environ['XDG_CONFIG_HOME']) / 'omarchy-ai-team/settings.json'
        settings = json.loads(settings_path.read_text())
        self.assertIs(settings['githubFlow'], True)  # lo mismo que lee el panel
        self.assertTrue(web_local.project(harness.panel_snapshot())['team']['githubFlow'])
        # y de vuelta: un cambio hecho por la CLI se ve en la web
        subprocess.run([sys.executable, str(ROOT / 'backend/harness.py'), 'team-github', 'false'], capture_output=True, text=True, timeout=120, check=True)  # noqa: S603
        server.snapshots.invalidate()
        self.assertFalse(self.http(info, 'GET', '/api/state', cookie=cookie)[1]['state']['team']['githubFlow'])
        # los interruptores de especialidad y pruebas solo conmutan su clave; no lanzan agentes
        for action, key in (('team-specialty', 'specialtyPrompts'), ('team-tested', 'testedEnabled')):
            for value in (True, False):
                response, data = self.http(info, 'POST', '/api/action', {'action': action, 'params': {'enabled': value}}, cookie=cookie, csrf=csrf)
                self.assertEqual((response.status, data['ok']), (200, True), data)
                self.assertIs(data['state']['team'][key], value)
                self.assertIs(json.loads(settings_path.read_text())[key], value)
        response, data = self.http(info, 'POST', '/api/action', {'action': 'team-tested', 'params': {'enabled': 'true'}}, cookie=cookie, csrf=csrf)
        self.assertNotEqual(response.status, 200)


class ServeSocketTests(unittest.TestCase):
    """WSL1 puede rechazar SO_PROTOCOL: serve() debe pasar familia, tipo y protocolo explícitos."""

    def test_serve_adopts_fd_with_explicit_family_type_and_proto(self):
        calls = []
        self.addCleanup(os.umask, os.umask(0o022))  # serve() hace os.umask(0o077)

        class Stop(Exception):
            pass

        def fake_socket(family=-1, type=-1, proto=-1, fileno=None):
            calls.append((family, type, proto, fileno))
            if -1 in (family, type, proto):
                raise OSError(92, 'Protocol not available')  # lo que hace WSL1 al autodetectar
            raise Stop

        with patch.object(web_local.socket, 'socket', fake_socket), \
                patch.object(web_local.sys, 'stdin', io.StringIO('codigo-sintetico\n')):
            with self.assertRaises(Stop):
                web_local.serve(7, 60, 60)
        self.assertEqual(calls, [(socket.AF_INET, socket.SOCK_STREAM, 0, 7)])


class LoginTests(WebCase):
    """Inicio de sesión de Codex y estado de sesión; siempre con un `codex` falso, nunca el binario real."""

    def setUp(self):
        super().setUp()
        self.fake = FakeCodex(self.root / 'fakebin')
        self.cookie, self.csrf = self.session()  # el código es de un solo uso: la sesión vale para los servidores siguientes
        self.restart()

    def restart(self, **kwargs):
        logins = agent_login.Logins(resolve=lambda: str(self.fake.binary), **kwargs)
        self.addCleanup(logins.stop)
        self.start_server(logins=logins)
        return logins

    def start(self, confirm=False, **kwargs):
        kwargs.setdefault('cookie', self.cookie)
        kwargs.setdefault('csrf', self.csrf)
        return self.act('agent-login-start', {'agent': 'codex', 'confirm': confirm}, **kwargs)

    def cancel(self, **kwargs):
        kwargs.setdefault('cookie', self.cookie)
        kwargs.setdefault('csrf', self.csrf)
        return self.act('agent-login-cancel', {}, **kwargs)

    def current(self, cookie=None):
        response, data = self.request('GET', '/api/state', cookie=cookie or self.cookie)
        self.assertEqual(response.status, 200, data)
        return data['login']

    def wait_for(self, phases, cookie=None, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            view = self.current(cookie)
            if view and view['phase'] in phases:
                return view
            time.sleep(0.05)
        self.fail(f'fase {self.current(cookie)} no está en {phases}')

    def all_dead(self):
        return not any(alive(pid) for pid in self.fake.pids())

    def other_session(self):
        sid = 'B' * 43
        self.state._sessions[sid] = {'csrf': 'C' * 43, 'created': self.clock(), 'last': self.clock()}
        return sid, 'C' * 43

    def test_start_runs_the_exact_argv_and_shows_only_phase_url_and_code(self):
        response, data = self.start()
        self.assertEqual(response.status, 200, data)
        view = self.wait_for(('waiting',))
        self.assertEqual(view, {'agent': 'codex', 'phase': 'waiting', 'url': 'https://auth.openai.com/codex/device', 'code': DEVICE_CODE})
        self.assertEqual(self.fake.argv(), ["['login', 'status']", "['login', '--device-auth']"])
        self.assertEqual(self.calls, [])  # no pasa por la tabla de acciones ni por el ejecutor

    def test_it_needs_a_session_and_the_csrf_token(self):
        self.assertEqual(self.start(cookie='A' * 43, csrf='X' * 43)[0].status, 401)
        self.assertEqual(self.act('agent-login-start', {'agent': 'codex', 'confirm': False}, cookie='', csrf='')[0].status, 401)
        self.assertEqual(self.act('agent-login-cancel', {}, cookie='', csrf='')[0].status, 401)
        self.assertEqual(self.start(csrf='X' * 43)[0].status, 403)
        self.assertEqual(self.cancel(csrf='X' * 43)[0].status, 403)
        self.assertEqual(self.act('agent-login-start', {'agent': 'codex', 'confirm': False}, cookie=self.cookie, csrf='')[0].status, 403)
        self.assertEqual(self.fake.argv(), [])

    def test_parameters_are_validated(self):
        for name, params in (('agent-login-start', {'agent': 'claude', 'confirm': False}), ('agent-login-start', {'agent': 'codex'}),
                             ('agent-login-start', {'agent': 'codex', 'confirm': 'yes'}),
                             ('agent-login-start', {'agent': 'codex', 'confirm': False, 'extra': 1}),
                             ('agent-login-start', {'agent': 'codex-2', 'confirm': False}), ('agent-login-cancel', {'x': 1})):
            self.assertEqual(self.act(name, params, cookie=self.cookie, csrf=self.csrf)[0].status, 400, (name, params))
        self.assertEqual(self.fake.argv(), [])

    def test_a_second_job_is_a_409_and_launches_nothing(self):
        self.assertEqual(self.start()[0].status, 200)
        self.wait_for(('waiting',))
        response, data = self.start(confirm=True)
        self.assertEqual(response.status, 409)
        self.assertEqual(self.fake.argv().count("['login', '--device-auth']"), 1)
        self.assertNotIn(DEVICE_CODE, json.dumps(data))

    def test_another_web_session_neither_sees_nor_stops_the_job(self):
        self.start()
        self.wait_for(('waiting',))
        sid, csrf = self.other_session()
        self.assertIsNone(self.current(sid))
        response, data = self.start(cookie=sid, csrf=csrf)
        self.assertEqual(response.status, 409)
        self.assertNotIn(DEVICE_CODE, json.dumps(data))
        response, data = self.cancel(cookie=sid, csrf=csrf)
        self.assertEqual(response.status, 200)
        self.assertIsNone(data['login'])
        self.assertNotIn(DEVICE_CODE, json.dumps(data))
        self.assertEqual(self.current()['phase'], 'waiting')
        self.assertFalse(self.all_dead())

    def test_the_code_is_not_in_the_state_of_other_sessions_even_through_the_shared_cache(self):
        self.start()
        self.wait_for(('waiting',))
        sid, _ = self.other_session()
        data = self.request('GET', '/api/state', cookie=sid)[1]
        self.assertNotIn(DEVICE_CODE, json.dumps(data))
        self.assertNotIn('auth.openai.com', json.dumps(data))

    def test_cancel_ends_the_job_and_every_process(self):
        self.start()
        self.wait_for(('waiting',))
        self.assertEqual(len(self.fake.pids()), 2)
        response, data = self.cancel()
        self.assertEqual(response.status, 200)
        self.assertEqual(data['login']['phase'], 'cancelled')
        self.assertEqual(set(data['login']), {'agent', 'phase', 'message'})
        self.assertNotIn(DEVICE_CODE, json.dumps(data))
        self.assertTrue(self.all_dead())
        self.assertIsNone(self.cancel()[1]['login'])  # al reconocerlo se olvida
        self.assertEqual(self.start()[0].status, 200)  # y se puede volver a empezar

    def test_the_job_expires_and_leaves_no_process(self):
        self.restart(ttl=0.5)
        self.start()
        view = self.wait_for(('waiting', 'expired'))
        view = self.wait_for(('expired',))
        self.assertEqual(set(view), {'agent', 'phase', 'message'})
        self.assertTrue(view['message'])
        self.assertTrue(self.all_dead())

    def test_an_approved_login_ends_done(self):
        self.start()
        self.wait_for(('waiting',))
        self.fake.set('approve', 0)
        view = self.wait_for(('done', 'failed'))
        self.assertEqual(view['phase'], 'done')
        self.assertNotIn('url', view)
        self.assertNotIn('code', view)
        self.assertTrue(self.all_dead())

    def test_exit_zero_without_a_confirmed_session_is_a_failure(self):
        self.fake.set('mode', 'exit0')
        self.start()
        self.assertEqual(self.wait_for(('failed', 'done'))['phase'], 'failed')
        self.assertTrue(self.all_dead())

    def test_a_failing_process_ends_failed(self):
        self.start()
        self.wait_for(('waiting',))
        self.fake.set('approve', 7)
        self.assertEqual(self.wait_for(('failed', 'done'))['phase'], 'failed')

    def test_unexpected_output_fails_with_the_manual_command_and_never_echoes_it(self):
        for mode in ('badhost', 'badscheme', 'userinfo', 'badport', 'badpath', 'brokencode', 'nocode'):
            self.fake.set('mode', mode)
            self.assertEqual(self.start()[0].status, 200, mode)
            view = self.wait_for(('failed',))
            data = self.request('GET', '/api/state', cookie=self.cookie)[1]
            self.assertEqual(view['command'], 'codex login --device-auth', mode)
            self.assertEqual(set(view), {'agent', 'phase', 'message', 'command'}, mode)
            text = json.dumps(data)
            for leaked in ('evil', 'LEAKME', 'lower-case', 'auth.openai.com', DEVICE_CODE, 'user@', '8443', 'Welcome'):
                self.assertNotIn(leaked, text, (mode, leaked))
            self.assertTrue(self.all_dead(), mode)
            self.cancel()  # lo reconoce y lo olvida

    def test_an_existing_session_asks_for_confirmation_before_replacing_it(self):
        self.fake.set('status_code', 0)
        response, data = self.start()
        self.assertEqual(response.status, 409)
        self.assertTrue(data['needsConfirm'])
        self.assertEqual(self.fake.argv(), ["['login', 'status']"])  # no se lanzó device-auth
        self.assertIsNone(self.current())
        self.assertEqual(self.start(confirm=True)[0].status, 200)
        self.assertEqual(self.wait_for(('waiting',))['phase'], 'waiting')

    def test_without_the_cli_there_is_a_409(self):
        logins = agent_login.Logins(resolve=lambda: '')
        self.addCleanup(logins.stop)
        self.start_server(logins=logins)
        response, data = self.start()
        self.assertEqual(response.status, 409)
        self.assertNotIn('needsConfirm', data)

    def test_logging_out_kills_the_job(self):
        self.start()
        self.wait_for(('waiting',))
        response, _ = self.request('POST', '/api/logout', {}, cookie=self.cookie, csrf=self.csrf)
        self.assertEqual(response.status, 200)
        self.assertTrue(self.all_dead())

    def test_closing_the_server_kills_the_job(self):
        self.start()
        self.wait_for(('waiting',))
        self.server.shutdown()
        self.server.server_close()
        self.assertTrue(self.all_dead())

    def test_the_code_is_never_printed_nor_written_to_disk(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.start()
            self.wait_for(('waiting',))
            self.cancel()
        self.assertNotIn(DEVICE_CODE, out.getvalue() + err.getvalue())
        for path in self.root.rglob('*'):
            if path.is_file() and not path.is_relative_to(self.root / 'fakebin'):
                data = path.read_bytes()
                self.assertNotIn(DEVICE_CODE.encode(), data, path)
                self.assertNotIn(b'auth.openai.com', data, path)

    def test_the_state_projection_adds_the_session_and_never_the_binary(self):
        snapshots = web_local.Snapshots(source=lambda: FAKE_SNAPSHOT, sessions=lambda agents: {'claude': 'signed-in'})
        self.start_server(snapshots=snapshots)
        agents = self.request('GET', '/api/state', cookie=self.cookie)[1]['state']['agents']
        self.assertEqual([item['session'] for item in agents], ['signed-in'])
        self.assertNotIn('binary', agents[0])
        self.assertEqual(web_local.project(FAKE_SNAPSHOT)['agents'][0]['session'], 'unknown')
        self.assertEqual(web_local.project(FAKE_SNAPSHOT, {'claude': 'signed-out'})['agents'][0]['session'], 'signed-out')

    def test_fresh_state_requests_ask_the_sessions_again(self):
        calls = []
        snapshots = web_local.Snapshots(source=lambda: FAKE_SNAPSHOT, ttl=3600, sessions=lambda rows: calls.append(1) or {})
        self.start_server(snapshots=snapshots)
        self.request('GET', '/api/state', cookie=self.cookie)
        self.request('GET', '/api/state', cookie=self.cookie)
        self.assertEqual(len(calls), 1)  # la caída breve sirve la segunda
        with patch.object(agent_login, 'invalidate') as invalidate:
            self.assertEqual(self.request('GET', '/api/state?fresh=1', cookie=self.cookie)[0].status, 200)
        invalidate.assert_called_once()
        self.assertEqual(len(calls), 2)

    def test_a_hung_session_query_does_not_hold_the_snapshot_lock(self):
        release, entered = threading.Event(), threading.Event()

        def slow(rows):
            entered.set()
            release.wait(10)
            return {}
        snapshots = web_local.Snapshots(source=lambda: FAKE_SNAPSHOT, sessions=slow)
        thread = threading.Thread(target=snapshots.get)
        thread.start()
        self.assertTrue(entered.wait(5))
        try:
            self.assertTrue(snapshots._lock.acquire(timeout=1), 'el lock sigue libre mientras espera a la CLI')
            snapshots._lock.release()
        finally:
            release.set()
            thread.join(10)

    def test_start_after_logout_is_refused_with_401(self):
        logins = self.restart()
        sid = next(iter(self.state._sessions))
        logins.release(sid)  # el cierre de sesión llegó entre la comprobación de la cookie y el inicio
        response, data = self.start()
        self.assertEqual(response.status, 401, data)
        self.assertTrue(self.all_dead())

    def test_an_injected_snapshot_source_never_runs_the_real_session_commands(self):
        calls = []
        with patch.object(agent_login, 'session_states', lambda rows: calls.append(rows) or {}):
            snapshots = web_local.Snapshots(source=lambda: FAKE_SNAPSHOT)
            self.assertEqual(snapshots.get()['agents'][0]['session'], 'unknown')
        self.assertEqual(calls, [])

    def test_the_login_actions_stay_out_of_the_command_table(self):
        for name in ('agent-login-start', 'agent-login-cancel'):
            self.assertNotIn(name, web_local._actions())
            self.assertIn(name, web_local.LOGIN_ACTIONS)


if __name__ == '__main__':
    unittest.main()
