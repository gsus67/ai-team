"""Interactive and flag-driven terminal setup wizard backed by harness.py."""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys
import unicodedata

from i18n import tr
import team

HARNESS_SCRIPT = Path(__file__).resolve().with_name('harness.py')
# Debe superar con holgura el plazo de cada operación interna de harness.py (BACKEND_OPERATION_TIMEOUT_SECONDS):
# un paso encadena varias y cortarlo antes dejaría una instalación o actualización a medias.
STEP_TIMEOUT_SECONDS = 900
AGENT_IDS = ('claude', 'claude-2', 'codex', 'codex-2', 'pi', 'muse', 'antigravity')
GOAL_IDS = ('superpowers', 'memory', 'team', 'local-tools', 'design')
LANGUAGES = ('system', 'es', 'en')
SET_AGENTS_DEPENDENTS = frozenset((
    'set-default-agent', 'superpowers-all', 'memory-all', 'team-all',
    'local-tools-all', 'design-all', 'team-recommend', 'team-set', 'launcher-menu',
))


def _host_name(host) -> str:
    if isinstance(host, str):
        return host
    if isinstance(host, dict):
        return str(host.get('name', 'none'))
    return str(getattr(host, 'name', 'none'))


def _parse_csv(value: str, allowed: tuple[str, ...]) -> list[str]:
    raw = value.strip()
    if raw == 'none':
        return []
    parts = [item.strip() for item in raw.split(',')]
    invalid = [item for item in parts if item not in allowed]
    if invalid or not parts or not all(parts):
        choice = invalid[0] if invalid else raw
        raise ValueError(tr('Opción inválida: {choice} (elige entre {value2})', choice=repr(choice), value2=', '.join(allowed)))
    chosen = set(parts)
    return [item for item in allowed if item in chosen]


def parse_agents(value: str) -> list[str]:
    return _parse_csv(value, AGENT_IDS)


def parse_goals(value: str) -> list[str]:
    return _parse_csv(value, GOAL_IDS)


def parse_on_off(value: str) -> bool:
    cleaned = value.strip().lower()
    if cleaned in ('on', 'off'):
        return cleaned == 'on'
    raise ValueError(tr('Valor no válido: usa on u off.'))


def parse_usage_guard(value: str) -> bool | int:
    cleaned = value.strip().lower()
    if cleaned == 'off':
        return False
    try:
        percent = int(cleaned)
    except ValueError:
        raise ValueError(tr('El límite de consumo debe estar entre 50 y 99 %.')) from None
    if not 50 <= percent <= 99:
        raise ValueError(tr('El límite de consumo debe estar entre 50 y 99 %.'))
    return percent


def parse_role(value: str) -> tuple[str, str, str, str]:
    role, sep, spec = value.strip().partition('=')
    if not sep or not role or not spec:
        raise ValueError(tr('Formato de papel no válido: usa papel=agente:modelo[:esfuerzo].'))
    if role not in team.ALL_ROLES:
        raise ValueError(tr('El papel de equipo no es válido.'))
    agent, sep2, rest = spec.partition(':')
    if not sep2 or not agent or not rest:
        raise ValueError(tr('Formato de papel no válido: usa papel=agente:modelo[:esfuerzo].'))
    if agent not in team.AGENT_NAMES:
        raise ValueError(tr('Agente no válido para el papel: {agente}.', agente=agent))
    if agent == 'pi' and rest.endswith(':free'):
        model, effort = rest, ''
    elif ':' in rest:
        model, effort = rest.rsplit(':', 1)
    else:
        model, effort = rest, ''
    if not model:
        raise ValueError(tr('Falta el modelo para el papel {papel}.', papel=role))
    return (role, agent, model, effort)


def _arg_type(parser_fn):
    def wrapped(value: str):
        try:
            return parser_fn(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from None
    return wrapped


def _current_agents(snapshot: dict) -> set[str]:
    enabled = {row['id'] for row in snapshot.get('agents', []) if row.get('enabled')}
    return enabled | set(snapshot.get('team', {}).get('selected', []))


def _is_installed(snapshot: dict, agent_id: str) -> bool:
    for row in snapshot.get('agents', []):
        if row.get('id') == agent_id:
            return row.get('installation') == 'installed'
    for comp in snapshot.get('components', []):
        for target in comp.get('targets', []):
            if target.get('agent') == agent_id:
                return target.get('available') is True
    return False


def _current_goals(snapshot: dict) -> dict[str, bool]:
    by_id = {comp['id']: bool(comp.get('enabled', False)) for comp in snapshot.get('components', [])}
    if 'team' not in by_id:
        by_id['team'] = bool(snapshot.get('team', {}).get('enabled', False))
    return {goal: by_id.get(goal, False) for goal in GOAL_IDS}


def missing_agents(snapshot: dict, requested=None) -> list[dict]:
    rows, seen = [], set()
    for row in snapshot.get('agents', []):
        if row.get('installation') != 'installed':
            seen.add(row['id'])
            rows.append({'id': row['id'], 'name': row.get('name', row['id']), 'installation': row.get('installation', 'missing')})
    for agent_id in requested or ():
        if agent_id not in seen and not _is_installed(snapshot, agent_id):
            seen.add(agent_id)
            rows.append({'id': agent_id, 'name': agent_id, 'installation': 'missing'})
    return rows


def _effective_installed_agents(answers: dict, snapshot: dict) -> set[str]:
    current_agents = _current_agents(snapshot)
    wanted_agents = answers.get('agents')
    final_agents = (
        {a for a in wanted_agents if a in current_agents or _is_installed(snapshot, a)}
        if wanted_agents is not None else current_agents
    )
    return {a for a in final_agents if _is_installed(snapshot, a)}


def _skipped_goal_enables(answers: dict, snapshot: dict) -> list[str]:
    wanted_goals = answers.get('goals')
    if not wanted_goals or _effective_installed_agents(answers, snapshot):
        return []
    current_goals = _current_goals(snapshot)
    wanted_set = set(wanted_goals)
    return [goal for goal in GOAL_IDS if goal in wanted_set and not current_goals.get(goal, False)]


def _format_cmd(argv: list[str]) -> str:
    return shlex.join(['python3', 'backend/harness.py', *argv])


def _writes_profiles_or_components(steps: list[list[str]]) -> bool:
    return any(cmd[0] == 'set-agents' or cmd[0].endswith('-all') for cmd in steps)


def _print_profile_notice(out) -> None:
    print(
        tr('Aviso: activar objetivos o seleccionar perfiles puede instalar componentes necesarios y escribir la configuración nativa en los perfiles seleccionados.'),
        file=out,
    )


def _design_pending(snapshot: dict, agents: set[str]) -> bool:
    """A selected profile still lacks Design, e.g. after a failed download."""
    return any(target['agent'] in agents and target.get('available', True)
               and not (target.get('blocked') or target.get('unsupported'))
               and not (target.get('enabled') and target.get('verified'))
               for component in snapshot.get('components', []) if component.get('id') == 'design'
               for target in component.get('targets', []))


def plan_steps(answers: dict, snapshot: dict, host) -> list[list[str]]:
    """Pure planner: emits only harness.py subcommands that change state."""
    steps: list[list[str]] = []
    host_name = _host_name(host)

    language = answers.get('language')
    if language is not None and language != snapshot.get('languagePreference', 'system'):
        steps.append(['set-language', language])

    current_agents = _current_agents(snapshot)
    current_goals = _current_goals(snapshot)
    wanted_agents = answers.get('agents')
    if wanted_agents is not None:
        effective_agents = {a for a in wanted_agents if a in current_agents or _is_installed(snapshot, a)}
        if effective_agents != current_agents:
            ordered = [a for a in AGENT_IDS if a in effective_agents]
            steps.append(['set-agents', ','.join(ordered) if ordered else 'none'])
        final_agents = effective_agents
    else:
        final_agents = current_agents

    wanted_default = answers.get('default')
    current_default = snapshot.get('launcher', {}).get('defaultAgent', '')
    if wanted_default is not None:
        target_default = '' if wanted_default in ('', 'none') else wanted_default
        if target_default == '' and current_default != '':
            steps.append(['set-default-agent', 'none'])
        elif target_default and target_default in final_agents and target_default != current_default:
            steps.append(['set-default-agent', target_default])

    wanted_goals = answers.get('goals')
    if wanted_goals is not None:
        wanted_set = set(wanted_goals)
        has_effective_agent = any(_is_installed(snapshot, a) for a in final_agents)
        first_selection = not current_agents and has_effective_agent and not any(current_goals.values())
        for goal in GOAL_IDS:
            want_on, cur_on = goal in wanted_set, current_goals.get(goal, False)
            retry = goal == 'design' and _design_pending(snapshot, current_agents & final_agents)
            if want_on and (not cur_on or retry) and has_effective_agent:
                steps.append([f'{goal}-all', 'enable'])
            elif not want_on and (cur_on or (first_selection and goal != 'design')):  # nace apagado
                steps.append([f'{goal}-all', 'disable'])

    team_data = snapshot.get('team', {})
    for key, field, cmd in (('github_flow', 'githubFlow', 'team-github'), ('second_coder', 'secondCoder', 'team-second-coder')):
        val = answers.get(key)
        if val is not None and bool(val) != bool(team_data.get(field, False)):
            steps.append([cmd, 'true' if val else 'false'])

    current_roles = team_data.get('roles', {})
    reset_team = False
    if answers.get('team') == 'recommended' and any(isinstance(r, dict) and r.get('manual') is True for r in current_roles.values()):
        steps.append(['team-recommend'])
        reset_team = True

    for role, agent, model, effort in answers.get('roles') or ():
        existing = current_roles.get(role, {}) if isinstance(current_roles, dict) else {}
        same = (not reset_team and isinstance(existing, dict) and existing.get('manual') is True
                and (existing.get('agent'), existing.get('model'), existing.get('effort', '')) == (agent, model, effort))
        if not same:
            steps.append(['team-set', role, agent, model, *(['--effort', effort] if effort else [])])

    usage_guard = answers.get('usage_guard')
    if usage_guard is not None:
        guard = team_data.get('usageGuard', {})
        cur_enabled, cur_percent = bool(guard.get('enabled', True)), int(guard.get('percent', 90))
        if usage_guard is False:
            if cur_enabled:
                steps.append(['usage-guard', 'false', str(cur_percent)])
        elif type(usage_guard) is int and (not cur_enabled or cur_percent != usage_guard):
            steps.append(['usage-guard', 'true', str(usage_guard)])

    launcher_menu = answers.get('launcher_menu')
    if host_name in ('omarchy', 'swayshell') and launcher_menu is not None:
        if bool(launcher_menu) != bool(snapshot.get('launcher', {}).get('menu', {}).get('enabled', False)):
            steps.append(['launcher-menu', 'true' if launcher_menu else 'false'])

    return steps


def _default_runner(command: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 -- invokes sibling harness.py with current Python
        command, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=STEP_TIMEOUT_SECONDS, check=False,
    )


def _step_error(argv: list[str], err_text: str) -> dict:
    return {'argv': list(argv), 'ok': False, 'message': '', 'error': err_text, 'data': None}


def run_step(argv: list[str], runner=None) -> dict:
    command = [sys.executable, str(HARNESS_SCRIPT), *argv]
    try:
        result = (_default_runner if runner is None else runner)(command)
    except subprocess.TimeoutExpired:  # su texto lleva el comando completo (p. ej. el token de restauración)
        return _step_error(argv, str(tr('La operación tardó demasiado y se detuvo.')))
    except (OSError, subprocess.SubprocessError) as exc:
        return _step_error(argv, str(tr('No se pudo ejecutar el subcomando: {error}', error=str(exc))))
    try:
        payload = json.loads(result.stdout or '')
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return _step_error(argv, str(tr('Respuesta no válida del backend (salida {code}).', code=result.returncode)))
    ok = bool(payload.get('ok')) and result.returncode == 0
    text = str(payload.get('message') or '')
    err = str(payload.get('error') or '') or ('' if ok else str(tr('El subcomando terminó con salida {code}.', code=result.returncode)))
    return {'argv': list(argv), 'ok': ok, 'message': text, 'error': err, 'data': payload.get('data'),
            'operation': payload.get('operation')}


def execute_steps(steps: list[list[str]], runner=None) -> list[dict]:
    results, failed = [], set()
    for argv in steps:
        if 'set-agents' in failed and argv[0] in SET_AGENTS_DEPENDENTS:
            results.append(_step_error(argv, str(tr('Omitido porque falló {comando}.', comando='set-agents'))))
            continue
        outcome = run_step(argv, runner=runner)
        if not outcome['ok']:
            failed.add(argv[0])
        results.append(outcome)
    return results


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='harness.py setup', description=tr('Asistente de configuración por terminal de AI Team'))
    parser.add_argument('--agents', type=_arg_type(parse_agents), metavar='ids|none',
                        help=tr('Perfiles que seleccionar (separados por comas o none)'))
    parser.add_argument('--default', choices=('none', *AGENT_IDS), metavar='ID',
                        help=tr('Perfil predeterminado (ID o none)'))
    parser.add_argument('--goals', type=_arg_type(parse_goals), metavar='goals|none',
                        help=tr('Objetivos que activar (superpowers,memory,team,local-tools,design o none)'))
    parser.add_argument('--team', choices=('recommended', 'keep'),
                        help=tr('Papeles del equipo: mantener o restablecer recomendados'))
    parser.add_argument('--role', dest='roles', action='append', type=_arg_type(parse_role), default=[],
                        metavar='ROLE=AGENT:MODEL[:EFFORT]',
                        help=tr('Asignar un papel manualmente (papel=agente:modelo[:esfuerzo])'))
    parser.add_argument('--github-flow', type=_arg_type(parse_on_off), metavar='on|off',
                        help=tr('Activar o desactivar el flujo GitHub (on/off)'))
    parser.add_argument('--second-coder', type=_arg_type(parse_on_off), metavar='on|off',
                        help=tr('Activar o desactivar Programar 2 (on/off)'))
    parser.add_argument('--usage-guard', type=_arg_type(parse_usage_guard), metavar='90|off',
                        help=tr('Límite de aviso de consumo (50-99 u off)'))
    parser.add_argument('--language', choices=LANGUAGES, help=tr('Idioma del plugin (system, es o en)'))
    parser.add_argument('--launcher-menu', type=_arg_type(parse_on_off), metavar='on|off',
                        help=tr('Accesos en el menú de aplicaciones (on/off; requiere panel)'))
    parser.add_argument('--dry-run', action='store_true', help=tr('Mostrar los comandos sin aplicar cambios'))
    parser.add_argument('--json', dest='as_json', action='store_true', help=tr('Salida en formato JSON'))
    parser.add_argument('--yes', action='store_true', help=tr('Confirmar y aplicar cambios en modo no interactivo'))
    return parser


def _answers_from_args(args) -> dict:
    keys = ('agents', 'default', 'goals', 'team', 'github_flow', 'second_coder', 'usage_guard', 'language', 'launcher_menu')
    answers = {key: getattr(args, key) for key in keys if getattr(args, key) is not None}
    if args.roles:
        answers['roles'] = list(args.roles)
    return answers


def _format_agent_rows(snapshot: dict) -> list[str]:
    rows = []
    for agent in snapshot.get('agents', []):
        inst = agent.get('installation')
        inst_text = tr('instalada') if inst == 'installed' else tr('perfil ausente') if inst == 'missing-profile' else tr('no instalada')
        enabled = bool(agent.get('enabled'))
        pref_text = tr('habilitado') if enabled else tr('deshabilitado')
        state = agent.get('setupState', 'disabled')
        if not enabled:
            conn_text, eff_text = tr('sin aplicar'), tr('inactivo')
        elif state == 'ready' and inst == 'installed':
            conn_text, eff_text = tr('comprobado'), tr('disponible')
        elif state == 'error':
            conn_text, eff_text = tr('con errores'), tr('pendiente')
        else:
            conn_text, eff_text = tr('pendiente'), tr('pendiente')
        rows.append(str(tr(
            '- {nombre} ({id}): CLI {instalada} · preferencia {preferencia} · conexión {conexion} · disponibilidad {efectiva}',
            nombre=agent.get('name', agent['id']), id=agent['id'], instalada=inst_text,
            preferencia=pref_text, conexion=conn_text, efectiva=eff_text,
        )))
    return rows


def _print_missing(missing: list[dict], out) -> None:
    for item in missing:
        if item.get('installation') == 'missing-profile':
            print(tr('Perfil {nombre} ({id}) sin crear. No se crean cuentas automáticamente; créalo e inicia sesión con su CLI nativa.',
                     nombre=item['name'], id=item['id']), file=out)
        else:
            print(tr('CLI no instalada para {nombre} ({id}). Instálala con su método oficial; este asistente no instala CLI.',
                     nombre=item['name'], id=item['id']), file=out)


def _print_footer(host_name: str, snapshot: dict, out) -> None:
    if any(agent.get('installation') == 'installed' for agent in snapshot.get('agents', [])):
        print(tr('Para autenticar un perfil instalado usa: python3 backend/harness.py authenticate-profile <id>'), file=out)
    print(tr('Contexto avanzado (fuera del asistente): python3 backend/harness.py context-set <clave> <valor>'), file=out)
    if host_name in ('omarchy', 'swayshell'):
        print(tr('El panel de {host} reflejará los cambios en sesiones nuevas.', host=host_name), file=out)
    else:
        print(tr('Sin panel gráfico detectado: abre tus CLI desde la terminal; los cambios se aplican en sesiones nuevas.'), file=out)


def _read_input(prompt_text: str, in_stream, out) -> str:
    print(prompt_text, end='', file=out, flush=True)
    line = in_stream.readline()
    if line == '':
        raise EOFError
    return line.rstrip('\r\n')


def _prompt(prompt_text: str, parser_fn, in_stream, out):
    while True:
        raw = _read_input(prompt_text, in_stream, out).strip()
        if not raw:
            return None
        try:
            return parser_fn(raw)
        except ValueError as exc:
            print(str(exc), file=out)


def _parse_choice(value: str, choices: tuple[str, ...], *, lower: bool = True) -> str:
    cleaned = value.strip().lower() if lower else value.strip()
    if cleaned in choices:
        return cleaned
    raise ValueError(tr('Opción inválida: {choice} (elige entre {value2})', choice=repr(cleaned), value2=', '.join(choices)))


def _ask_interactive(snapshot: dict, host_name: str, in_stream, out) -> dict:
    answers = {}
    print(tr('Estado actual:'), file=out)
    for row in _format_agent_rows(snapshot):
        print(row, file=out)
    _print_missing(missing_agents(snapshot), out)

    num = 1
    cur_agents = [a for a in AGENT_IDS if a in _current_agents(snapshot)]
    chosen = _prompt(str(tr('{num}. Agentes (coma o none) [actual: {actual}]: ', num=num, actual=','.join(cur_agents) or 'none')), parse_agents, in_stream, out)
    if chosen is not None:
        answers['agents'] = chosen
    num += 1

    candidates = ({a for a in chosen if a in cur_agents or _is_installed(snapshot, a)} if chosen is not None else set(cur_agents))
    if candidates:
        cur_default = snapshot.get('launcher', {}).get('defaultAgent', '') or 'none'
        val = _prompt(str(tr('{num}. Agente predeterminado (ID o none) [actual: {actual}]: ', num=num, actual=cur_default)),
                      lambda raw: _parse_choice(raw, ('none', *AGENT_IDS), lower=False), in_stream, out)
        if val is not None:
            answers['default'] = val
        num += 1

    cur_goals = [g for g in GOAL_IDS if _current_goals(snapshot).get(g)]
    team_data = snapshot.get('team', {})
    guard = team_data.get('usageGuard', {'enabled': True, 'percent': 90})
    guard_actual = str(guard.get('percent', 90)) if guard.get('enabled', True) else 'off'
    questions = [
        ('goals', tr('{num}. Objetivos (superpowers,memory,team,local-tools,design o none) [actual: {actual}]: ', num=num, actual=','.join(cur_goals) or 'none'), parse_goals),
        ('team', tr('{num}. Papeles del equipo (keep/recommended) [actual: keep]: ', num=num + 1), lambda raw: _parse_choice(raw, ('keep', 'recommended'))),
        ('github_flow', tr('{num}. Flujo GitHub por tarea (on/off) [actual: {actual}]: ', num=num + 2, actual='on' if team_data.get('githubFlow') else 'off'), parse_on_off),
        ('second_coder', tr('{num}. Programar 2 (on/off) [actual: {actual}]: ', num=num + 3, actual='on' if team_data.get('secondCoder') else 'off'), parse_on_off),
        ('usage_guard', tr('{num}. Aviso de consumo (50-99 u off) [actual: {actual}]: ', num=num + 4, actual=guard_actual), parse_usage_guard),
        ('language', tr('{num}. Idioma (system/es/en) [actual: {actual}]: ', num=num + 5, actual=snapshot.get('languagePreference', 'system')), lambda raw: _parse_choice(raw, LANGUAGES)),
    ]
    if host_name in ('omarchy', 'swayshell'):
        menu_on = bool(snapshot.get('launcher', {}).get('menu', {}).get('enabled', False))
        questions.append(('launcher_menu', tr('{num}. Accesos en el menú (on/off) [actual: {actual}]: ', num=num + 6, actual='on' if menu_on else 'off'), parse_on_off))
    for key, prompt_text, parser_fn in questions:
        val = _prompt(str(prompt_text), parser_fn, in_stream, out)
        if val is not None:
            answers[key] = val
    return answers


def _emit_json(out, *, ok: bool, dry_run: bool, steps: list[dict], missing: list[dict], err: str = '', warnings: list[str] | None = None) -> None:
    payload = {
        'ok': ok,
        'dryRun': dry_run,
        'steps': [{'argv': s['argv'], 'ok': s['ok'], 'message': s['message'], 'error': s['error']} for s in steps],
        'missing': missing,
    }
    if warnings:
        payload['warnings'] = list(warnings)
    if err:
        payload['error'] = err
    print(json.dumps(payload, ensure_ascii=False), file=out)


def _fail(out_stream, err_stream, as_json: bool, err_text: str, code: int, *, dry_run: bool = False) -> int:
    if as_json:
        _emit_json(out_stream, ok=False, dry_run=dry_run, steps=[], missing=[], err=err_text)
    else:
        print(err_text, file=err_stream)
    return code


def main(argv=None, *, runner=None, stdin=None, stdout=None, stderr=None) -> int:
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr

    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1

    answers = _answers_from_args(args)
    has_flags = bool(answers)
    ui_stream = err_stream if args.as_json else out_stream
    in_tty = bool(getattr(in_stream, 'isatty', lambda: False)())
    ui_tty = bool(getattr(ui_stream, 'isatty', lambda: False)())
    is_tty = in_tty and ui_tty

    if not has_flags and not args.dry_run and not is_tty:
        return _fail(out_stream, err_stream, args.as_json, str(tr('Sin terminal interactiva: usa flags o --dry-run.')), 2)
    if not has_flags and args.yes and not args.dry_run:
        return _fail(out_stream, err_stream, args.as_json,
                     str(tr('--yes requiere al menos un flag de configuración; para el modo interactivo ejecuta setup sin --yes.')), 2)
    if has_flags and not args.dry_run and not args.yes:
        return _fail(out_stream, err_stream, args.as_json, str(tr('Añade --yes para aplicar los cambios o usa --dry-run para ver los comandos.')), 2)

    status_result = run_step(['status'], runner=runner)
    if not status_result['ok'] or not isinstance(status_result.get('data'), dict):
        return _fail(out_stream, err_stream, args.as_json,
                     str(tr('No se pudo leer el estado actual: {error}', error=status_result['error'])), 1, dry_run=args.dry_run)

    snapshot = status_result['data']
    host_name = _host_name(snapshot.get('host', 'none'))
    interactive = not has_flags and is_tty

    if interactive:
        try:
            answers = _ask_interactive(snapshot, host_name, in_stream, ui_stream)
        except (EOFError, KeyboardInterrupt):
            print(tr('Cancelado; no se cambió nada.'), file=ui_stream)
            if args.as_json:
                _emit_json(out_stream, ok=True, dry_run=args.dry_run, steps=[], missing=missing_agents(snapshot))
            return 0

    steps = plan_steps(answers, snapshot, host_name)
    missing = missing_agents(snapshot, answers.get('agents'))
    skipped_goals = _skipped_goal_enables(answers, snapshot)
    needs_profile_notice = _writes_profiles_or_components(steps)
    warnings: list[str] = []

    if skipped_goals:
        warning = str(tr('Aviso: no queda ningún agente instalado seleccionado; se omite activar objetivos ({objetivos}).',
                         objetivos=', '.join(skipped_goals)))
        warnings.append(warning)
        print(warning, file=ui_stream)

    if args.dry_run:
        if args.as_json:
            if needs_profile_notice:
                _print_profile_notice(err_stream)
            dry_steps = [{'argv': cmd, 'ok': True, 'message': str(tr('Simulación; no ejecutado.')), 'error': ''} for cmd in steps]
            _emit_json(out_stream, ok=True, dry_run=True, steps=dry_steps, missing=missing, warnings=warnings)
            return 0
        if interactive:
            seen_missing = {item['id'] for item in missing_agents(snapshot)}
            _print_missing([item for item in missing if item['id'] not in seen_missing], out_stream)
        else:
            _print_missing(missing, out_stream)
        if not steps:
            print(tr('No hay cambios que aplicar.'), file=out_stream)
        else:
            print(tr('Comandos que se ejecutarán:'), file=out_stream)
            for cmd in steps:
                print('  ' + _format_cmd(cmd), file=out_stream)
            if needs_profile_notice:
                _print_profile_notice(out_stream)
        _print_footer(host_name, snapshot, out_stream)
        return 0

    if interactive:
        if not steps:
            print(tr('No hay cambios que aplicar.'), file=ui_stream)
            if args.as_json:
                _emit_json(out_stream, ok=True, dry_run=False, steps=[], missing=missing, warnings=warnings)
            else:
                _print_footer(host_name, snapshot, out_stream)
            return 0
        print(tr('Comandos que se ejecutarán:'), file=ui_stream)
        for cmd in steps:
            print('  ' + _format_cmd(cmd), file=ui_stream)
        if needs_profile_notice:
            _print_profile_notice(ui_stream)
        try:
            confirm = _read_input(str(tr('¿Aplicar estos cambios? [s/N]: ')), in_stream, ui_stream).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print(tr('Cancelado; no se cambió nada.'), file=ui_stream)
            if args.as_json:
                _emit_json(out_stream, ok=True, dry_run=False, steps=[], missing=missing, warnings=warnings)
            return 0
        plain_confirm = ''.join(ch for ch in unicodedata.normalize('NFD', confirm) if unicodedata.category(ch) != 'Mn')
        if plain_confirm not in ('s', 'si', 'y', 'yes'):
            print(tr('Cancelado; no se cambió nada.'), file=ui_stream)
            if args.as_json:
                _emit_json(out_stream, ok=True, dry_run=False, steps=[], missing=missing, warnings=warnings)
            return 0
    elif needs_profile_notice:
        _print_profile_notice(ui_stream)

    results = execute_steps(steps, runner=runner)
    all_ok = all(item['ok'] for item in results)
    final_snapshot = next((item['data'] for item in reversed(results) if item['ok'] and isinstance(item.get('data'), dict)), snapshot)

    if args.as_json:
        _emit_json(out_stream, ok=all_ok, dry_run=False, steps=results, missing=missing, warnings=warnings)
        return 0 if all_ok else 1

    _print_missing(missing, out_stream)
    wanted_default = answers.get('default')
    if wanted_default and wanted_default != 'none' and not any(cmd[:2] == ['set-default-agent', wanted_default] for cmd in steps):
        if wanted_default != snapshot.get('launcher', {}).get('defaultAgent', ''):
            print(tr('El perfil predeterminado {agente} no está seleccionado o su CLI no está instalada; se omite.', agente=wanted_default), file=out_stream)

    if not results:
        print(tr('No hay cambios que aplicar.'), file=out_stream)
    for item in results:
        cmd_text = shlex.join(item['argv'])
        if item['ok']:
            print(f"✓ {cmd_text}: {item['message']}", file=out_stream)
        else:
            print(f"✗ {cmd_text}: {item['error']}", file=out_stream)
            print(tr('Reintentar: {comando}', comando=_format_cmd(item['argv'])), file=out_stream)

    print(tr('Resumen por perfil:'), file=out_stream)
    for row in _format_agent_rows(final_snapshot):
        print(row, file=out_stream)
    _print_footer(host_name, final_snapshot, out_stream)
    return 0 if all_ok else 1
