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
const later = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const go = async (hash) => { location.hash = hash; windowListeners.hashchange(); await settle(); };

(async () => {
  vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), { document, window, location, fetch, Promise, setTimeout, clearTimeout });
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
