#!/usr/bin/env python3
"""Specialty prompt: detects the stack by file names only and prefixes the task. Off by default."""
import itertools
import json
import os
from pathlib import Path
import re

from i18n import tr
import team

MAX_ENTRIES, MAX_DEPTH = 300, 2  # file names looked at; contents are never read
SKIP = frozenset(('node_modules', 'venv', 'env', 'target', 'dist', 'build', '__pycache__'))
AUDIT = re.compile(r'\b(?:audit(?:s|ing|ar|a|ad|emos)?|auditor[ií]as?|revisi[oó]n\s+(?:completa|exhaustiva))\b(?!(?:\s+|[-.])(?:logs?|trails?|tables?|events?)\b)', re.I)
NEGATION = re.compile(r"(?:\b(?:no|ni|sin|nunca|not|without)\b|n't)(?:\s+\S+){0,3}\s*$", re.I)
WRITERS = ('code', team.SECOND_CODER)  # the other roles run read-only and get the read-only variant
TEMPLATES = Path(__file__).with_name('specialty_templates.json')


def enabled(config):
    return config.get('specialtyPrompts') is True


def templates():
    data = json.loads(TEMPLATES.read_text())
    if type(data.get('version')) is not int or not isinstance(data.get('stacks'), dict) or not isinstance(data.get('sections'), dict):
        raise ValueError(tr('Las plantillas de especialidad no son válidas.'))
    return data


def _names(cwd):
    """Breadth-first file and folder names under cwd, at most MAX_ENTRIES, never following links."""
    names, level = [], [str(cwd)]
    for _ in range(MAX_DEPTH):
        following = []
        for folder in level:
            if len(names) >= MAX_ENTRIES:
                return names
            try:
                with os.scandir(folder) as scan:  # only the entries that fit are read, then sorted
                    entries = sorted(itertools.islice(scan, MAX_ENTRIES - len(names)), key=lambda entry: entry.name)
            except OSError:
                continue
            for entry in entries:
                names.append(entry.name)
                if entry.name[:1] != '.' and entry.name not in SKIP and entry.is_dir(follow_symlinks=False):
                    following.append(entry.path)
        level = following
    return names


def detect(cwd, data=None):
    """Stack keys ordered by weight: a manifest (or project file such as .csproj) weighs 100, an extension 1, a weak manifest 10 only with extensions."""
    stacks = (data or templates())['stacks']
    names = _names(cwd)
    scores = {}
    for key, stack in stacks.items():
        by_extension = sum(name.endswith(tuple(stack['extensions'])) for name in names)
        manifests = sum(name in stack['manifests'] or name.endswith(tuple(stack.get('manifest_extensions', ()))) for name in names)
        score = 100 * manifests + by_extension
        if by_extension:
            score += 10 * sum(name in stack['weak'] for name in names)
        if score:
            scores[key] = score
    ordered = sorted(scores, key=lambda key: (-scores[key], key))
    return [key for key in ordered if scores[key] * 2 >= scores[ordered[0]]][:3]


def choose_mode(task):
    """Full mode only for a real audit request: not negated ("no hagas auditoría") nor an audit log."""
    for found in AUDIT.finditer(task):
        if not NEGATION.search(re.split(r'[.,;:!?\n]', task[:found.start()])[-1]):
            return 'full'
    return 'brief'


def _section(title, items):
    return [title, *('- ' + item for item in items)]


def prompt(task, cwd, mode=None, data=None, role='code'):
    """Task preceded by the specialty prompt. Only the task text and file names are used; non-writer roles get a read-only variant."""
    data = data or templates()
    text, stacks = data['sections'], data['stacks']
    found = detect(cwd, data)
    name = ' y '.join(stacks[key]['name'] for key in found) or data['generic']
    read = role not in WRITERS
    suffix = '_read' if read else ''
    rules = text['rules_read'] if read else text['rules'] + [rule for key in found for rule in stacks[key]['rules']]
    lines = [text['role'].format(stack=name), text['mission'], '']
    if (mode or choose_mode(task)) == 'full':
        lines += _section(text['priorities_title'], text['priorities']) + ['']
        lines += _section(text['rules_title'], rules) + ['']
        lines += _section(text['audit_title'], text['audit' + suffix]) + ['']
        lines += _section(text['phases_title' + suffix], text['phases' + suffix]) + ['']
        lines += _section(text['acceptance_title'], text['acceptance' + suffix])
    else:
        lines += _section(text['rules_title'], rules) + ['', text['brief_acceptance' + suffix]]
    return '\n'.join(lines) + '\n\n' + text['task'] + '\n' + task
