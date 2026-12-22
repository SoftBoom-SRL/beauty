// Guscio della dashboard: feed live senza doppioni e ricarica dopo un deploy.
// Caccia ai bug del 22/09/2026 (docs/bug-hunt-2026-09-22): 08-14 (contratto C20)
// e 11-11. In fondo la barra in alto (Topbar.jsx vera, montata con
// test/grid-harness.mjs): il tasto N del pulsante «Prenota».
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { sectionTabs, sectionTitle } from '../src/app/sections.js';
import { createBatcher, createSeen } from '../src/liveSeen.js';
import { isChunkLoadError, reloadOnce, reloadPending, RELOAD_KEY, RELOAD_WINDOW_MS } from '../src/shell/chunkReload.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

const { Topbar, useEscLayer } = await loadComponent('apps/dashboard/test/fixtures/topbar-livelli.js');
const { useLiveFeed } = await loadComponent('apps/dashboard/src/app/liveFeed.js');
const { default: Sidebar } = await loadComponent('apps/dashboard/src/shell/Sidebar.jsx');

const ev = (id, type = 'appointment.created') => ({ id, type, summary: `evento ${id}`, actor_id: 2 });

test('C20: un evento riconsegnato dal polling o dallo stream arriva una volta sola', () => {
  const seen = createSeen();
  // primo giro: lo stream consegna 10 e 11
  assert.deepEqual(seen.fresh([ev(10), ev(11)]).map((e) => e.id), [10, 11]);
  // il polling di riserva rilegge la finestra di 15 s: 11 di nuovo, più 9 arrivato in ritardo
  assert.deepEqual(seen.fresh([ev(9), ev(11)]).map((e) => e.id), [9]);
  // riconnessione dello stream: tutto già visto → niente da consegnare
  assert.deepEqual(seen.fresh([ev(9), ev(10), ev(11)]), []);
});

test('C20: anche i doppioni dentro la stessa consegna si scartano', () => {
  const seen = createSeen();
  assert.deepEqual(seen.fresh([ev(5), ev(5), ev(6)]).map((e) => e.id), [5, 6]);
});

test('C20: la memoria è limitata ma tiene gli eventi recenti', () => {
  const seen = createSeen(3);
  seen.fresh([ev(1), ev(2), ev(3), ev(4)]);
  // 1 è uscito dalla memoria (il più vecchio), 2-4 no
  assert.deepEqual(seen.fresh([ev(1), ev(2), ev(3), ev(4)]).map((e) => e.id), [1]);
});

function memStorage(initial = {}) {
  const data = { ...initial };
  return {
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => { data[k] = String(v); },
    data,
  };
}

test('11-11: gli errori di chunk mancante si riconoscono sui tre browser e su Vite', () => {
  assert.ok(isChunkLoadError(new TypeError('Failed to fetch dynamically imported module: https://x/assets/NewApptModal-abc123.js')));
  assert.ok(isChunkLoadError(new TypeError('error loading dynamically imported module: https://x/assets/a.js')));
  assert.ok(isChunkLoadError(new TypeError('Importing a module script failed.')));
  assert.ok(isChunkLoadError(new Error('Unable to preload CSS for /assets/index-1.css')));
  assert.ok(!isChunkLoadError(new TypeError("Cannot read properties of undefined (reading 'map')")));
  assert.ok(!isChunkLoadError(null));
});

test('11-11: dopo un deploy si ricarica la pagina una volta, non in un ciclo', () => {
  const storage = memStorage();
  let reloads = 0;
  const reload = () => { reloads += 1; };
  const t0 = 1_800_000_000_000;
  assert.equal(reloadOnce({ storage, now: t0, reload }), true);
  assert.equal(reloads, 1);
  assert.equal(storage.data[RELOAD_KEY], String(t0));
  assert.equal(reloadPending(), true);
  // il chunk manca anche dopo la ricarica (deploy rotto): niente secondo giro
  assert.equal(reloadOnce({ storage, now: t0 + 5000, reload }), false);
  assert.equal(reloads, 1);
  // un deploy successivo, molto dopo, si ricarica di nuovo
  assert.equal(reloadOnce({ storage, now: t0 + RELOAD_WINDOW_MS + 1, reload }), true);
  assert.equal(reloads, 2);
});

test('11-11: senza sessionStorage non si ricarica da soli (nessun ciclo possibile)', () => {
  let reloads = 0;
  assert.equal(reloadOnce({ storage: null, reload: () => { reloads += 1; } }), false);
  const broken = { getItem: () => { throw new Error('SecurityError'); }, setItem: () => {} };
  assert.equal(reloadOnce({ storage: broken, reload: () => { reloads += 1; } }), false);
  assert.equal(reloads, 0);
});

test('useLive: le consegne arrivate nella stessa finestra passano tutte, una volta per id', () => {
  // timer finti: `run()` fa scattare quello in attesa
  let pending = null;
  const timers = { set: (fn) => { pending = fn; return 1; }, clear: () => { pending = null; } };
  const run = () => { const fn = pending; pending = null; fn?.(); };
  const got = [];
  const batcher = createBatcher(250, (list) => got.push(list.map((e) => e.id)), timers);
  // due consegne ravvicinate: la cliente 7, poi la cliente 8 (e un doppione)
  batcher.push([ev(1, 'client.updated')]);
  batcher.push([ev(2, 'client.updated'), ev(1, 'client.updated')]);
  run();
  // prima arrivava solo l'ultima consegna, e la scheda della cliente 7 restava vecchia
  assert.deepEqual(got, [[1, 2]]);
  batcher.push([]);                  // una consegna senza eventi utili non riarma niente
  assert.equal(pending, null);
  batcher.push([ev(3)]);
  batcher.cancel();                  // smontaggio: niente callback dopo
  run();
  assert.deepEqual(got, [[1, 2]]);
});

test('useLive: con i timer veri non chiama setTimeout come metodo (Illegal invocation nel browser)', async () => {
  // Chrome e Safari rifiutano setTimeout invocato con un `this` che non è la
  // finestra: qui un setTimeout finto che si comporta allo stesso modo.
  const realSet = globalThis.setTimeout, realClear = globalThis.clearTimeout;
  // (il modulo è già strict: una chiamata libera arriva con `this` undefined)
  const strict = (real) => function (...args) {
    if (this !== undefined && this !== globalThis) throw new TypeError('Illegal invocation');
    return real(...args);
  };
  globalThis.setTimeout = strict(realSet);
  globalThis.clearTimeout = strict(realClear);
  try {
    const got = [];
    const batcher = createBatcher(5, (list) => got.push(list.map((e) => e.id)));
    batcher.push([ev(1)]);
    batcher.push([ev(2)]);
    await new Promise((resolve) => realSet(resolve, 30));
    assert.deepEqual(got, [[1, 2]]);
    batcher.push([ev(3)]);
    batcher.cancel();
  } finally {
    globalThis.setTimeout = realSet;
    globalThis.clearTimeout = realClear;
  }
});

/* ---- il feed vero (app/liveFeed.js), con uno stream finto ---- */

/** Monta useLiveFeed per l'utente 1; `push(eventi)` li consegna come lo stream. */
async function liveFeed() {
  installDom();
  document.visibilityState = 'visible';
  let source = null;
  globalThis.EventSource = class {
    constructor() { this.on = {}; source = this; }
    addEventListener(type, fn) { this.on[type] = fn; }
    close() {}
  };
  globalThis.__api = {
    get: () => Promise.resolve({ cursor: 0, events: [] }),
    post: () => Promise.resolve({ ticket: 'x' }),
  };
  const m = mount(() => useLiveFeed({ user: { id: 1 } }));
  await tick();
  return {
    m,
    push(events) {
      source.on.events({ data: JSON.stringify({ cursor: events.at(-1).id, events }) });
      return m.render();
    },
  };
}

test('di una sede che non si vede arriva solo il segnale: le viste si ricaricano, la campanella tace (04-03)', async () => {
  const { m, push } = await liveFeed();
  try {
    const heard = [];
    m.tree.subscribe(({ events, foreign }) => heard.push([events.map((e) => e.type), foreign.length]));
    const signal = { id: 7, type: 'appointment.moved', summary: '', actor_id: null, actor_name: '', payload: {} };
    let live = push([signal]);
    assert.deepEqual(heard, [[['appointment.moved'], 1]], "l'agenda lo sente e si ricarica");
    assert.deepEqual([live.events, live.unread], [[], 0], 'niente riga vuota e nessun numero sulla campanella');
    // insieme a un'azione della propria sede: si vede e si conta solo quella
    live = push([{ ...signal, id: 8 }, ev(9)]);
    assert.deepEqual([live.events.map((e) => e.id), live.unread], [[9], 1]);
    assert.equal(heard.length, 2);
  } finally { m.unmount(); }
});

/* ---- la barra in alto: il tasto N ---- */

/** La barra montata sulla sezione `tab`; `fire('keydown', …)` è il tasto su window. */
function topbar(tab, extra = {}) {
  const dom = installDom();
  const openModal = spy();
  globalThis.__dash = {
    t: (it) => it, lang: 'it', tab, setTab: () => {}, search: '', setSearch: () => {}, openModal, modal: null,
    session: { user: { id: 1, name: 'Sole Rossi' } }, live: null, agendaDate: null,
    // come il contesto vero: la barra lo usa per la ricerca degli appuntamenti
    hasScope: () => true, setDeepLink: () => {}, leavePage: (go) => go(), ...extra,
  };
  return { m: mount(Topbar), fire: (e) => dom.fire('keydown', e), openModal };
}
const key = (k, extra = {}) => ({
  key: k, target: { tagName: 'BODY' }, defaultPrevented: false,
  preventDefault() { this.defaultPrevented = true; }, ...extra,
});

test('N apre la nuova prenotazione da ogni sezione, come il pulsante «Prenota» (voce 42)', () => {
  for (const tab of ['pos', 'clienti', 'magazzino', 'impostazioni']) {
    const { m, fire, openModal } = topbar(tab);
    try {
      // il suggerimento «(N)» del pulsante c'è su ogni pagina
      const e = key('n');
      fire(e);
      assert.deepEqual(openModal.calls, [['newappt', { prefill: {} }]], tab);
      assert.equal(e.defaultPrevented, true);
      fire(key('N'));
      assert.equal(openModal.calls.length, 2, tab);
    } finally { m.unmount(); }
  }
});

test('N: le stesse guardie dell\'agenda, e in agenda il tasto resta suo (voce 42)', () => {
  const { m, fire, openModal } = topbar('pos');
  try {
    for (const mod of ['metaKey', 'ctrlKey', 'altKey']) fire(key('n', { [mod]: true }));
    // mentre si scrive in un campo
    for (const tagName of ['INPUT', 'TEXTAREA', 'SELECT']) fire(key('n', { target: { tagName } }));
    fire(key('n', { target: { tagName: 'DIV', isContentEditable: true } }));
    fire(key('m'));
    assert.deepEqual(openModal.calls, []);
    // con un modale del registro aperto
    globalThis.__dash.modal = { id: 1, name: 'sell' };
    m.render();
    fire(key('n'));
    assert.deepEqual(openModal.calls, []);
    globalThis.__dash.modal = null;
    m.render();
    // con un modale o un pannello locale della sezione (la pila di ui/layers.js)
    const layer = mount(() => { useEscLayer(true, () => {}); return null; });
    fire(key('n'));
    assert.deepEqual(openModal.calls, []);
    layer.unmount();
    fire(key('n'));
    assert.deepEqual(openModal.calls, [['newappt', { prefill: {} }]]);
  } finally { m.unmount(); }
  // in agenda N lo gestisce l'agenda (useAgendaShortcuts), col giorno che si
  // ha davanti: la barra non lo gestisce una seconda volta
  const agenda = topbar('agenda', { agendaDate: '2026-09-25' });
  try {
    agenda.fire(key('n'));
    assert.deepEqual(agenda.openModal.calls, []);
  } finally { agenda.m.unmount(); }
});

test('«Prenotazione di gruppo» nel menu di «Prenota» porta all\'agenda col drawer; senza permesso non c\'è', () => {
  const setDeepLink = spy(), setTab = spy();
  const { m } = topbar('pos', { hasScope: () => true, setDeepLink, setTab });
  try {
    const btn = (text) => find(m.tree, (el) => el.type === 'button' && textOf(el).includes(text));
    find(m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Altre creazioni').props.onClick();
    m.render();
    btn('Prenotazione di gruppo').props.onClick();
    assert.deepEqual(setDeepLink.calls, [['group-booking']]);
    assert.deepEqual(setTab.calls, [['agenda']]);
    // con una pagina non salvata si chiede prima: chi resta non trova il drawer aperto più tardi
    globalThis.__dash.leavePage = () => {};
    m.render();
    find(m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Altre creazioni').props.onClick();
    m.render();
    btn('Prenotazione di gruppo').props.onClick();
    assert.deepEqual([setDeepLink.calls.length, setTab.calls.length], [1, 1]);
  } finally { m.unmount(); }
  const ro = topbar('pos', { hasScope: () => false, setDeepLink, setTab });
  try {
    find(ro.m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Altre creazioni').props.onClick();
    ro.m.render();
    assert.equal(find(ro.m.tree, (el) => el.type === 'button' && textOf(el).includes('Prenotazione di gruppo')), null);
    assert.ok(find(ro.m.tree, (el) => el.type === 'button' && textOf(el).includes('Nuovo cliente')), 'il resto del menu resta');
  } finally { ro.m.unmount(); }
});

test('ogni sezione ha il suo nome in alto: nel Negozio online si leggeva «Agenda» (10-12)', () => {
  const registry = readFileSync(new URL('../src/sections/registry.js', import.meta.url), 'utf8');
  const ids = [...registry.matchAll(/^ {2}(\w+): lazy/gm)].map(([, id]) => id);
  assert.ok(ids.includes('negozio') && ids.length > 10);
  assert.deepEqual(ids.filter((id) => id !== 'agenda' && sectionTitle(id, (it) => it) === 'Agenda'), []);
  const { m } = topbar('negozio');
  try { assert.ok(find(m.tree, (el) => el.type === 'div' && textOf(el) === 'Negozio online')); } finally { m.unmount(); }
});

test('il menu ha le stesse linguette della pagina, «Exclusive Card» compresa (10-13)', () => {
  installDom();
  globalThis.__dash = { t: (it) => it, tab: 'fedelta', setTab: spy(), subTab: null, hasScope: () => true, session: { is_owner: true } };
  const m = mount(Sidebar, { collapsed: false, onToggleCollapse: () => {} });
  try {
    const items = Object.fromEntries(findAll(m.tree, (el) => el.type?.name === 'NavItem').map((el) => [el.props.n.id, el.props]));
    assert.equal(items.fedelta.n.label, 'Promozioni');
    assert.deepEqual(items.fedelta.subtabs.at(-1), ['exclusive', 'Exclusive Card']);
    items.fedelta.onSub('exclusive');
    assert.deepEqual(globalThis.__dash.setTab.calls, [['fedelta', 'exclusive']]);
    assert.deepEqual(items.staff.subtabs, []);
  } finally { m.unmount(); }
  assert.deepEqual(sectionTabs('pos', (it) => it).map(([k]) => k), ['products', 'register', 'history', 'notes']);
});

/* APP-01 della revisione del 22/12/2026: «Torna a yourang» stava fisso in basso a
 * destra, sopra «Completa vendita», e un tocco lì buttava via il conto. */
test('«Torna a yourang» sta nella barra laterale, l’assistente in quella in alto', () => {
  installDom();
  globalThis.__dash = { t: (it) => it, tab: 'pos', setTab: spy(), hasScope: () => true, session: { is_owner: true } };
  const side = mount(Sidebar, { collapsed: false, onToggleCollapse: () => {} });
  try { assert.equal(findAll(side.tree, (el) => el.type?.name === 'YourangReturn').length, 1); } finally { side.unmount(); }
  const { m } = topbar();
  try {
    const assistant = () => find(m.tree, (el) => el.props?.['aria-label'] === 'Chiedi a Youty');
    assert.equal(assistant(), null, 'chi non può usarlo non lo vede');
    const onAsk = spy();
    m.render({ onAsk });
    assistant().props.onClick();
    assert.equal(onAsk.calls.length, 1);
  } finally { m.unmount(); }
});

test('«Torna a yourang» con un conto aperto al banco chiede prima di uscire', async () => {
  const { default: YourangReturn } = await loadComponent('apps/dashboard/src/shell/YourangReturn.jsx');
  installDom();
  const assign = spy();
  Object.assign(globalThis.window, { matchMedia: () => ({ matches: true }), location: { assign, origin: 'https://beauty.test' } });
  const posDraft = { current: { cart: [{ key: 'p7' }] } };
  let guard = (go) => go(), pageGuard = (go) => go();
  globalThis.__dash = { t: (it) => it, leaveModal: (go) => guard(go), leavePage: (go) => pageGuard(go), posDraft };
  const m = mount(YourangReturn);
  const click = () => { find(m.tree, (el) => el.type === 'a').props.onClick({ preventDefault() {} }); m.render(); };
  const ask = () => find(m.tree, (el) => el.props?.confirmLabel === 'Esci').props;
  try {
    click();
    assert.deepEqual([ask().open, assign.calls.length], [true, 0]);
    ask().onClose();
    m.render();
    assert.deepEqual([ask().open, assign.calls.length], [false, 0]);
    click();
    ask().onConfirm();
    assert.equal(assign.calls.length, 1);
    // carrello vuoto: si esce subito, ma non con una nota o una pagina non salvata
    posDraft.current = { cart: [] };
    click();
    assert.equal(assign.calls.length, 2);
    guard = () => {};
    click();
    assert.equal(assign.calls.length, 2);
    guard = (go) => go();
    pageGuard = () => {};
    click();
    assert.equal(assign.calls.length, 2);
  } finally { m.unmount(); }
});
