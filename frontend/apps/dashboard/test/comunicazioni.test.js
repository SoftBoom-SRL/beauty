// Comunicazioni: niente invii programmati nel passato (caccia del 22/09/2026,
// 07-14). La data del campo è l'ora del SALONE, e «adesso» conta già come
// passata: il server rifiuta scheduled_at <= now. In fondo la sezione vera
// (test/grid-harness.mjs, modali muti): la lista e il suo caricamento.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { setSalonTz } from '@youty/shared';
import { isPastSchedule, nowDtLocal, recipientsText, sentMessage } from '../src/sections/comunicazioni/helpers.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

const { default: ComunicazioniSection } = await loadComponent('apps/dashboard/src/sections/comunicazioni/index.jsx', {
  stubs: ['ComEditModal.jsx', 'SendConfirmModal.jsx'],
});
const { default: ComEditModal } = await loadComponent('apps/dashboard/src/sections/comunicazioni/ComEditModal.jsx');
const { default: SendConfirmModal } = await loadComponent('apps/dashboard/src/sections/comunicazioni/SendConfirmModal.jsx');

test('una data di invio passata (o adesso) non si programma', () => {
  const now = Date.parse('2026-09-23T10:00:00+02:00');   // le 10 a Roma
  try {
    setSalonTz('Europe/Rome');
    assert.equal(isPastSchedule('2026-08-20T09:00', now), true);    // la bozza di un mese fa
    assert.equal(isPastSchedule('2026-09-23T09:59', now), true);
    assert.equal(isPastSchedule('2026-09-23T10:00', now), true);    // adesso: il server la rifiuta
    assert.equal(isPastSchedule('2026-09-23T10:01', now), false);
    assert.equal(isPastSchedule('', now), false);                   // nessuna data: nessun controllo
    // l'ora del campo è quella del salone: le 9 a New York sono le 15 a Roma
    setSalonTz('America/New_York');
    assert.equal(isPastSchedule('2026-09-23T09:00', now), false);
    assert.equal(isPastSchedule('2026-09-23T03:59', now), true);
  } finally {
    setSalonTz('Europe/Rome');
  }
});

test('il minimo del campo è adesso, sull’orologio del salone', () => {
  assert.match(nowDtLocal(), /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/);
  assert.equal(isPastSchedule(nowDtLocal(), Date.now() + 60_000), true);
});

/* ---- la lista: filtro e caricamento ---- */

/** La sezione montata; ogni GET della lista aspetta la risposta della prova. */
function section() {
  installDom();
  globalThis.__dash = { t: (it) => it, lang: 'it', clientCategories: [], hasScope: () => true, fireToast: spy() };
  const reqs = [];
  globalThis.__api = {
    get: (url, opts) => new Promise((resolve) => reqs.push({ url, params: opts.params, resolve })),
  };
  const m = mount(ComunicazioniSection);
  const answer = async (req, items, count = items.length) => { req.resolve({ count, items }); await tick(); m.render(); };
  return {
    m, reqs, answer,
    filter: (v) => { findAll(m.tree, (el) => el.type?.name === 'GroupedFilterMenu')[0].props.groups[0].set(v); m.render(); },
    skeleton: () => findAll(m.tree, (el) => el.props?.className === 'skel').length > 0,
    cards: () => findAll(m.tree, (el) => el.type?.name === 'ComCard').map((el) => el.props.comm.title),
  };
}
const comm = (id, title, status) => ({ id, title, status, body: '', audience: 'all' });

test('cambiando filtro con una richiesta in volo resta lo scheletro, non la lista di prima (voce 46)', async () => {
  const s = section();
  try {
    await s.answer(s.reqs[0], [comm(1, 'Natale', 'sent')]);
    assert.deepEqual(s.cards(), ['Natale']);
    // «Bozze», e subito «Programmate» mentre le bozze sono ancora in volo
    s.filter('draft');
    s.filter('scheduled');
    assert.deepEqual(s.reqs.map((r) => r.params.status), ['', 'draft', 'scheduled']);
    assert.equal(s.skeleton(), true);
    // la risposta delle bozze, superata, arriva: non conta e non toglie lo
    // scheletro, che lasciava a video le campagne di «Tutti» sotto il filtro nuovo
    await s.answer(s.reqs[1], [comm(2, 'Bozza di primavera', 'draft')]);
    assert.equal(s.skeleton(), true);
    assert.deepEqual(s.cards(), []);
    await s.answer(s.reqs[2], [comm(3, 'Saldi estivi', 'scheduled')]);
    assert.equal(s.skeleton(), false);
    assert.deepEqual(s.cards(), ['Saldi estivi']);
  } finally { s.m.unmount(); }
});

test('«Carica altre» superato da un cambio di filtro non resta «Caricamento…»', async () => {
  const s = section();
  const more = () => findAll(s.m.tree, (el) => el.type === 'button' && el.props.className === 'dk-btn dk-btn--ghost')[0];
  try {
    await s.answer(s.reqs[0], [comm(1, 'Natale', 'sent')], 30);
    more().props.onClick();
    s.m.render();
    assert.equal(more().props.disabled, true);
    assert.equal(s.reqs[1].params.offset, 1);
    s.filter('draft');
    await s.answer(s.reqs[1], [comm(2, 'Pasqua', 'sent')], 30);
    await s.answer(s.reqs[2], [comm(3, 'Bozza di primavera', 'draft')], 30);
    assert.deepEqual(s.cards(), ['Bozza di primavera']);
    assert.equal(more().props.disabled, false);
  } finally { s.m.unmount(); }
});

/* ---- modifica e invio (revisione del 22/12/2026) ---- */

const it = (x) => x;
const XMAS = '2099-12-24T08:00:00Z';   // le 9 a Roma
const scheduled = { id: 7, title: 'Natale', body: 'Auguri', cta_label: '', cta_url: '', audience_type: 'labels', audience: [3], status: 'scheduled', scheduled_at: XMAS };
const written = { title: 'Natale', body: 'Auguri', cta_label: '', cta_url: '', audience_type: 'labels', audience: [3], scheduled_at: '2099-12-24T08:00:00.000Z' };

/** Una finestra montata; le chiamate scritte si leggono come [metodo, percorso, corpo]. */
function modal(Comp, props, answers = {}) {
  installDom();
  const calls = [], toasts = [];
  const call = (method) => (path, body) => {
    calls.push([method, path.replace('/api/marketing/communications', ''), body]);
    const answer = answers[path.split('/').pop()] ?? answers[method] ?? {};
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
  };
  globalThis.__dash = { t: it, lang: 'it', clientCategories: [{ id: 3, name: 'VIP' }], hasScope: () => true, fireToast: (x) => toasts.push(x.msg) };
  globalThis.__api = { get: spy(() => Promise.resolve({ items: [] })), post: call('POST'), put: call('PUT'), del: call('DEL') };
  const m = mount(Comp, { onClose() {}, ...props });
  const foot = () => find(m.tree, (el) => el.type?.name === 'DkModal').props.foot;
  const button = (label) => find(foot(), (el) => el.type === 'button' && textOf(el) === label);
  return { m, calls, toasts, button, press: async (label) => { button(label).props.onClick(); await tick(); m.render(); } };
}

test('11-03: «Invia…» su una programmata non la tocca, le modifiche viaggiano con la conferma', async () => {
  const asked = [];
  const e = modal(ComEditModal, { comm: scheduled, onSend: (...args) => asked.push(args), onSaved() {}, onDeleted() {} });
  try {
    find(e.m.tree, (el) => el.type === 'textarea').props.onChange({ target: { value: 'Auguri a tutte' } });
    e.m.render();
    await e.press('Invia…');
    assert.deepEqual(e.calls, []);   // la PUT di prima la riportava in bozza, e «Annulla» la lasciava lì
    const edits = { ...written, body: 'Auguri a tutte' };
    assert.deepEqual(asked, [[{ ...scheduled, ...edits }, edits]]);
  } finally { e.m.unmount(); }

  // la conferma: una richiesta sola, adesso o alla data
  for (const [mode, when] of [['Invia subito', null], ['Programma invio', '2099-12-24T08:00:00.000Z']]) {
    const s = modal(SendConfirmModal, { comm: { ...scheduled, ...written }, edits: written, onSent() {} },
      { recipients: { chosen: 1, recipients: 1 }, send: { status: 'sent', recipients: 1 } });
    try {
      await tick(); s.m.render();
      find(s.m.tree, (el) => el.type === 'button' && textOf(el) === mode).props.onClick();
      s.m.render();
      await s.press(when ? 'Programma' : 'Invia ora');
      assert.deepEqual(s.calls.slice(1), [['POST', '/7/send', { scheduled_at: when, edits: written }]]);
    } finally { s.m.unmount(); }
  }
});

test('11-03: «Salva» su una programmata la riprogramma in una richiesta; se è rifiutata resta com’era', async () => {
  const saved = [];
  const props = { comm: scheduled, onSaved: (c) => saved.push(c.id), onSend() {}, onDeleted() {} };
  const ok = modal(ComEditModal, props, { send: { ...scheduled, recipients: 2 } });
  try {
    await ok.press('Salva');
    assert.deepEqual(ok.calls, [['POST', '/7/send', { scheduled_at: written.scheduled_at, edits: written }]]);
    assert.deepEqual([saved, ok.toasts], [[7], ['Salvata · Invio programmato per 24 dic 2099 · 09:00 · 2 clienti']]);
  } finally { ok.m.unmount(); }
  const ko = modal(ComEditModal, props, { send: new globalThis.__ApiError(422, 'Non la riceverebbe nessuno') });
  try {
    await ko.press('Salva');
    assert.deepEqual([saved, ko.toasts, ko.calls.length], [[7], ['Non la riceverebbe nessuno'], 1]);
    assert.equal(ko.button('Salva').props.disabled, false);   // l'editor è ancora lì, con le modifiche
  } finally { ko.m.unmount(); }
});

test('11-03: «Invia…» da una bozza, poi «Annulla»: si torna all’editor sulla bozza salvata, non su una nuova', async () => {
  const s = section();
  const editor = () => findAll(s.m.tree, (el) => el.type?.name === 'ComEditModal')[0];
  const sending = () => findAll(s.m.tree, (el) => el.type?.name === 'SendConfirmModal')[0];
  try {
    await s.answer(s.reqs[0], []);
    find(s.m.tree, (el) => el.type === 'button' && textOf(el) === 'Nuova comunicazione').props.onClick();
    s.m.render();
    assert.equal(editor().props.comm, null);
    const draft = comm(9, 'Primavera', 'draft');
    editor().props.onSend(draft);
    s.m.render();
    assert.deepEqual([sending().props.comm, editor().props.comm], [draft, draft]);
    sending().props.onClose();
    s.m.render();
    assert.deepEqual([sending(), editor().props.comm], [undefined, draft]);
    editor().props.onSend(draft);
    s.m.render();
    sending().props.onSent(draft);
    s.m.render();
    assert.deepEqual([sending(), editor()], [undefined, undefined]);
  } finally { s.m.unmount(); }
});

test('«Elimina» chiede prima, e dice che la programmata non partirà (come 11-20)', async () => {
  const gone = [];
  const e = modal(ComEditModal, { comm: scheduled, onSaved() {}, onSend() {}, onDeleted: (id) => gone.push(id) });
  try {
    const named = (name) => find(e.m.tree, (el) => el.type?.name === name).props;
    await e.press('Elimina');
    assert.equal(named('DkConfirm').open, true);
    assert.match(named('DkConfirm').detail, /È programmata per .*non partirà più/);
    assert.deepEqual(e.calls, []);
    named('DkConfirm').onClose();
    e.m.render();
    assert.equal(named('DkConfirm').open, false);
    await e.press('Elimina');
    await named('DkConfirm').onConfirm();
    assert.deepEqual([e.calls, gone], [[['DEL', '/7', undefined]], [7]]);
  } finally { e.m.unmount(); }
});

test('11-05: prima di inviare si legge quante la riceveranno, e a nessuno non si invia', async () => {
  const props = { comm: { ...scheduled, status: 'draft', scheduled_at: null }, onSent() {} };
  const text = (s) => textOf(find(s.m.tree, (el) => el.props['data-recipients'] !== undefined));
  const some = modal(SendConfirmModal, props, { recipients: { chosen: 15, recipients: 12 }, send: { status: 'sent', recipients: 12 } });
  try {
    assert.equal(text(some), 'Destinatari: VIP — solo clienti con consenso marketing.');   // non ancora contate
    await tick(); some.m.render();
    assert.deepEqual(some.calls, [['POST', '/recipients', { audience_type: 'labels', audience: [3] }]]);
    assert.equal(text(some), 'Destinatari: VIP — la riceveranno 12 clienti su 15: alle altre manca il consenso marketing.');
    await some.press('Invia ora');
    assert.deepEqual(some.toasts, ['Comunicazione inviata a 12 clienti']);
  } finally { some.m.unmount(); }
  const none = modal(SendConfirmModal, props, { recipients: { chosen: 3, recipients: 0 } });
  try {
    await tick(); none.m.render();
    assert.match(text(none), /non la riceverebbe nessuno: nessuna ha dato il consenso marketing/);
    assert.equal(none.button('Invia ora').props.disabled, true);
  } finally { none.m.unmount(); }
  // il conteggio non arriva: si può inviare lo stesso, decide il server
  const lost = modal(SendConfirmModal, props, { recipients: new Error('rete') });
  try {
    await tick(); lost.m.render();
    assert.equal(lost.button('Invia ora').props.disabled, false);
  } finally { lost.m.unmount(); }

  assert.equal(recipientsText({ chosen: 1, recipients: 1 }, it), 'la riceverà 1 cliente');
  assert.equal(recipientsText({ chosen: 2, recipients: 1 }, it), 'la riceverà 1 cliente su 2: alle altre manca il consenso marketing');
  assert.match(recipientsText({ chosen: 0, recipients: 0 }, it), /nessuna cliente attiva/);
  assert.equal(sentMessage({ status: 'sent', recipients: 1 }, it), 'Comunicazione inviata a 1 cliente');
});
