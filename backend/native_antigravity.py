"""Native Antigravity CLI integration."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import time

from i18n import tr
from native_plugins import PluginError


class AntigravityError(PluginError):
    pass


UNSUPPORTED = tr('Antigravity no admite este componente en esta versión. No se escribió ninguna configuración.')
COMPONENTS = ('memory', 'superpowers', 'local-tools', 'team', 'design')
EFFORTS = ('low', 'medium', 'high', 'xhigh')
FALLBACK_MODELS = [
    {'id': 'gemini-4-neon', 'efforts': list(EFFORTS)},
    {'id': 'gemini-4-carbon', 'efforts': list(EFFORTS[:-1])},
    {'id': 'gemini-4-hydrogen', 'efforts': list(EFFORTS)},
]
MODEL_TIMEOUT = 15
USAGE_TIMEOUT = 15
CLI_OUTPUT_LIMIT = 64 * 1024
MAX_DENIED_NAMES = 5
MAX_DENIED_NAME_LEN = 40
_MODEL_ID = r'[a-z0-9][a-z0-9.-]{0,63}'
_EXCLUDED = ('claude-', 'gemini-pro-orchestrator')
_USAGE_GROUPS = ('Gemini Models', 'Claude and GPT models')
_USAGE_WINDOWS = {
    '5h': '5h', '5-hour': '5h', '5 hours': '5h', 'five hour limit remaining': '5h',
    'weekly': 'Weekly (7-day)', 'weekly (7-day)': 'Weekly (7-day)',
    'weekly limit remaining': 'Weekly (7-day)',
}


def home():
    return Path.home() / '.gemini' / 'antigravity-cli'


def _valid_model(value):
    return re.fullmatch(_MODEL_ID, value) and not value.startswith(_EXCLUDED)


def model_id(family, effort):
    value = f'{family}-{effort}'
    if not family or effort not in EFFORTS or not _valid_model(value):
        raise AntigravityError(tr('El identificador del modelo de Antigravity no es válido.'))
    return value


def parse_models(text):
    models = {}
    for line in text.splitlines():
        match = re.fullmatch(rf'({_MODEL_ID})\t[^\t\n]{{1,80}}', line)
        if not match or not _valid_model(match[1]):
            continue
        family, _, effort = match[1].rpartition('-')
        if family and effort in EFFORTS:
            models.setdefault(family, {})[effort] = None
    return [{'id': family, 'efforts': list(efforts)} for family, efforts in models.items()]


def _read_cli(binary, command, timeout):
    deadline = time.monotonic() + timeout
    output = bytearray()
    try:
        with subprocess.Popen([binary, command], cwd=Path.home(),  # noqa: S603 -- detected native CLI, fixed subcommand
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    while len(output) <= CLI_OUTPUT_LIMIT:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            return ''
                        chunk = os.read(child.stdout.fileno(), CLI_OUTPUT_LIMIT + 1 - len(output))
                        if not chunk:
                            break
                        output.extend(chunk)
                if len(output) > CLI_OUTPUT_LIMIT or child.wait(timeout=max(0, deadline - time.monotonic())):
                    return ''
            finally:
                if child.poll() is None:
                    child.kill()
        return output.decode('utf-8')
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return ''


def fetch_models(binary):
    models = parse_models(_read_cli(binary, 'models', MODEL_TIMEOUT))
    if not models:
        raise AntigravityError(tr('No se pudo consultar el catálogo de Antigravity.'))
    return models


def parse_usage(text):
    limits = []
    for line in text.splitlines():
        fields = line.split('\t')
        if len(fields) != 4:
            continue
        group, label, remaining, reset = fields
        window = _USAGE_WINDOWS.get(label.casefold())
        if group not in _USAGE_GROUPS or not window or not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]+)?%?', remaining):
            continue
        percent = float(remaining.removesuffix('%'))
        if percent > 100:
            continue
        if reset:
            try:
                datetime.fromisoformat(reset.replace('Z', '+00:00'))
            except ValueError:
                continue
        limits.append({'label': f'{group} · {window}', 'percent': 1 - percent / 100, 'resetsAt': reset})
    return limits


def fetch_usage(binary):
    return parse_usage(_read_cli(binary, 'usage', USAGE_TIMEOUT))


def inspect_component(component, receipt=None):
    return {'id': component, 'installed': False, 'enabled': False, 'verified': False, 'version': '',
            'detail': UNSUPPORTED, 'unsupported': True}


def apply_component(component, binary, action, receipt=None):
    raise AntigravityError(UNSUPPORTED)


def list_models(config):
    return config.get('teamModels', {}).get('antigravity') or FALLBACK_MODELS


def read_result(text):
    """Read the native envelope. The task response never classifies CLI failures."""
    try:
        result = json.loads(text)
    except (ValueError, RecursionError):
        return None, 'failed'
    if not isinstance(result, dict) or result.get('status') != 'SUCCESS':
        return None, 'failed'
    response = result.get('response')
    return (response if isinstance(response, str) else None), None


def denied_names(text, limit=MAX_DENIED_NAMES):
    """Return bounded unique display_name values from denied_actions."""
    try:
        result = json.loads(text)
    except (ValueError, RecursionError, TypeError):
        return []
    actions = result.get('denied_actions') if isinstance(result, dict) else None
    if not isinstance(actions, list):
        return []
    names = []
    for item in actions:
        if len(names) >= limit:
            break
        if not isinstance(item, dict):
            continue
        name = item.get('display_name')
        if not isinstance(name, str):
            continue
        printable = ''.join(ch for ch in ' '.join(name.split()) if ch.isprintable())
        cleaned = ' '.join(printable.split())[:MAX_DENIED_NAME_LEN]
        if cleaned and cleaned not in names:
            names.append(cleaned)
    return names
