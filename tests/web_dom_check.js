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
const window = { addEventListener: (name, handler) => { windowListeners[name] = handler; }, scrollTo: () => { scrolls += 1; } };
const location = { hash: '' };

const agents = [
  { id: 'claude', name: 'Claude', installation: 'installed', version: '1', enabled: true, setupState: 'ready', setupIssues: [] },
  { id: 'codex', name: 'Codex', installation: 'installed', version: '2', enabled: true, setupState: 'error', setupIssues: [{ component: 'memory', detail: 'No conecta' }] },
];
const state = {
  language: 'es', languagePreference: 'system', pluginVersion: '1.0', summary: { text: 'Todo' }, agents,
  components: [{ id: 'memory', name: 'Memoria', enabled: true, detail: '', targets: [{ agent: 'codex', enabled: true, verified: false, detail: 'x' }] }],
  goals: [{ id: 'memory', name: 'Memoria compartida', enabled: true, state: 'ok', line: '2 proyectos' },
    { id: 'tools', name: 'Seguridad', enabled: true, state: 'warning', line: 'falta una' }],
  launcher: { defaultAgent: '', detail: '' }, team: { githubFlow: false, secondCoder: false, usageGuard: { enabled: true, percent: 90 }, roles: {} },
  memory: { backupSettings: {}, timer: {}, projectCount: 0 }, usage: [], usageWindowDays: 7,
};
let expire = false;
let loggedIn = true;
const fetch = async (path) => {
  const reply = (status, data) => ({ status, json: async () => data });
  if (path === '/api/i18n') return reply(200, { ok: true, table: {}, language: 'es' });
  if (path === '/api/session') return reply(200, { authenticated: loggedIn, csrf: 'c' });
  if (path === '/api/state') return reply(200, { ok: true, state });
  if (path === '/api/backups') return reply(200, { ok: true, backups: [] });
  if (path === '/api/login') { loggedIn = true; return reply(200, { ok: true, csrf: 'c' }); }
  if (path === '/api/logout') return reply(200, { ok: true });
  if (path === '/api/action') return expire ? reply(401, { ok: false }) : reply(200, { ok: true, state, message: 'Hecho.' });
  throw new Error(path);
};

const settle = async () => { for (let i = 0; i < 10; i += 1) await new Promise((resolve) => setImmediate(resolve)); };
const active = () => document.activeElement;
const button = (label) => app.all('button').find((node) => node.textContent === label);
const go = async (hash) => { location.hash = hash; windowListeners.hashchange(); await settle(); };

(async () => {
  vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), { document, window, location, fetch, Promise, setTimeout });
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
  console.log('OK');
})().catch((error) => { console.error(error); process.exit(1); });
