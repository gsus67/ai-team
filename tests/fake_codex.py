"""Un `codex` falso para las pruebas del inicio de sesión: datos sintéticos, nunca el binario real.

Vive en su propia carpeta (fuera de HOME/XDG de la prueba). Su comportamiento se elige con archivos junto al script:
`status_code` (salida de `login status`), `status_sleep` (segundos que tarda en responder), `status_spawn` (deja un nieto
vivo en su grupo, con su pid en `status_pids.log`), `mode` (qué imprime `login --device-auth`) y `approve` (la persona aprueba:
contiene el código de salida con el que termina; antes escribe `status_after` en `status_code`).
"""
import ast
import os
from pathlib import Path
import stat
import sys

CODE = 'ABCD' + '-' + '12345'  # sintético; el script lo arma por partes para que no aparezca literal en su fuente
SCRIPT = f'''#!{sys.executable}
import os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
def read(name, default=''):
    try:
        return open(os.path.join(here, name)).read().strip()
    except OSError:
        return default
with open(os.path.join(here, 'argv.log'), 'a') as log:
    log.write(repr(sys.argv[1:]) + '\\n')
with open(os.path.join(here, 'env.log'), 'a') as log:
    log.write(repr((os.environ.get('CODEX_HOME'), os.environ.get('CLAUDE_CONFIG_DIR'))) + '\\n')
args = sys.argv[1:]
if args == ['login', 'status']:
    if os.path.exists(os.path.join(here, 'status_spawn')):
        with open(os.path.join(here, 'status_pids.log'), 'a') as pids:
            pids.write(str(subprocess.Popen(['sleep', '300']).pid) + '\\n')
    time.sleep(float(read('status_sleep', '0')))
    sys.exit(int(read('status_code', '1')))
if args != ['login', '--device-auth']:
    sys.exit(64)
mode = read('mode', 'ok')
grandchild = subprocess.Popen(['sleep', '300'])  # un nieto en el mismo grupo de procesos
with open(os.path.join(here, 'pids.log'), 'a') as pids:
    pids.write(str(os.getpid()) + '\\n' + str(grandchild.pid) + '\\n')
code = 'AB' + 'CD-' + '12345'
def say(text):
    print(text, flush=True)
say('Welcome to Codex [v0.0.0]')
say('')
url = {{'badhost': 'https://auth.openai.com.evil.test/codex/device', 'badscheme': 'http://auth.openai.com/codex/device',
        'userinfo': 'https://user@auth.openai.com/codex/device', 'badport': 'https://auth.openai.com:8443/codex/device',
        'badpath': 'https://auth.openai.com/other'}}.get(mode, 'https://auth.openai.com/codex/device')
say('1. Open this link in your browser and sign in to your account')
say('   \\x1b[94m' + url + '\\x1b[0m')
say('')
say('2. Enter this one-time code (expires in 15 minutes)')
if mode == 'brokencode':
    say('   \\x1b[94mlower-case-LEAKME\\x1b[0m')
elif mode == 'nocode':
    say('Continue only if you started this login in Codex.')
else:
    say('   \\x1b[94m' + code + '\\x1b[0m')
if mode == 'exit0':
    sys.exit(0)
while True:
    if os.path.exists(os.path.join(here, 'approve')):
        open(os.path.join(here, 'status_code'), 'w').write(read('status_after', '0'))
        sys.exit(int(read('approve', '0')))
    time.sleep(0.05)
'''


class FakeCodex:
    def __init__(self, directory):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.binary = self.dir / 'codex'
        self.binary.write_text(SCRIPT)
        self.binary.chmod(self.binary.stat().st_mode | stat.S_IXUSR)

    def set(self, name, value):
        (self.dir / name).write_text(str(value))

    def argv(self):
        path = self.dir / 'argv.log'
        return path.read_text().splitlines() if path.exists() else []

    def envs(self):
        """(CODEX_HOME, CLAUDE_CONFIG_DIR) que recibió cada ejecución."""
        path = self.dir / 'env.log'
        return [ast.literal_eval(line) for line in path.read_text().splitlines()] if path.exists() else []

    def status_pids(self):
        path = self.dir / 'status_pids.log'
        return [int(line) for line in path.read_text().split()] if path.exists() else []

    def pids(self):
        path = self.dir / 'pids.log'
        return [int(line) for line in path.read_text().split()] if path.exists() else []


def alive(pid):
    """¿Sigue ejecutándose el proceso? Un zombi (sin recoger por un PID 1 perezoso) no cuenta."""
    try:
        state = Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[0]
    except (OSError, IndexError):
        return False
    return state != 'Z'
