'use strict';
// Ejecuta web/app.js real con un DOM mínimo y comprueba dónde queda el foco. Uso: node web_dom_check.js <ruta de app.js>
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

const matches = (node, token) => {
  const [, tag, attr] = /^(\w+)(?:\[(\w+)\])?$/.exec(token.trim());
  return node.tag === tag && (!attr || attr in node.attrs);
};
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.own = ''; }
  get textContent() { return this.own + this.children.map((child) => child.textContent).join(''); }
  set textContent(value) { this.own = String(value); this.children = []; }
  get id() { return this.attrs.id || ''; }
  get className() { return this.attrs.class || ''; }
  set className(value) { this.attrs.class = value; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(name, handler) { (this.listeners[name] = this.listeners[name] || []).push(handler); }
  fire(name) { for (const handler of this.listeners[name] || []) handler({ preventDefault() {}, target: this }); }
  append(...nodes) {
    for (const node of nodes) {
      if (typeof node === 'string') {
        const text = new Node('#text');
        text.own = node;
        this.children.push(text);
      } else this.children.push(node);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); document.activeElement = body; }
  // Como un navegador: solo recibe el foco lo enfocable (a, button, select, input) o lo que lleva tabindex.
  focus() {
    const focusable = ['a', 'button', 'select', 'input'].includes(this.tag) || 'tabindex' in this.attrs;
    if (focusable && !('disabled' in this.attrs)) document.activeElement = this;
  }
  all(selector) {
    const found = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (selector.split(',').some((token) => matches(child, token))) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
  querySelectorAll(selector) { return this.all(selector); }
  querySelector(selector) { return this.all(selector)[0] || null; }
}
const body = new Node('body');
const app = new Node('main');
app.attrs.id = 'app';
body.append(app);
const document = {
  activeElement: body, documentElement: { lang: '' }, title: '',
  createElement: (tag) => new Node(tag),
  getElementById: (id) => (id === 'app' ? app : body.all('a, button, select, input, div, h2, span').find((node) => node.id === id) || null),
};
const windowListeners = {};
let scrolls = 0;
let standalone = false;
const resizes = [];
const window = {
  addEventListener: (name, handler) => { windowListeners[name] = handler; }, scrollTo: () => { scrolls += 1; },
  // Ventana de aplicación simulada: marco de 16x60 px.
  matchMedia: (query) => ({ matches: standalone && query === '(display-mode: standalone)' }),
  getComputedStyle: () => ({ fontSize: '16px' }),
  screen: { availWidth: 1920, availHeight: 1000 },
  innerWidth: 960, innerHeight: 700, outerWidth: 976, outerHeight: 760,
  resizeTo: (width, height) => { resizes.push([width, height]); window.outerWidth = width; window.outerHeight = height; window.innerWidth = width - 16; window.innerHeight = height - 60; },
};
app.getBoundingClientRect = () => ({ height: 500 });
const location = { hash: '' };

const agents = [
  { id: 'claude', name: 'Claude', installation: 'installed', version: '1', enabled: true, setupState: 'ready', setupIssues: [], session: 'signed-in' },
  { id: 'codex', name: 'Codex', installation: 'installed', version: '2', enabled: true, setupState: 'error', setupIssues: [{ component: 'memory', detail: 'No conecta' }], session: 'signed-out' },
  { id: 'muse', name: 'Muse', installation: 'installed', version: '3', enabled: false, setupState: 'ready', setupIssues: [] },  // sin campo session: desconocida
  { id: 'pi', name: 'Pi', installation: 'installed', version: '4', enabled: false, setupState: 'ready', setupIssues: [], session: 'unknown' },
  { id: 'antigravity', name: 'Antigravity', installation: 'installed', version: '5', enabled: false, setupState: 'ready', setupIssues: [], session: 'unknown' },
  { id: 'claude-2', name: 'Claude 2', installation: 'missing', version: '', enabled: false, setupState: 'pending', setupIssues: [], session: 'unknown' },
];
const state = {
  language: 'es', languagePreference: 'system', pluginVersion: '1.0', summary: { text: 'Todo' }, agents,
  components: [{ id: 'memory', name: 'Memoria', enabled: true, detail: '', targets: [{ agent: 'codex', enabled: true, verified: false, detail: 'x' }] }],
  goals: [{ id: 'memory', name: 'Memoria compartida', enabled: true, state: 'ok', line: '2 proyectos' },
    { id: 'tools', name: 'Seguridad', enabled: true, state: 'warning', line: 'falta una' }],
  launcher: { defaultAgent: '', detail: '' }, team: { githubFlow: false, secondCoder: false, usageGuard: { enabled: true, percent: 90 }, roles: {} },
  memory: { backupSettings: {}, timer: {}, projectCount: 0 }, usage: [], usageWindowDays: 7,
  design: { rows: [{ name: 'impeccable', purpose: 'Pulir interfaces', license: 'Apache-2.0', repo: 'a/impeccable', commit: '1234567', status: 'Sin descargar' }], notice: 'Aviso de diseño' },
};
let expire = false;
let loggedIn = true;
let loginView = null;  // lo que el servidor devolvería como `login` de esta sesión
const loginCalls = [];
const openCalls = [];
const componentCalls = [];
let statePolls = 0;
const stateRequests = [];
let serverDown = false;
let staleSession = null;
let slow = null;  // 'fresh' o 'plain': esas lecturas de estado se retienen en `held` hasta liberarlas
const held = [];
const copied = [];
const navigator = { clipboard: { writeText: async (text) => { copied.push(text); } } };
const fetch = async (rawPath, options) => {
  const path = rawPath.split('?')[0];
  if (path === '/api/state') stateRequests.push(rawPath);
  if (serverDown && path === '/api/state') throw new Error('down');
  const reply = (status, data) => ({ status, json: async () => data });
  if (path === '/api/i18n') return reply(200, { ok: true, table: {}, language: 'es' });
  if (path === '/api/session') return reply(200, { authenticated: loggedIn, csrf: 'c' });
  if (path === '/api/state') {
    statePolls += 1;
    // staleSession: una lectura sin fresh=1 aún devuelve la sesión anterior de Codex (instantánea previa al fin del login).
    const view = staleSession && !rawPath.includes('fresh=1') ? { ...state, agents: state.agents.map((a) => a.id === 'codex' ? { ...a, session: staleSession } : a) } : state;
    const seen = loginView;  // como el servidor: el login se lee antes de que la respuesta llegue
    if (slow === (rawPath.includes('fresh=1') ? 'fresh' : 'plain')) await new Promise((resolve) => held.push(resolve));
    return reply(200, { ok: true, state: view, login: seen });
  }
  if (path === '/api/action' && options && /^agent-login-/.test(JSON.parse(options.body).action)) {
    const call = JSON.parse(options.body);
    loginCalls.push(call);
    // Como el servidor: cancelar un inicio activo deja su vista final; cancelar uno terminado lo olvida.
    if (call.action === 'agent-login-cancel') loginView = loginView && ['starting', 'waiting'].includes(loginView.phase) ? { agent: 'codex', phase: 'cancelled', message: 'Inicio de sesión cancelado.' } : null;
    else if (call.params.confirm || state.agents[1].session !== 'signed-in') loginView = { agent: 'codex', phase: 'waiting', url: loginUrl, code: 'ABCD-12345' };
    else return reply(409, { ok: false, error: 'Ya hay una sesión iniciada', needsConfirm: true });
    return reply(200, { ok: true, login: loginView });
  }
  if (path === '/api/backups') return reply(200, { ok: true, backups: [] });
  if (path === '/api/login') { loggedIn = true; return reply(200, { ok: true, csrf: 'c' }); }
  if (path === '/api/logout') return reply(200, { ok: true });
  if (path === '/api/action' && JSON.parse(options.body).action === 'agent-open') {
    const call = JSON.parse(options.body);
    openCalls.push(call.params);
    return call.params.agent === 'codex' ? reply(200, { ok: false, error: 'WSL sin cmd.exe' })
      : reply(200, { ok: true, state, message: 'Lanzamiento solicitado' });
  }
  if (path === '/api/action' && JSON.parse(options.body).action === 'component') componentCalls.push(JSON.parse(options.body).params);
  if (path === '/api/action') return expire ? reply(401, { ok: false }) : reply(200, { ok: true, state, message: 'Hecho.' });
  throw new Error(path);
};

let loginUrl = 'https://auth.openai.com/codex/device';
const settle = async () => { for (let i = 0; i < 10; i += 1) await new Promise((resolve) => setImmediate(resolve)); };
const active = () => document.activeElement;
const button = (label) => app.all('button').find((node) => node.textContent === label);
const later = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const go = async (hash) => { location.hash = hash; windowListeners.hashchange(); await settle(); };

(async () => {
  vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), { document, window, location, fetch, Promise, setTimeout, clearTimeout, navigator, JSON });
  await settle();
  assert.strictEqual(active().tag, 'h2', 'al entrar el foco va al encabezado');
  const entry = active();
  assert.ok('tabindex' in entry.attrs, 'el encabezado tiene tabindex para poder recibir el foco');
  const bare = new Node('h2');
  bare.focus();
  assert.strictEqual(active(), entry, 'sin tabindex un h2 no recibe el foco: el simulador lo rechaza');
  bare.attrs.tabindex = '-1';
  bare.focus();
  assert.strictEqual(active(), bare, 'con tabindex sí');
  entry.focus();

  // Cambio de ruta (Ajustes → agente): el foco va al encabezado de la página nueva, nunca a un control.
  await go('#ajustes');
  assert.strictEqual(active().tag, 'h2');
  for (const piece of ['impeccable', 'Apache-2.0 · a/impeccable · 1234567', 'Sin descargar', 'Aviso de diseño']) {
    assert.ok(app.textContent.includes(piece), 'los ajustes describen las skills de diseño: ' + piece);
  }
  // Diseño activado sin conectar (p. ej. descarga fallida): se puede reintentar desde aquí.
  assert.ok(!button('Conectar pendientes'), 'sin pendientes no hay reintento');
  state.components.push({ id: 'design', name: 'Diseño', enabled: true, selectedCount: 2, connectedCount: 0, detail: '', targets: [] });
  await go('#portada');
  await go('#ajustes');
  assert.ok(button('Conectar pendientes'), 'hay reintento de Diseño');
  button('Conectar pendientes').fire('click');
  await settle();
  assert.strictEqual(JSON.stringify(componentCalls.pop()), JSON.stringify({ component: 'design', action: 'enable' }));
  state.components.pop();
  await go('#ajustes/codex');
  assert.strictEqual(active().tag, 'h2');
  assert.strictEqual(active().textContent, 'Codex', 'el foco nombra la página');
  assert.ok(app.textContent.includes('No conecta'), 'la página del agente explica el fallo');
  assert.strictEqual(app.textContent.split('No conecta').length, 2, 'la incidencia no se duplica con la fila del componente');
  await go('#equipo');
  assert.strictEqual(active().textContent, 'Equipo');
  assert.ok(scrolls >= 3, 'cada cambio de página vuelve arriba');

  // Acción en la misma página: el foco se conserva en el mismo control; al cambiar de página el aviso se limpia.
  await go('#portada');
  assert.ok(app.textContent.includes('2 proyectos'), 'la portada muestra los objetivos');
  assert.ok(app.all('span').some((node) => node.className === 'badge warn' && node.textContent === 'Aviso'), 'el estado warning lleva insignia con texto');
  // Foco en el encabezado y repintado de la misma página con una acción en curso: vuelve al encabezado nuevo.
  document.getElementById('page-heading').focus();
  button('Seleccionado').fire('click');
  assert.strictEqual(active().id, 'page-heading', 'con la acción en curso el foco sigue en el encabezado');
  await settle();
  assert.strictEqual(active().id, 'page-heading', 'y tras terminar');
  button('Seleccionado').focus();
  button('Seleccionado').fire('click');
  await settle();
  assert.strictEqual(active().tag, 'button');
  assert.strictEqual(active().textContent, 'Seleccionado', 'el foco sigue en el interruptor tras repintar');
  assert.strictEqual(document.getElementById('status').textContent, 'Hecho.');
  await go('#equipo');
  assert.strictEqual(document.getElementById('status').textContent, '', 'el aviso anterior se descarta al cambiar de página');

  // Sesión caducada: el foco va al campo del código y, al entrar, al encabezado y no a «Salir».
  expire = true;
  await go('#portada');
  button('Seleccionado').fire('click');
  await settle();
  assert.strictEqual(active().id, 'code');
  expire = false;
  app.all('form')[0].fire('submit');
  await settle();
  assert.strictEqual(active().tag, 'h2');
  assert.notStrictEqual(active().textContent, 'Salir');

  // Estado de sesión por agente: insignia con texto (no solo color); sin instalar no se muestra.
  await go('#portada');
  const badges = (kind, text) => app.all('span').filter((node) => node.className === `badge ${kind}` && node.textContent === text).length;
  assert.strictEqual(badges('ok', 'Sesión iniciada'), 1, 'claude tiene sesión');
  assert.strictEqual(badges('warn', 'Sin sesión'), 1, 'codex sin sesión');
  assert.strictEqual(badges('unknown', 'Desconocida'), 3, 'muse (sin dato), pi y antigravity (unknown)');
  assert.strictEqual(badges('ok', 'Sesión iniciada') + badges('warn', 'Sin sesión') + badges('unknown', 'Desconocida'), 5, 'claude-2, sin instalar, no muestra sesión');
  await go('#ajustes/codex');
  assert.strictEqual(badges('warn', 'Sin sesión'), 1, 'la página del agente también la muestra');

  // Inicio de sesión de Codex: enlace validado, código grande con aviso, sondeo solo mientras hay trabajo, cancelar.
  const panelText = () => app.all('div').filter((node) => node.className === 'login-panel').map((node) => node.textContent).join('|');
  assert.strictEqual(panelText(), '', 'sin trabajo no hay panel');
  button('Iniciar sesión').fire('click');
  await settle();
  assert.deepStrictEqual(loginCalls.pop(), { action: 'agent-login-start', params: { agent: 'codex', confirm: false } });
  assert.ok(app.all('div').some((node) => node.className === 'login-code' && node.textContent === 'ABCD-12345'), 'el código se muestra grande');
  const link = app.all('a').find((node) => node.attrs.href === 'https://auth.openai.com/codex/device');
  assert.ok(link && link.attrs.rel.includes('noopener') && link.attrs.target === '_blank', 'enlace al sitio exacto, con rel=noopener');
  for (const text of ['No lo compartas; solo úsalo si lo pediste tú.', 'Esperando aprobación…']) assert.ok(panelText().includes(text), text);
  assert.ok(panelText().includes('https://auth.openai.com/codex/device'), 'y copiable como texto');
  assert.ok(button('Cancelar'), 'se puede cancelar');
  assert.strictEqual(button('Iniciar sesión'), undefined, 'no se puede lanzar otro mientras tanto');
  const polls = statePolls;
  await later(2300);
  assert.ok(statePolls > polls, 'mientras espera se sondea el estado');
  button('Cancelar').fire('click');
  await settle();
  assert.deepStrictEqual(loginCalls.pop(), { action: 'agent-login-cancel', params: {} });
  assert.ok(panelText().includes('Inicio de sesión cancelado.'), 'cancelado: se dice');
  assert.ok(!app.textContent.includes('ABCD-12345'), 'y el código desaparece de la pantalla');
  button('Entendido').fire('click');
  await settle();
  assert.strictEqual(panelText(), '', 'entendido: el panel desaparece');
  loginCalls.pop();
  const idle = statePolls;
  await later(2300);
  assert.strictEqual(statePolls, idle, 'sin trabajo no se sondea');

  // «Actualizar vista» fuerza la consulta de las sesiones.
  button('Actualizar vista').fire('click');
  await settle();
  assert.ok(stateRequests.includes('/api/state?fresh=1'), 'la petición pide sesiones nuevas');

  // «Copiar código» copia solo el código; una fase final sin mensaje no deja el panel vacío.
  button('Iniciar sesión').fire('click');
  await settle();
  button('Copiar código').fire('click');
  await settle();
  assert.deepStrictEqual(copied, ['ABCD-12345']);
  assert.ok(app.textContent.includes('Copiado.'));
  loginView = { agent: 'codex', phase: 'expired', message: null };
  await later(2300);
  assert.ok(panelText().includes('El inicio de sesión terminó.'), 'caducado sin mensaje: texto de reserva, no vacío');
  button('Entendido').fire('click');
  await settle();

  // El sondeo solo repinta si algo cambió y se detiene, avisando, si el servidor deja de responder.
  loginView = { agent: 'codex', phase: 'waiting', url: loginUrl, code: 'ABCD-12345' };
  button('Actualizar vista').fire('click');
  await settle();
  const painted = app.all('div').find((node) => node.className === 'login-code');
  await later(2300);
  assert.strictEqual(app.all('div').find((node) => node.className === 'login-code'), painted, 'sin cambios no se repinta');
  serverDown = true;
  await later(2300);
  assert.ok(app.textContent.includes('Se perdió la conexión con el servidor local'), 'avisa de que el servidor no responde');
  const stopped = statePolls;
  serverDown = false;
  await later(2300);
  assert.strictEqual(statePolls, stopped, 'y deja de sondear');
  loginView = null;
  button('Actualizar vista').fire('click');
  await settle();

  // Una dirección que no es exactamente la de Codex no se convierte en enlace.
  loginUrl = 'https://auth.openai.com.evil.test/codex/device';
  button('Iniciar sesión').fire('click');
  await settle();
  assert.ok(app.all('div').some((node) => node.className === 'login-code'), 'el código sí se muestra');
  assert.ok(!app.all('a').some((node) => /evil/.test(node.attrs.href || '')), 'pero no hay enlace pulsable');
  button('Cancelar').fire('click');
  await settle();
  loginUrl = 'https://auth.openai.com/codex/device';

  // Con una sesión ya iniciada pide confirmar antes de reemplazarla.
  agents[1].session = 'signed-in';
  await go('#portada');
  await go('#ajustes/codex');
  const callsBefore = loginCalls.length;
  button('Iniciar sesión').fire('click');
  await settle();
  assert.strictEqual(loginCalls.length, callsBefore, 'sin confirmar no se llama al servidor');
  assert.ok(app.textContent.includes('Ya hay una sesión; se reemplazará.'));
  button('Cancelar').fire('click');
  await settle();
  assert.ok(!app.textContent.includes('Ya hay una sesión; se reemplazará.'), 'cancelar descarta la confirmación');
  button('Iniciar sesión').fire('click');
  await settle();
  button('Reemplazar sesión').fire('click');
  await settle();
  assert.deepStrictEqual(loginCalls.pop(), { action: 'agent-login-start', params: { agent: 'codex', confirm: true } });
  button('Cancelar').fire('click');
  await settle();
  loginCalls.length = 0;
  agents[1].session = 'signed-out';

  // Al pasar de activo a final se vuelve a consultar con fresh=1: la insignia refleja la sesión nueva aunque la instantánea sea anterior.
  await go('#portada');
  await go('#ajustes/codex');
  button('Iniciar sesión').fire('click');
  await settle();
  assert.ok(app.all('div').some((node) => node.className === 'login-code'), 'esperando aprobación');
  staleSession = 'signed-out';
  agents[1].session = 'signed-in';
  loginView = { agent: 'codex', phase: 'done', message: 'Sesión iniciada.' };
  const freshBefore = stateRequests.filter((path) => path === '/api/state?fresh=1').length;
  await later(2600);
  assert.ok(stateRequests.filter((path) => path === '/api/state?fresh=1').length > freshBefore, 'activo → final pide fresh=1');
  assert.ok(app.all('span').some((node) => node.className === 'badge ok' && node.textContent === 'Sesión iniciada'), 'la insignia refleja la sesión nueva');
  assert.ok(!app.all('span').some((node) => node.className === 'badge warn' && node.textContent === 'Sin sesión'), 'ya no dice «Sin sesión»');
  staleSession = null;
  loginView = null;
  agents[1].session = 'signed-out';
  button('Actualizar vista').fire('click');
  await settle();
  loginCalls.length = 0;

  // Activo → sin login (Cancelar justo tras terminar, o descartado desde otra pestaña): también se consulta con fresh=1.
  const freshCount = () => stateRequests.filter((path) => path === '/api/state?fresh=1').length;
  for (const [name, end] of [
    ['Cancelar', async () => { button('Cancelar').fire('click'); await settle(); }],
    ['sondeo', async () => { loginView = null; await later(2600); }],
  ]) {
    button('Iniciar sesión').fire('click');
    await settle();
    staleSession = 'signed-out';
    agents[1].session = 'signed-in';
    const before = freshCount();
    await end();
    assert.strictEqual(freshCount(), before + 1, `${name}: activo → null pide fresh=1 una sola vez`);
    assert.ok(app.all('span').some((node) => node.className === 'badge ok' && node.textContent === 'Sesión iniciada'), `${name}: la insignia refleja la sesión nueva`);
    staleSession = null;
    agents[1].session = 'signed-out';
    button('Actualizar vista').fire('click');
    await settle();
  }
  loginCalls.length = 0;

  // Una lectura lenta lanzada antes de un clic no pisa el login más nuevo que dejó ese clic.
  const release = async () => { slow = null; held.splice(0).forEach((resolve) => resolve()); await settle(); };
  const click = async (label) => { button(label).fire('click'); await settle(); };
  const hasCode = () => app.all('div').some((node) => node.className === 'login-code' && node.textContent === 'ABCD-12345');
  const hasLink = () => app.all('a').some((node) => node.attrs.href === 'https://auth.openai.com/codex/device');
  // fresh=1 lento tras Cancelar, y entre medias «Iniciar sesión».
  await click('Iniciar sesión');
  slow = 'fresh';
  await click('Cancelar');
  assert.strictEqual(held.length, 1, 'el fresh=1 de Cancelar está en vuelo');
  await click('Iniciar sesión');
  await release();
  assert.ok(hasCode() && hasLink(), 'la respuesta atrasada conserva enlace y código');
  const after = statePolls;
  await later(2300);
  assert.ok(statePolls > after, 'y el sondeo sigue');
  // fresh=1 lento tras Cancelar, y entre medias «Entendido».
  slow = 'fresh';
  await click('Cancelar');
  await click('Entendido');
  await release();
  assert.strictEqual(panelText(), '', 'la respuesta atrasada no hace reaparecer el panel');
  // Sondeo lento en vuelo mientras se cancela: no devuelve el código ya cancelado.
  await click('Iniciar sesión');
  slow = 'plain';
  await later(2300);
  assert.strictEqual(held.length, 1, 'hay un sondeo en vuelo');
  await click('Cancelar');
  await release();
  assert.ok(!hasCode() && panelText().includes('Inicio de sesión cancelado.'), 'el sondeo atrasado no revive el código');
  await click('Entendido');
  loginCalls.length = 0;

  // El resto de agentes: se muestra el comando exacto, que se ejecuta en su terminal; nunca se lanza desde la web.
  for (const [id, command] of [['claude', 'claude auth login'], ['muse', 'muse login'], ['antigravity', 'agy login'], ['pi', 'pi auth login <proveedor>']]) {
    await go(`#ajustes/${id}`);
    assert.ok(app.all('code').some((node) => node.textContent === command), `${id}: comando ${command}`);
    assert.ok(app.textContent.includes('Se inicia en tu terminal; vuelve y pulsa Actualizar vista.'), id);
    assert.strictEqual(button('Iniciar sesión'), undefined, `${id}: sin botón que lance nada`);
  }
  assert.deepStrictEqual(loginCalls, []);
  await go('#ajustes/claude-2');
  assert.ok(!app.textContent.includes('Se inicia en tu terminal'), 'sin instalar no hay inicio de sesión');

  // «Abrir»: solo en agentes instalados y seleccionados, en la portada y en su página; dice qué pasó.
  const openButtons = () => app.all('button').filter((node) => node.textContent === 'Abrir');
  const status = () => document.getElementById('status').textContent;
  await go('#portada');
  assert.strictEqual(openButtons().length, 2, 'claude y codex; el resto no está seleccionado o no está instalado');
  openButtons()[0].fire('click');
  await settle();
  assert.strictEqual(status(), 'Se pidió abrir una terminal.');
  openButtons()[1].fire('click');
  await settle();
  assert.strictEqual(status(), 'WSL sin cmd.exe', 'el error se muestra tal cual');
  for (const id of ['muse', 'claude-2']) {
    await go(`#ajustes/${id}`);
    assert.strictEqual(openButtons().length, 0, `${id}: sin botón`);
  }
  await go('#ajustes/claude');
  assert.strictEqual(openButtons().length, 1);
  openButtons()[0].fire('click');
  await settle();
  assert.strictEqual(JSON.stringify(openCalls), JSON.stringify([{ agent: 'claude' }, { agent: 'codex' }, { agent: 'claude' }]));

  // Sin forma de abrir una terminal no se ofrece el botón.
  state.host = { canOpenTerminal: false };
  await go('#portada');
  assert.strictEqual(openButtons().length, 0, 'sin terminal no hay «Abrir»');
  delete state.host;

  // En pestaña normal (sin display-mode de app) la ventana no se toca.
  await go('#equipo');
  await later(200);
  assert.deepStrictEqual(resizes, [], 'en una pestaña normal no se redimensiona');

  // Como ventana de aplicación se ajusta al contenido: 46rem de ancho y su alto, más el marco; en dos pasos.
  standalone = true;
  await go('#consumo');
  await later(200);
  assert.deepStrictEqual(resizes, [[46 * 16 + 16, 760], [46 * 16 + 16, 500 + 60]], 'ancho primero y después el alto más el marco');
  await go('#memoria');
  await later(200);
  assert.strictEqual(resizes.length, 2, 'sin cambios mayores de 8 px no vuelve a redimensionar');
  app.getBoundingClientRect = () => ({ height: 5000 });
  await go('#ajustes');
  await later(200);
  assert.strictEqual(resizes.length, 3);
  assert.strictEqual(resizes[2][1], 900 + 60, 'el alto se limita al 90 % de la pantalla útil');
  // El alto depende del ancho: se ajusta el ancho, se espera al reflow y se mide el alto en un segundo paso.
  const before = resizes.length;
  window.getComputedStyle = () => ({ fontSize: '20px' });
  app.getBoundingClientRect = () => ({ height: window.innerWidth >= 900 ? 400 : 700 });
  await go('#equipo');
  await later(200);
  assert.deepStrictEqual(resizes.slice(before), [[46 * 20 + 16, 960], [46 * 20 + 16, 400 + 60]], 'ancho primero y alto medido tras el reflow');
  await go('#memoria');
  await later(200);
  assert.strictEqual(resizes.length, before + 2, 'ya ajustada: no vuelve a redimensionar');

  // Si la persona cambia el tamaño a mano, no se reajusta.
  const manual = [window.outerWidth, window.outerHeight, window.innerWidth, window.innerHeight];
  window.outerWidth = 1400; window.innerWidth = 1384; window.outerHeight = 800; window.innerHeight = 740;
  await go('#consumo');
  await later(200);
  assert.strictEqual(resizes.length, before + 2, 'tamaño cambiado a mano: no se reajusta');
  [window.outerWidth, window.outerHeight, window.innerWidth, window.innerHeight] = manual;

  // Con devicePixelRatio distinto de 1 no se ajusta (el marco y el contenido no están en la misma unidad): no crece.
  window.getComputedStyle = () => ({ fontSize: '16px' });
  window.devicePixelRatio = 2;
  for (const page of ['#portada', '#equipo', '#portada']) {
    await go(page);
    await later(200);
  }
  assert.strictEqual(resizes.length, before + 2, 'con zoom o pantalla escalada no crece entre pintados');
  window.devicePixelRatio = 1;
  await go('#ajustes');
  await later(200);
  assert.ok(resizes.length > before + 2, 'con devicePixelRatio 1 sí se ajusta');
  window.resizeTo = () => { throw new Error('sin permiso'); };
  app.getBoundingClientRect = () => ({ height: 300 });
  await go('#portada');
  await later(200);
  console.log('OK');
})().catch((error) => { console.error(error); process.exit(1); });
