'use strict';
// Cliente de la interfaz web local. Solo textContent y creación de nodos, sin almacenamiento del navegador:
// el token CSRF vive únicamente en memoria; la sesión va en una cookie HttpOnly.
(() => {
  const app = document.getElementById('app');
  let csrf = null;
  let table = {};
  let state = null;
  let backups = [];
  let preview = null;
  let selectedBackup = '';
  let pending = false;
  let session = 0;  // cambia al cerrarse la sesión: las respuestas en vuelo de la anterior se descartan
  let notice = { text: '', error: false };
  let login = null;  // inicio de sesión de Codex en curso o terminado (solo en memoria; el código nunca sale de esta variable)
  let loginSeq = 0;  // sube con cada petición de login y cada cambio local: una lectura anterior no pisa un login más nuevo
  let confirmLogin = false;
  let pollTimer = null;
  const setLogin = (next) => { loginSeq += 1; login = next; };

  const tr = (source, values) => {
    const text = Object.prototype.hasOwnProperty.call(table, source) ? table[source] : source;
    return values ? text.replace(/\{(\w+)\}/g, (match, key) => (key in values ? String(values[key]) : match)) : text;
  };

  // Los ids de papel llegan sin traducir (plan, code…): se rotulan al pintar, con la tabla del idioma actual.
  const roleLabel = (id) => ({ plan: tr('Planificar'), code: tr('Programar'), review: tr('Revisar'), simple: tr('Tareas sencillas'), code2: tr('Programar 2') }[id] || id);

  const el = (tag, props, ...children) => {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (key === 'text') node.textContent = value;
      else if (key === 'on') for (const [name, handler] of Object.entries(value)) node.addEventListener(name, handler);
      else if (value === true) node.setAttribute(key, '');
      else if (value !== false && value !== null && value !== undefined) node.setAttribute(key, String(value));
    }
    for (const child of children) if (child) node.append(child);
    return node;
  };

  const api = async (path, body) => {
    const options = { credentials: 'same-origin', cache: 'no-store', headers: {} };
    if (body !== undefined) {
      options.method = 'POST';
      options.headers['Content-Type'] = 'application/json';
      if (csrf) options.headers['X-CSRF-Token'] = csrf;
      options.body = JSON.stringify(body);
    }
    try {
      const response = await fetch(path, options);
      return { status: response.status, data: await response.json() };
    } catch (error) {
      return { status: 0, data: { ok: false, error: tr('No se pudo conectar con el servidor local.') } };
    }
  };

  const loadTable = async () => {
    const reply = await api('/api/i18n');
    if (reply.data.ok) table = reply.data.table;
    document.documentElement.lang = reply.data.language || 'es';
  };

  const say = (text, error) => {
    notice = { text: text || '', error: Boolean(error) };
    const node = document.getElementById('status');
    if (node) {
      node.textContent = notice.text;
      node.className = notice.error ? 'error' : '';
      scheduleFit();
    }
  };

  const act = async (action, params, after) => {
    if (pending) return;
    pending = true;
    say(tr('Aplicando…'));
    render();
    const mine = session;
    const { status, data } = await api('/api/action', { action, params: params || {} });
    pending = false;
    if (mine !== session) return;
    if (status === 401) return showLogin(tr('La sesión terminó. Vuelve a entrar con un código.'));
    if (data.state) state = data.state;
    const languageChanged = action === 'set-language' && data.ok;
    if (languageChanged) await loadTable();  // textos fijos, etiquetas de papel y mensajes pasan al idioma nuevo
    if (mine !== session) return;
    if (after && data.ok) after(data);
    const done = languageChanged ? tr('Hecho.') : action === 'agent-open' ? tr('Se pidió abrir una terminal.') : (data.message || tr('Hecho.'));
    say(data.ok ? done : (data.error || tr('No se pudo completar la operación.')), !data.ok);
    render();
  };

  const toggle = (on, label, handler) => el('button', { type: 'button', 'aria-pressed': on ? 'true' : 'false', disabled: pending, text: label, on: { click: handler } });

  // Sin título (null) la sección no repite el encabezado de página; los h2 de sección no son enfocables.
  const section = (title, ...rows) => el('section', {}, title ? el('h2', { text: title }) : null, ...rows);
  // Etiqueta a la izquierda (.grow) y todos los controles juntos en un .ctl alineado a la derecha, con la misma altura.
  const grow = (title, detail) => el('div', { class: 'grow' }, el('div', { text: title }), detail ? el('div', { class: 'muted', text: detail }) : null);
  const row = (label, ...cells) => {
    const controls = cells.filter(Boolean);
    const lead = label && label.className === 'grow' ? [label] : [];
    if (!lead.length && label) controls.unshift(label);
    return el('div', { class: 'row' }, ...lead, controls.length ? el('div', { class: 'ctl' }, ...controls) : null);
  };
  const action = (label, name, params, extra) => el('button', { type: 'button', disabled: pending, text: label, on: { click: () => act(name, params, extra) } });

  const segmented = (options, current, onPick) => el('span', { class: 'bar' },
    ...options.map(([value, label]) => el('button', { type: 'button', disabled: pending, 'aria-pressed': value === current ? 'true' : 'false', text: label, on: { click: () => onPick(value) } })));

  const badge = (kind, text) => el('span', { class: 'badge ' + kind, text });
  // El estado va siempre con texto (no solo color): instalado y conexión del perfil.
  const sessionBadge = (agent) => agent.installation !== 'installed' ? null
    : ({ 'signed-in': () => badge('ok', tr('Sesión iniciada')), 'signed-out': () => badge('warn', tr('Sin sesión')) }[agent.session] || (() => badge('unknown', tr('Desconocida'))))();
  const agentBadges = (agent) => [
    agent.installation === 'installed' ? badge('ok', tr('Instalado')) : badge('warn', tr('No instalado')),
    { ready: () => badge('ok', tr('Conectado')), pending: () => badge('warn', tr('Pendiente')), error: () => badge('bad', tr('Error')) }[agent.setupState]?.(),
    sessionBadge(agent)];

  // Inicio de sesión. Solo Codex se inicia desde aquí (device-auth: se aprueba en el navegador con la cuenta de la persona).
  // Las demás CLI muestran el comando exacto para una terminal. Nada de credenciales: solo el enlace y el código de un solo uso.
  const LOGIN_URL = /^https:\/\/auth\.openai\.com\/codex\/device$/;
  const loginActive = () => Boolean(login) && (login.phase === 'starting' || login.phase === 'waiting');
  const stopPoll = () => { clearTimeout(pollTimer); pollTimer = null; };
  const schedulePoll = () => {
    stopPoll();
    if (loginActive()) pollTimer = setTimeout(poll, 2000);
  };
  async function poll() {
    pollTimer = null;
    const mine = session;
    const seq = loginSeq;
    const reply = await api('/api/state');
    if (mine !== session) return;
    if (reply.status === 401) return showLogin();
    if (reply.status === 0) { say(tr('Se perdió la conexión con el servidor local; se detuvo el sondeo. Pulsa Actualizar vista para reintentar.'), true); return; }
    if (reply.data.ok) {
      const wasActive = loginActive();
      const next = seq === loginSeq ? reply.data.login || null : login;
      const changed = JSON.stringify([state, login]) !== JSON.stringify([reply.data.state, next]);
      state = reply.data.state;
      if (seq === loginSeq) setLogin(next);
      if (changed) render();
      // De activo a final: el estado de esta respuesta puede ser anterior al fin del login; se vuelve a consultar de nuevo (fresh=1).
      if (wasActive && !loginActive()) return refresh();
    }
    schedulePoll();
  }
  const loginCall = async (name, params) => {
    if (pending) return;
    pending = true;
    loginSeq += 1;
    render();
    const mine = session;
    const wasActive = loginActive();
    const { status, data } = await api('/api/action', { action: name, params });
    loginSeq += 1;
    pending = false;
    if (mine !== session) return;
    if (status === 401) return showLogin(tr('La sesión terminó. Vuelve a entrar con un código.'));
    confirmLogin = Boolean(data.needsConfirm);
    if (data.ok) setLogin(data.login || null);
    say(data.ok ? '' : (data.error || tr('No se pudo completar la operación.')), !data.ok);
    render();
    // De activo a no activo (terminó antes de cancelar): las insignias pueden estar atrasadas.
    if (wasActive && !loginActive()) return refresh();
    schedulePoll();
  };
  const loginStart = (agent) => {
    if (agent.id !== 'codex' || agent.installation !== 'installed' || loginActive()) return null;
    if (confirmLogin) return el('span', { class: 'bar' }, el('span', { class: 'muted', text: tr('Ya hay una sesión; se reemplazará.') }),
      el('button', { type: 'button', disabled: pending, text: tr('Reemplazar sesión'), on: { click: () => loginCall('agent-login-start', { agent: 'codex', confirm: true }) } }),
      el('button', { type: 'button', text: tr('Cancelar'), on: { click: () => { confirmLogin = false; render(); } } }));
    return el('button', { type: 'button', disabled: pending, text: tr('Iniciar sesión'), on: { click: () => {
      if (agent.session === 'signed-in') { confirmLogin = true; render(); } else loginCall('agent-login-start', { agent: 'codex', confirm: false });
    } } });
  };
  const loginPanel = () => {
    if (!login) return null;
    const close = el('button', { type: 'button', disabled: pending, text: loginActive() ? tr('Cancelar') : tr('Entendido'), on: { click: () => loginCall('agent-login-cancel', {}) } });
    if (login.phase === 'starting') return el('div', { class: 'login-panel', role: 'status' }, el('p', { text: tr('Iniciando…') }), close);
    if (login.phase !== 'waiting') {
      return el('div', { class: 'login-panel', role: 'status' }, el('p', { text: login.message || tr('El inicio de sesión terminó.') }),
        login.command ? el('p', {}, el('span', { class: 'muted', text: tr('Puedes hacerlo a mano en una terminal:') + ' ' }), el('code', { text: login.command })) : null, close);
    }
    const code = login.code || '';
    const link = LOGIN_URL.test(login.url || '') ? el('a', { href: login.url, rel: 'noopener noreferrer', target: '_blank', text: login.url }) : null;
    return el('div', { class: 'login-panel', role: 'group', 'aria-label': tr('Inicio de sesión de Codex') },
      el('p', { text: tr('Abre este enlace, inicia sesión con tu cuenta y escribe el código:') }),
      link ? el('p', {}, link) : null,
      el('p', {}, el('code', { text: login.url || '' })),
      el('div', { class: 'login-code', text: code }),
      el('p', {}, el('button', { type: 'button', text: tr('Copiar código'), on: { click: () => copyText(code) } })),
      el('p', { class: 'muted', text: tr('No lo compartas; solo úsalo si lo pediste tú.') }),
      el('p', { role: 'status', text: tr('Esperando aprobación…') }), close);
  };
  const TERMINAL_LOGIN = { claude: 'claude auth login', muse: 'muse login', antigravity: 'agy login' };
  const copyText = async (text) => {
    try { await navigator.clipboard.writeText(text); say(tr('Copiado.')); } catch (error) { say(tr('No se pudo copiar; selecciónalo a mano.'), true); }
  };
  const loginRows = (agent) => {
    if (agent.installation !== 'installed') return [];
    if (agent.id === 'codex') return [row(grow(tr('Iniciar sesión'), tr('Se aprueba en tu navegador, con tu cuenta.')), loginStart(agent)), loginPanel()];
    const command = agent.id === 'pi' ? tr('pi auth login <proveedor>') : TERMINAL_LOGIN[agent.id];
    if (!command) return [];
    return [row(grow(tr('Iniciar sesión'), tr('Se inicia en tu terminal; vuelve y pulsa Actualizar vista.')), el('code', { text: command }),
      el('button', { type: 'button', text: tr('Copiar'), on: { click: () => copyText(command) } }))];
  };
  const agentName = (agent) => el('div', { class: 'grow' }, el('a', { href: '#ajustes/' + encodeURIComponent(agent.id), text: agent.name }),
    agent.version ? el('div', { class: 'muted', text: agent.version }) : null);
  const agentToggle = (agent) => toggle(agent.enabled, agent.enabled ? tr('Seleccionado') : tr('No seleccionado'), () => act('set-agent', { agent: agent.id, enabled: !agent.enabled }));

  const openButton = (agent) => agent.installation === 'installed' && agent.enabled && state.host?.canOpenTerminal !== false ? action(tr('Abrir'), 'agent-open', { agent: agent.id }) : null;

  const agentsSection = () => section(tr('Agentes'),
    ...state.agents.flatMap((agent) => [row(agentName(agent), ...agentBadges(agent), agentToggle(agent), openButton(agent), loginStart(agent)), agent.id === 'codex' ? loginPanel() : null]),
    row(grow(tr('Predeterminado'), state.launcher.detail),
      el('select', { 'aria-label': tr('Predeterminado'), disabled: pending, on: { change: (event) => act('set-default-agent', { agent: event.target.value }) } },
        el('option', { value: 'none', text: tr('Ninguno'), selected: !state.launcher.defaultAgent }),
        ...state.agents.filter((agent) => agent.enabled).map((agent) => el('option', { value: agent.id, text: agent.name, selected: agent.id === state.launcher.defaultAgent })))));

  // Páginas de agente: viven dentro de Ajustes (#ajustes/<id>, con el id tomado de la lista del estado).
  const agentLinks = () => section(tr('Agentes'), ...state.agents.map((agent) => row(agentName(agent), ...agentBadges(agent))));

  const agentPage = (agent) => [
    el('p', {}, el('a', { href: '#ajustes', text: tr('Volver a Ajustes') })),
    section(null, row(grow(agent.version || ''), ...agentBadges(agent), agentToggle(agent), openButton(agent)), ...loginRows(agent),
      ...state.components.map((component) => {
        const target = (component.targets || []).find((item) => item.agent === agent.id);
        const issue = (agent.setupIssues || []).find((item) => item.component === component.id);
        const mark = target && target.failed ? badge('bad', tr('Error')) : target && target.blocked ? badge('bad', tr('Bloqueado'))
          : issue ? badge('warn', tr('Pendiente')) : !target || !target.enabled ? null : badge('ok', tr('Conectado'));
        return row(grow(component.name, (issue && issue.detail) || (target && target.detail)), mark);
      }),
      // Una incidencia ya mostrada en la fila de su componente no se repite; solo lo no cubierto (p. ej. el equipo).
      ...(agent.setupIssues || []).filter((issue) => !state.components.some((item) => item.id === issue.component))
        .map((issue) => row(grow(issue.component === 'team' ? tr('Equipo') : issue.component, issue.detail), badge('warn', tr('Pendiente')))))];

  const goalsSection = () => section(tr('Objetivos'),
    ...state.goals.map((goal) => row(grow(goal.name, goal.line), goal.state === 'ok' ? badge('ok', tr('Activada')) : goal.state === 'pending' ? badge('warn', tr('Pendiente')) : goal.state === 'warning' ? badge('warn', tr('Aviso')) : null)));

  const componentsSection = () => section(tr('Funciones'),
    ...state.components.map((component) => row(
      grow(component.name, component.detail),
      toggle(component.enabled, component.enabled ? tr('Activada') : tr('Desactivada'), () => act('component', { component: component.id, action: component.enabled ? 'disable' : 'enable' })),
      component.id === 'design' && component.enabled && component.connectedCount < component.selectedCount
        ? action(tr('Conectar pendientes'), 'component', { component: component.id, action: 'enable' }) : null,
      action(tr('Comprobar'), 'component', { component: component.id, action: 'verify' }))));

  const designSection = () => {
    const design = state.design || { rows: [], notice: '' };
    return design.rows.length ? section(tr('Diseño'),
      ...design.rows.map((skill) => row(grow(skill.name, [skill.license, skill.repo, skill.commit].join(' · ')),
        el('span', { class: 'muted', text: skill.status }))),
      el('p', { class: 'muted', text: design.notice })) : null;
  };

  const teamSection = () => {
    const guard = state.team.usageGuard || { enabled: true, percent: 90 };
    const percent = el('input', { type: 'number', min: 50, max: 99, value: guard.percent, 'aria-label': tr('Porcentaje'), disabled: pending });
    const roles = Object.entries(state.team.roles || {});
    return section(null,
      row(grow(tr('Flujo GitHub por tarea')), toggle(state.team.githubFlow, state.team.githubFlow ? tr('Activada') : tr('Desactivada'), () => act('team-github', { enabled: !state.team.githubFlow }))),
      row(grow(tr('Prompts por especialidad')), toggle(state.team.specialtyPrompts, state.team.specialtyPrompts ? tr('Activada') : tr('Desactivada'), () => act('team-specialty', { enabled: !state.team.specialtyPrompts }))),
      row(grow(tr('Pruebas (tested)')), toggle(state.team.testedEnabled, state.team.testedEnabled ? tr('Activada') : tr('Desactivada'), () => act('team-tested', { enabled: !state.team.testedEnabled }))),
      row(grow(tr('Programar 2')), toggle(state.team.secondCoder, state.team.secondCoder ? tr('Activada') : tr('Desactivada'), () => act('team-second-coder', { enabled: !state.team.secondCoder }))),
      row(grow(tr('Límite de consumo')), toggle(guard.enabled, guard.enabled ? tr('Activada') : tr('Desactivada'), () => act('usage-guard', { enabled: !guard.enabled, percent: guard.percent })),
        percent, el('button', { type: 'button', disabled: pending, text: tr('Guardar'), on: { click: () => act('usage-guard', { enabled: guard.enabled, percent: Number.parseInt(percent.value, 10) || guard.percent }) } })),
      row(grow(tr('Ventana de medición')), segmented([[7, tr('7 días')], [30, tr('30 días')]], state.usageWindowDays, (days) => act('usage-window', { days }))),
      ...roles.map(([name, role]) => row(grow(roleLabel(name), [role.agent, role.model, role.effort].filter(Boolean).join(' · ')))),
      row(grow(tr('Papeles recomendados')), action(tr('Restablecer'), 'team-recommend')));
  };

  const meter = (label, value) => value === null || value === undefined ? null : el('div', { class: 'meter' },
    el('span', { class: 'muted', text: label }), el('progress', { max: 100, value, 'aria-label': label }), el('span', { class: 'pct', text: Math.round(value) + ' %' }));

  const usageSection = () => section(null,
    ...(state.usage.length ? state.usage.map((usage) => {
      const meters = [meter(tr('5 h'), usage.five), meter(tr('Semanal'), usage.weekly)].filter(Boolean);
      return el('div', { class: 'row' }, grow(usage.name, usage.tier), meters.length ? el('div', { class: 'meters' }, ...meters) : null);
    })
      : [row(grow(tr('Sin datos de consumo.')))]));

  const memorySection = () => {
    const settings = state.memory.backupSettings || {};
    const names = backups.map((name) => el('option', { value: name, text: name, selected: name === selectedBackup }));
    const chosen = selectedBackup || backups[0] || '';
    const confirm = el('input', { type: 'checkbox', id: 'confirm-restore', disabled: pending || !preview });
    return section(null,
      row(grow(tr('Respaldos automáticos'), state.memory.timer && state.memory.timer.detail), toggle(Boolean(settings.enabled), settings.enabled ? tr('Activada') : tr('Desactivada'), () => act('memory-schedule', { enabled: !settings.enabled }))),
      row(grow(tr('Proyectos con memoria'), String(state.memory.projectCount)), action(tr('Crear respaldo ahora'), 'memory-backup'), action(tr('Comprobar memoria'), 'memory-doctor')),
      row(grow(tr('Restaurar desde un respaldo'), backups.length ? tr('Solo se añaden memorias nuevas; nada se sobrescribe.') : tr('No hay respaldos en el destino configurado.')),
        el('select', { 'aria-label': tr('Respaldo'), disabled: pending || !backups.length, on: { change: (event) => { selectedBackup = event.target.value; preview = null; render(); } } }, ...names),
        el('button', { type: 'button', disabled: pending || !chosen, text: tr('Revisar'), on: { click: () => { selectedBackup = chosen; act('memory-preview', { name: chosen }, (data) => { preview = data.preview ? { ...data.preview, name: chosen } : null; }); } } })),
      preview ? row(grow(tr('Vista previa: {nuevas} nuevas, {iguales} iguales, {conflictos} conflictos', { nuevas: preview.newCount, iguales: preview.identicalCount, conflictos: preview.conflictCount })),
        el('label', {}, confirm, el('span', { text: ' ' + tr('Confirmo restaurar') })),
        el('button', { type: 'button', disabled: pending || preview.conflictCount > 0, text: tr('Restaurar'), on: { click: () => {
          if (!document.getElementById('confirm-restore').checked) return say(tr('Marca la confirmación para restaurar.'), true);
          const request = preview;
          act('memory-restore', { name: request.name, token: request.token, confirm: true }, () => { preview = null; });
        } } })) : null);
  };

  const maintenanceSection = () => section(tr('Mantenimiento'),
    row(grow(tr('Reparar conexiones de los perfiles marcados'), state.needsReconcile ? tr('Hay conexiones pendientes.') : ''), action(tr('Reparar'), 'reconcile-selected')),
    row(grow(tr('Actualizar solo lo instalado')), action(tr('Núcleo'), 'runtime-update', { component: 'core' }), action(tr('Memoria'), 'runtime-update', { component: 'memory' })));

  const languageSection = () => section(tr('Idioma'),
    row(segmented([['system', tr('Sistema')], ['es', 'Español'], ['en', 'English']], state.languagePreference, (language) => act('set-language', { language }))));

  const refresh = async () => {
    const mine = session;
    const seq = loginSeq;
    const [stateReply, backupReply] = await Promise.all([api('/api/state?fresh=1'), api('/api/backups')]);
    if (mine !== session) return;
    if (stateReply.status === 401) return showLogin();
    if (stateReply.data.ok) {
      state = stateReply.data.state;
      if (seq === loginSeq) setLogin(stateReply.data.login || null);
    }
    schedulePoll();
    backups = backupReply.data.ok ? backupReply.data.backups : [];
    render();
  };

  // Rutas de lista cerrada: la parte tras # solo se compara con estas páginas y con los ids de agente del estado.
  const PAGES = ['portada', 'equipo', 'consumo', 'memoria', 'ajustes'];
  const pageNames = () => ({ portada: tr('Portada'), equipo: tr('Equipo'), consumo: tr('Consumo'), memoria: tr('Memoria'), ajustes: tr('Ajustes') });
  const currentRoute = () => {
    let hash = '';
    try { hash = decodeURIComponent(location.hash.slice(1)); } catch (error) { hash = ''; }
    const [name, sub] = hash.split('/');
    const page = PAGES.includes(name) ? name : PAGES[0];
    return { page, agent: page === 'ajustes' && state.agents.find((agent) => agent.id === sub) || null };
  };

  const pageContent = (route) => {
    if (route.page === 'equipo') return [teamSection()];
    if (route.page === 'consumo') return [usageSection()];
    if (route.page === 'memoria') return [memorySection()];
    if (route.page === 'ajustes') return route.agent ? agentPage(route.agent) : [agentLinks(), componentsSection(), designSection(), maintenanceSection(), languageSection()];
    return [el('p', { class: 'muted', text: state.summary && state.summary.text }), goalsSection(), agentsSection()];
  };

  // El foco sobrevive al repintado de la misma página (enlaces de navegación por id, el resto por posición);
  // al cambiar de página (o entrar) pasa al encabezado de la nueva, y los avisos anteriores se descartan.
  let focus = null;
  let paintedKey = null;
  const focusables = () => [...app.querySelectorAll('a[href], button, select, input')];

  const render = () => {
    if (!state) return;
    const route = currentRoute();
    const key = route.page + '/' + (route.agent ? route.agent.id : '');
    const changed = key !== paintedKey;
    const index = focusables().indexOf(document.activeElement);
    const onHeading = document.activeElement.id === 'page-heading';
    focus = changed ? null : onHeading ? { id: 'page-heading' } : index >= 0 ? { id: document.activeElement.id, index } : focus;
    if (changed) { notice = { text: '', error: false }; confirmLogin = false; }
    paintedKey = key;
    document.documentElement.lang = state.language;
    document.title = 'AI Team · ' + (route.agent ? route.agent.name : pageNames()[route.page]);
    const header = el('header', {}, el('h1', { text: 'AI Team' }),
      el('span', { class: 'bar' },
        el('span', { class: 'muted', text: state.pluginVersion }),
        el('button', { type: 'button', disabled: pending, text: tr('Actualizar vista'), on: { click: () => refresh() } }),
        el('button', { type: 'button', text: tr('Salir'), on: { click: async () => { await api('/api/logout', {}); csrf = null; showLogin(); } } })));
    const nav = el('nav', { 'aria-label': tr('Navegación') }, ...PAGES.map((page) => el('a', { id: 'nav-' + page, href: '#' + page, 'aria-current': route.page === page ? 'page' : false, text: pageNames()[page] })));
    app.replaceChildren(header, el('div', { class: 'shell' }, nav,
      el('div', { class: 'content' }, el('h2', { id: 'page-heading', tabindex: -1, text: route.agent ? route.agent.name : pageNames()[route.page] }),
        el('div', { id: 'status', role: 'status', 'aria-live': 'polite', class: notice.error ? 'error' : '', text: notice.text }), ...pageContent(route))));
    scheduleFit();
    if (changed) {
      window.scrollTo(0, 0);
      const heading = document.getElementById('page-heading');
      if (heading) heading.focus();
      return;
    }
    const target = focus && (focus.id ? document.getElementById(focus.id) : focusables()[focus.index]);
    if (target) target.focus();
  };
  window.addEventListener('hashchange', () => render());

  // Como ventana de aplicación (--app / standalone) la ventana se ajusta al contenido; en una pestaña normal no hace nada.
  // Solo se llama tras pintar (nunca desde un evento resize), así que ajustarse a sí misma no provoca bucle.
  // Dos pasos únicos: primero el ancho y, tras el reflow, el alto (el texto ajusta de línea según el ancho).
  // Si el tamaño actual ya no es el que aplicó la última vez, la persona cambió la ventana a mano y no se toca.
  // Con zoom o pantalla escalada (devicePixelRatio distinto de 1) el marco (px de pantalla) y el contenido (px CSS)
  // no se pueden sumar sin error, y reajustar haría crecer la ventana en cada pintado: no se ajusta.
  const FIT_REM = 46;
  const FIT_TOLERANCE = 8;
  let fitTimer = null;
  let lastFit = null;
  const fitWindow = () => {
    try {
      const asApp = typeof window.matchMedia === 'function' && ['standalone', 'minimal-ui', 'window-controls-overlay'].some((mode) => window.matchMedia('(display-mode: ' + mode + ')').matches);
      if (!asApp || typeof window.resizeTo !== 'function' || (window.devicePixelRatio || 1) !== 1) return;
      const userResized = () => lastFit !== null && (Math.abs(window.outerWidth - lastFit.width) > FIT_TOLERANCE || Math.abs(window.outerHeight - lastFit.height) > FIT_TOLERANCE);
      if (userResized()) return;
      const fitHeight = () => {
        try {
          if (userResized()) return;
          const height = Math.round(Math.min(app.getBoundingClientRect().height, window.screen.availHeight * 0.9) + window.outerHeight - window.innerHeight);
          if (Math.abs(height - window.outerHeight) <= FIT_TOLERANCE) return;
          lastFit = { width: window.outerWidth, height };
          window.resizeTo(window.outerWidth, height);
        } catch (error) { /* sin permiso para redimensionar: la ventana queda como está */ }
      };
      const rem = parseFloat(window.getComputedStyle(document.documentElement).fontSize) || 16;
      const width = Math.round(Math.min(FIT_REM * rem, window.screen.availWidth) + window.outerWidth - window.innerWidth);
      if (Math.abs(width - window.outerWidth) <= FIT_TOLERANCE) return fitHeight();
      lastFit = { width, height: window.outerHeight };
      window.resizeTo(width, window.outerHeight);
      if (typeof window.requestAnimationFrame === 'function') window.requestAnimationFrame(fitHeight);
      else setTimeout(fitHeight, 16);
    } catch (error) { /* sin permiso para redimensionar: la ventana queda como está */ }
  };
  const scheduleFit = () => { clearTimeout(fitTimer); fitTimer = setTimeout(fitWindow, 120); };

  function showLogin(message) {
    session += 1;
    stopPoll();
    setLogin(null);
    confirmLogin = false;
    state = null;
    focus = null;
    paintedKey = null;
    const input = el('input', { id: 'code', type: 'text', autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', maxlength: 12, 'aria-label': tr('Código de acceso') });
    const submit = async (event) => {
      event.preventDefault();
      const { data } = await api('/api/login', { code: input.value });
      input.value = '';
      if (data.ok) {
        csrf = data.csrf;
        say('');
        return refresh();
      }
      showLogin(data.closed ? data.error : tr('Código incorrecto. Intentos restantes: {n}', { n: data.remaining === undefined ? 0 : data.remaining }));
    };
    app.replaceChildren(el('form', { class: 'login', on: { submit } },
      el('h1', { text: 'AI Team' }),
      el('p', { class: 'muted', text: tr('Escribe el código que mostró ai-team web start en la terminal.') }),
      message ? el('p', { role: 'alert', text: message }) : null,
      input, el('button', { type: 'submit', text: tr('Entrar') })));
    scheduleFit();
    input.focus();
  }

  const start = async () => {
    await loadTable();
    const session = await api('/api/session');
    if (session.data.authenticated) {
      csrf = session.data.csrf;
      return refresh();
    }
    showLogin();
  };

  start();
})();
