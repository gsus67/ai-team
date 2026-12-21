"""Pure team-role preferences and recommendations; never starts a CLI."""

from i18n import tr

import copy
import re

ROLES = ('plan', 'code', 'review', 'simple')
CHIEF = 'jefe'
CONTEXT_ROLES = (CHIEF, *ROLES)  # the one list of roles with a context policy; usage rows and CLIs reuse it
SECOND_CODER = 'code2'
TESTED = 'tested'  # optional worker role (backend/tested.py); outside ROLES/ALL_ROLES so team settings stay as they were
ALL_ROLES = (*ROLES, SECOND_CODER)
LABELS = dict(zip(ROLES, (tr('Planificar'), tr('Programar'), tr('Revisar'), tr('Tareas sencillas'))))
LABELS[SECOND_CODER] = tr('Programar 2')
CLAUDE_MODELS = ('fable', 'opus', 'sonnet', 'haiku')
# Aliases stay the stored/CLI value; versions only decorate the UI (ids: claude-<alias>-<major>-<minor>).
CLAUDE_VERSIONS = {'fable': '5.2', 'opus': '5.6', 'sonnet': '5.6', 'haiku': '5.5'}
CODEX_DEFAULTS = ('gpt-6.1-sol', 'gpt-6-luna', 'gpt-6-astra')
AGENT_NAMES = {'claude': 'Claude', 'codex': 'Codex', 'pi': 'Pi', 'muse': 'Muse', 'antigravity': 'Antigravity'}
# `claude --help` advertises these values for --effort and no per-model matrix.
CLAUDE_EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
PI_EFFORTS = ('low', 'medium', 'high')
# Listed by `muse exec --help`; `max` and `ultra` are left out because their cost is not documented.
MUSE_EFFORTS = ('low', 'medium', 'high', 'xhigh')
MUSE_ROLES = ('review', 'simple', 'code')  # roles with an executable Muse recipe; Planificar has none
ANTIGRAVITY_ROLES = ('review', 'simple', 'plan', 'code')
STRONG_ORDER = (('claude', 'opus'), ('codex', 'sol'), ('claude', 'sonnet'), ('codex', 'luna'))
WRITING_ORDER = (*STRONG_ORDER, ('pi', ''))
FALLBACK_ORDER = {'plan': WRITING_ORDER, 'code': WRITING_ORDER, SECOND_CODER: WRITING_ORDER,
                  'review': (('claude', 'sonnet'), ('claude', 'opus'), ('codex', 'sol'), ('codex', 'luna'), ('pi', '')),
                  'simple': (('pi', ''), ('claude', 'haiku'), ('codex', 'luna'), ('claude', 'sonnet'))}
ROLE_EFFORTS = dict(zip(ROLES, ('xhigh', 'high', 'high', 'medium')))
ROLE_EFFORTS[SECOND_CODER] = ROLE_EFFORTS['code']


class TeamError(Exception):
    pass


def kind(role) -> str:
    return 'code' if role == SECOND_CODER else role


def allowed_roles(agent):
    if agent == 'muse':
        return MUSE_ROLES
    if agent == 'antigravity':
        return ANTIGRAVITY_ROLES
    return ROLES


def families(selected):
    return [agent for agent in AGENT_NAMES
            if agent in selected or (agent == 'codex' and 'codex-2' in selected)
            or (agent == 'claude' and 'claude-2' in selected)]


def only_pi(selected):
    return families(selected) == ['pi']


def codex_models(catalog):
    return catalog.get('codex') or [
        {'id': model, 'supportedReasoningEfforts': [{'reasoningEffort': effort} for effort in
         (('medium', 'high', 'xhigh') if model == CODEX_DEFAULTS[0] else ('medium', 'high'))]}
        for model in CODEX_DEFAULTS]


def is_xiaomi_model(model):
    """Identify Xiaomi provider IDs for effort handling. Payment exemptions are determined by paid_model."""
    import native_pi

    provider, separator, _ = model.partition('/')
    prefix = native_pi.XIAOMI_TOKEN_PLAN_PROVIDER
    return bool(separator) and (provider == 'xiaomi' or (
        provider.startswith(prefix) and provider[len(prefix):] in native_pi.XIAOMI_REGIONS
    ))


def pi_efforts(catalog, model):
    if is_xiaomi_model(model):
        # Pi 1.10.0 CHANGELOG, 1.3.0 Fixed: Xiaomi MiMo models expose only off and high (#10818).
        # The entry documents the MiMo family as a whole.
        return ['off', 'high']
    return list(PI_EFFORTS) if model in catalog.get('nousEffort', []) else ['']


def newest_codex(catalog, family):
    candidates = []
    for row in codex_models(catalog):
        match = re.fullmatch(r'gpt-(\d+(?:\.\d+)*)-' + family, row['id'])
        if match:
            candidates.append((tuple(map(int, match[1].split('.'))), row['id']))
    return max(candidates)[1] if candidates else CODEX_DEFAULTS[family == 'luna']


def tokenplan_free(config):
    """The Token Plan needs no payment consent only while its regional provider is active with its own auth entry."""
    providers = config.get('piProviders')
    if (config.get('piXiaomiMode', 'api') != 'tokenplan'
            or not isinstance(providers, dict) or providers.get('xiaomi') is not True):
        return False
    import native_pi
    return native_pi.xiaomi_auth_entry(native_pi.provider_name('xiaomi', config))


def paid_model(model, free_pi, tokenplan):
    """A ready Token Plan exempts canonical xiaomi/ catalog IDs from payment consent."""
    return model not in free_pi and not (tokenplan and model.startswith('xiaomi/'))


def consented(model, approved):
    """Consent is per provider: approving xAI never approves Xiaomi MiMo."""
    provider = model.partition('/')[0]
    if isinstance(approved, dict):
        return approved.get(provider, False) is True
    return approved is True and provider == 'xai'


def options(selected, catalog, free_pi, paid_ok, tokenplan=False):
    result = []
    for agent in families(selected):
        allowed = allowed_roles(agent)
        roles = [*allowed, *([SECOND_CODER] if 'code' in allowed else [])]
        if agent == 'claude':
            models = [(model, CLAUDE_EFFORTS) for model in CLAUDE_MODELS]
        elif agent == 'codex':
            models = [(row['id'], [effort['reasoningEffort'] for effort in row.get('supportedReasoningEfforts', [])]
                       or ['high', 'medium']) for row in codex_models(catalog)]
        elif agent == 'muse':
            # Its help lists no models: `default` omits --model; a catalog entry is optional.
            models = [(model, MUSE_EFFORTS) for model in dict.fromkeys(['default', *catalog.get('muse', [])])]
        elif agent == 'antigravity':
            models = [(row['id'], row['efforts']) for row in catalog.get('antigravity', [])]
        else:
            models = [(model, pi_efforts(catalog, model)) for model in dict.fromkeys([
                *free_pi, *(row['id'] for row in catalog.get('pi', []))])]
        for model, efforts in models:
            paid = agent == 'pi' and paid_model(model, free_pi, tokenplan)
            display = ' '.join((model.capitalize(), CLAUDE_VERSIONS.get(model, ''))).strip() if agent == 'claude' else model
            label = AGENT_NAMES[agent] + ' · ' + display
            if paid: label = tr('{modelo} · de pago', modelo=label)
            result.append(dict(agent=agent, model=model, display=display, efforts=list(efforts), label=label, paid=paid,
                               roles=roles,
                               recommendedEfforts={key: recommended_effort(key, efforts) for key in ALL_ROLES}))
    return result


def recommended_effort(role, supported):
    preferred = (ROLE_EFFORTS[role], 'high', 'medium', 'low', 'none', '')
    return next((effort for effort in preferred if effort in supported), '')


def normalize_pi_effort(role, model, effort, supported=None):
    """Return the role's recommended effort when normalization applies, or the original effort.

    Xiaomi uses its built-in levels when supported is None and replaces any
    unsupported effort. Other models replace an unsupported effort only when
    effort is empty or supported == ['']. If supported is falsy after resolving
    the default, the original effort is returned.
    """
    xiaomi = is_xiaomi_model(model)
    if supported is None and xiaomi:
        supported = pi_efforts({}, model)
    if supported and effort not in supported and (not effort or supported == [''] or xiaomi):
        return recommended_effort(role, supported)
    return effort


def recommend(selected, catalog, free_pi):
    available = families(selected); warnings = []
    strong, cheap = (newest_codex(catalog, family) for family in ('sol', 'luna'))
    def choice(agent, model, effort=''):
        if agent == 'codex':
            rows = codex_models(catalog)
            row = next((row for row in rows if row['id'] == model), None)
            if row is None:
                row = next((row for row in rows if row.get('isDefault')), rows[0])
                warnings.append(tr('El modelo {model} no aparece en el catálogo; se usa el predeterminado {value2}.', model=model, value2=row['id']))
            model = row['id']
            efforts = [r['reasoningEffort'] for r in row.get('supportedReasoningEfforts', [])] or ['high', 'medium']
            if effort not in efforts:
                effort = recommended_effort('plan' if effort == 'xhigh' else 'simple' if effort == 'medium' else 'code', efforts)
        if agent == 'pi':
            supported = pi_efforts(catalog, model)
            if effort not in supported:
                effort = recommended_effort('plan' if effort == 'xhigh' else 'simple' if effort == 'medium' else 'code', supported)
        return dict(agent=agent, model=model, effort=effort)
    if 'codex' in available and not catalog.get('codex'):
        warnings.append(tr('Catálogo de Codex no disponible; se usan modelos integrados sin comprobar el catálogo.'))
    if 'claude' in available:
        roles = {key: choice('claude', model, ROLE_EFFORTS[key]) for key, model in zip(ROLES, ('opus', 'opus', 'sonnet', 'haiku'))}
        if 'codex' in available:
            roles.update(review=choice('codex', strong, 'high'),
                         simple=choice('codex', cheap, 'medium'))
        elif 'pi' in available and free_pi:
            roles.update(review=choice('pi', free_pi[0], ROLE_EFFORTS['review']), simple=choice('pi', free_pi[0], ROLE_EFFORTS['simple']))
    elif 'codex' in available:
        roles = {key: choice('codex', model, effort) for key, model, effort in (
            ('plan', strong, 'xhigh'), ('code', strong, 'high'),
            ('review', cheap, 'high'), ('simple', cheap, 'medium'))}
        if 'pi' in available and free_pi:
            roles.update(review=choice('pi', free_pi[0], ROLE_EFFORTS['review']), simple=choice('pi', free_pi[0], ROLE_EFFORTS['simple']))
    elif 'pi' in available and free_pi:
        # Catalog order: the repo holds no quality evidence that could rank these models.
        roles = {key: choice('pi', free_pi[0], ROLE_EFFORTS[key]) for key in ROLES}
        roles['review'] = choice('pi', free_pi[min(1, len(free_pi) - 1)], ROLE_EFFORTS['review'])
    else:
        roles = {}
        warnings.append(tr('No hay modelos gratuitos comprobados disponibles para el equipo.') if available else tr('Selecciona agentes para el equipo.'))
    if roles and same_model(roles.get('code'), roles.get('review')):
        warnings.append(tr('No hay revisión independiente: Programar y Revisar usan el mismo modelo.'))
    return roles, list(dict.fromkeys(warnings))


def same_model(left, right):
    return bool(left and right and (left['agent'], left['model']) == (right['agent'], right['model']))


def same_family(left, right):
    return bool(left and right and left['agent'] == right['agent'])


def other_family(agent, options):
    """Paid models do not count: they never take a role without consent."""
    return any(row['agent'] != agent and not row['paid'] for row in options)


def codex_version(row):
    match = re.fullmatch(r'gpt-(\d+(?:\.\d+)*)-\w+', row['model'])
    return tuple(map(int, match[1].split('.'))) if match else ()


def alternatives(key, roles, options, limit=3):
    """Ordered free or subscription models for a role; writing roles use Pi only when it works alone."""
    main = roles.get(key)
    if not main and key != SECOND_CODER:
        return []
    # A reviewer must stay independent of whoever writes, in both directions.
    independent_of = {'review': ('code', SECOND_CODER, 'simple'), 'code': ('review',),
                      SECOND_CODER: ('code', 'review')}
    others = [roles.get(name) for name in independent_of.get(key, ())]
    # Whoever reviews and whoever plans stay in different families while another one exists.
    counterpart = roles.get({'review': 'plan', 'plan': 'review'}.get(key))
    pi_alone = all(row['agent'] == 'pi' for row in options)
    allowed = [row for row in options if not row['paid'] and not same_model(row, main)
               and (row['agent'] != 'pi' or kind(key) not in ('plan', 'code') or pi_alone)
               and not any(same_model(row, other) for other in others)
               and not (same_family(row, counterpart) and other_family(row['agent'], options))]
    # Free models with levels first: they let the role keep its effort.
    ranked = sorted(options, key=lambda row: row['agent'] == 'pi' and row['efforts'] == [''])
    ordered = []
    for agent, name in FALLBACK_ORDER[key]:
        matches = [row for row in ranked if row['agent'] == agent and name in row['model']]
        # Only the newest Codex of a family: an older one is not a different author.
        if agent == 'codex' and matches: matches = [max(matches, key=codex_version)]
        ordered += [row for row in matches if row in allowed and row not in ordered]
    return [dict(agent=row['agent'], model=row['model'], effort=row['recommendedEfforts'][key]) for row in ordered[:limit]]


def second_recommendation(roles, choices):
    roles = roles or {}
    for row in choices:
        if (row['agent'], row['model']) == ('antigravity', 'gemini-4-neon'):
            if same_model(row, roles.get('code')) or same_model(row, roles.get('review')):
                continue
            return dict(agent=row['agent'], model=row['model'], effort=row['recommendedEfforts'][SECOND_CODER])
    return next(iter(alternatives(SECOND_CODER, roles, choices, limit=1)), None)


def usage_guard(config):
    return {'enabled': True, 'percent': 90, **config.get('usageGuard', {})}


def set_usage_guard(config, enabled, percent):
    if type(enabled) is not bool or type(percent) is not int or not 50 <= percent <= 99:
        raise TeamError(tr('El límite de consumo debe estar entre 50 y 99 %.'))
    config['usageGuard'] = {'enabled': enabled, 'percent': percent}


def github_flow(config):
    return config.get('githubFlow') is True


def set_github_flow(config, enabled):
    if type(enabled) is not bool:
        raise TeamError(tr('La opción de Flujo GitHub debe ser booleana.'))
    config['githubFlow'] = enabled


def specialty_prompts(config):
    return config.get('specialtyPrompts') is True


def set_specialty_prompts(config, enabled):
    if type(enabled) is not bool:
        raise TeamError(tr('La opción de prompts por especialidad debe ser booleana.'))
    config['specialtyPrompts'] = enabled


def tested_enabled(config):
    return config.get('testedEnabled') is True


def set_tested_enabled(config, enabled):
    if type(enabled) is not bool:
        raise TeamError(tr('La opción de pruebas (tested) debe ser booleana.'))
    config['testedEnabled'] = enabled


def second_coder(config) -> bool:
    return config.get('secondCoder') is True


def set_second_coder(config, enabled):
    if type(enabled) is not bool:
        raise TeamError(tr('La opción de Programar 2 debe ser booleana.'))
    config['secondCoder'] = enabled


def effective(config, selected, catalog, free_pi):
    recommendations, warnings = recommend(selected, catalog, free_pi)
    approved = config.get('piPaidApproved', False)
    choices = options(selected, catalog, free_pi, approved, tokenplan=tokenplan_free(config))
    warnings = [warning for warning in warnings if getattr(warning, 'source', str(warning)) != 'No hay revisión independiente: Programar y Revisar usan el mismo modelo.']
    warnings.extend(config.get('team', {}).get('notices', []))
    roles = {}
    for key in ALL_ROLES if second_coder(config) else ROLES:
        recommended = second_recommendation(roles, choices) if key == SECOND_CODER else recommendations.get(key)
        stored = config.get('team', {}).get('roles', {}).get(key, {})
        manual = bool(stored.get('manual')) and kind(key) in allowed_roles(stored.get('agent'))
        value = {field: stored.get(field, '') for field in ('agent', 'model', 'effort')} if manual else recommended
        if manual and value['agent'] == 'pi':
            # The catalog decides which free models have levels and can change after the role was saved.
            levels = next((row['efforts'] for row in choices if same_model(row, value)), None)
            if levels:
                value['effort'] = normalize_pi_effort(key, value['model'], value['effort'], levels)
        if manual and not any(same_model(row, value) and value['effort'] in row['efforts']
                              and (not row['paid'] or consented(row['model'], approved)) for row in choices):
            warnings.append(tr('{papel}: {modelo} ya no está disponible (agente, modelo o esfuerzo); se usa el recomendado y se conserva tu elección.',
                               papel=LABELS[key], modelo=value['model'] or '-'))
            manual = False; value = recommended
        if value:
            roles[key] = {**value, 'manual': manual, 'recommended': recommended}
    plan, review = roles.get('plan'), roles.get('review')
    if same_family(plan, review) and not review['manual'] and other_family(review['agent'], choices):
        # A recommendation gives way to the plan the user chose; otherwise swapping both would be a deadlock.
        replacement = next(iter(alternatives('review', roles, choices)), None)
        if replacement: review = roles['review'] = {**replacement, 'manual': False, 'recommended': review['recommended']}
    independence = []
    if same_model(roles.get('code'), roles.get('review')):
        warning = tr('No hay revisión independiente: Programar y Revisar usan el mismo modelo.')
        independence.append(warning)
        if warning not in warnings: warnings.append(warning)
    if same_model(roles.get(SECOND_CODER), review):
        warning = tr('No hay revisión independiente: Programar 2 y Revisar usan el mismo modelo.')
        independence.append(warning)
        warnings.append(warning)
    if same_family(plan, review):
        name = AGENT_NAMES[plan['agent']]
        independence.append(tr('Planificar y Revisar son de la misma familia ({familia}): Revisar debería ser de otra.', familia=name)
                            if other_family(plan['agent'], choices) else
                            tr('Solo hay una familia disponible ({familia}): Planificar y Revisar la comparten.', familia=name))
        warnings.append(independence[-1])
    if roles and only_pi(selected):
        warnings.append(tr('Solo Pi: los modelos de Nous no tienen sandbox ni aprobación por herramienta; pueden cambiar archivos o ejecutar comandos sin preguntar.'))
    if any(row['agent'] == 'codex' and row['effort'] == 'ultra' for row in roles.values()):
        warnings.append(tr('Ultra hace que Codex reparta el trabajo por su cuenta: rompe el reparto del equipo y gasta tokens por partida doble.'))
    return {'enabled': config.get('team', {}).get('enabled', False), 'githubFlow': github_flow(config),
            'specialtyPrompts': specialty_prompts(config), 'testedEnabled': tested_enabled(config), 'secondCoder': second_coder(config), 'roles': roles, 'options': choices,
            'warnings': warnings, 'independence': independence}


def set_role(config, role, agent, model, effort, *, selected, catalog, free_pi, paid_ok):
    if role not in ALL_ROLES:
        raise TeamError(tr('El papel de equipo no es válido.'))
    if kind(role) not in allowed_roles(agent):
        if agent == 'muse':
            raise TeamError(tr('Muse no tiene receta para este papel.'))
        raise TeamError(tr('Antigravity no tiene receta para este papel.'))
    tokenplan = tokenplan_free(config)
    if agent == 'pi' and paid_model(model, free_pi, tokenplan) and not consented(model, paid_ok):
        raise TeamError(tr('El modelo de pago requiere consentimiento explícito.'))
    choices = [row for row in options(selected, catalog, free_pi, paid_ok, tokenplan=tokenplan)
               if not row['paid'] or consented(row['model'], paid_ok)]
    supported = next((row['efforts'] for row in choices if (row['agent'], row['model']) == (agent, model)), [])
    previous = effective(config, selected, catalog, free_pi)['roles'].get(role, {})
    changed_model = (previous.get('agent'), previous.get('model')) != (agent, model)
    if not effort:
        effort = previous.get('effort', '') if previous.get('effort') in supported else recommended_effort(role, supported)
    elif effort not in supported and changed_model and effort == previous.get('effort'):
        effort = recommended_effort(role, supported)
    value = dict(agent=agent, model=model, effort=effort)
    if not supported or effort not in supported:
        raise TeamError(tr('Agente, modelo o razonamiento no disponible para la selección actual.'))
    config.setdefault('team', {}).setdefault('enabled', False)
    config['team'].setdefault('roles', {})[role] = {**value, 'manual': True}
    config['team'].pop('notices', None)
    return rule_warnings(config, selected, catalog, free_pi)


def rule_warnings(config, selected, catalog, free_pi):
    """Independence warnings after saving: the choice is always kept, the user is only told."""
    return effective(config, selected, catalog, free_pi)['independence']


def set_roles(config, assignments, *, selected, catalog, free_pi, paid_ok):
    """Apply several (role, agent, model, effort) at once; returns the independence warnings of the result."""
    work = copy.deepcopy(config)
    for role, agent, model, effort in assignments:
        set_role(work, role, agent, model, effort, selected=selected, catalog=catalog,
                 free_pi=free_pi, paid_ok=paid_ok)
    config.clear()
    config.update(work)
    return rule_warnings(config, selected, catalog, free_pi)


def reset(config):
    config.setdefault('team', {}).setdefault('enabled', False)
    config['team']['roles'] = {}
    config['team'].pop('notices', None)
