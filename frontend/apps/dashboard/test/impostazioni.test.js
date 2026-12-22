// Impostazioni: condizioni su etichette sparite, acconto in percentuale, orari
// e registro attività nel fuso del salone. Caccia ai bug del 22/09/2026: 15-07,
// 15-16, 15-09 (+ 08-09), 15-22. In fondo la pagina, il pannello dei
// pagamenti e il campo «Copia» veri (test/grid-harness.mjs): l'esito dei
// collegamenti e della copia.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { setSalonTz } from '../../../packages/shared/src/format.js';
import { amountForType, depositFields, dropCurrent, ruleSentence } from '../src/sections/impostazioni/rules.js';
import { todayRanges } from '../src/sections/impostazioni/hours.js';
import { logDateLabel, salonDaysAgo } from '../src/sections/impostazioni/dates.js';
import { needsToolsUpdate, reconnectHint, toggleTool } from '../src/sections/impostazioni/voiceTools.js';
import { findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: ImpostazioniSection } = await loadComponent('apps/dashboard/src/sections/impostazioni/index.jsx', {
  stubs: ['BookingsOptimPage.jsx', 'ActivityLogPage.jsx', 'LocationsPage.jsx', 'BrandDrawer.jsx', 'TeamDrawer.jsx',
    'RolesDrawer.jsx', 'PasswordDrawer.jsx', 'PaymentsDrawer.jsx', 'ReasonsDrawer.jsx'],
});
const { default: PaymentsDrawer } = await loadComponent('apps/dashboard/src/sections/impostazioni/PaymentsDrawer.jsx');
const { default: DepositRules } = await loadComponent('apps/dashboard/src/sections/impostazioni/DepositRules.jsx');
const { CopyField } = await loadComponent('apps/dashboard/src/sections/impostazioni/lib.jsx');

const t = (it) => it;
const cats = [{ id: 1, name: 'Nuova' }, { id: 2, name: 'Da seguire' }, { id: 3, name: 'VIP' }];

test('15-07: un’etichetta che non c’è più si vede com’è, non come la prima della lista', () => {
  const f = depositFields(cats, t, 'it').find((x) => x.id === 'categories');
  const cur = dropCurrent(f.options, 'A rischio', { missingLabel: f.missingLabel, loose: f.loose });
  assert.equal(cur.missing, true);
  assert.equal(cur.label, 'etichetta non trovata: A rischio');
  assert.notEqual(cur.label, 'Nuova');
});

test('15-07: le etichette si riconoscono senza badare a maiuscole, come sul server', () => {
  const f = depositFields(cats, t, 'it').find((x) => x.id === 'categories');
  const cur = dropCurrent(f.options, 'vip', { missingLabel: f.missingLabel, loose: f.loose });
  assert.equal(cur.missing, false);
  assert.equal(cur.label, 'VIP');
});

test('15-07: la frase della regola dice che l’etichetta non c’è più', () => {
  const fields = depositFields(cats, t, 'it');
  const s = ruleSentence({ op: 'and', rules: [{ field: 'categories', cmp: 'contains', value: 'A rischio' }] }, fields, t, 'it');
  assert.equal(s, 'Etichetta cliente = etichetta non trovata: A rischio');
  const ok = ruleSentence({ op: 'and', rules: [{ field: 'categories', cmp: 'contains', value: 'Da seguire' }] }, fields, t, 'it');
  assert.equal(ok, 'Etichetta cliente = Da seguire');
  const spent = { op: 'and', rules: [{ field: 'total_spent', cmp: 'lt', value: 1200 }] };
  assert.equal(ruleSentence(spent, fields, t, 'it'), 'Totale speso < €1.200,00');
});

test('menu senza valore: un trattino, non la prima opzione', () => {
  assert.deepEqual(dropCurrent([{ value: 'a', label: 'A' }], '').label, '—');
});

test('15-16: da 150 € fissi a percentuale l’acconto non resta 150 %', () => {
  assert.equal(amountForType(150, 'pct'), 100);
  assert.equal(amountForType(12.6, 'pct'), 13);
  assert.equal(amountForType(-5, 'pct'), 0);
  assert.equal(amountForType(30, 'fixed'), 30);
  assert.equal(amountForType(12.5, 'fixed'), 12.5);
});

test('15-22: «Oggi» negli orari è il giorno del salone, non del dispositivo', () => {
  setSalonTz('Europe/Rome');
  const week = { 5: [['09:00', '13:00']], 6: [] };
  // domenica 4 ottobre 2026, 00:30 a Roma = sabato 3 ottobre 22:30 UTC
  assert.deepEqual(todayRanges(week, new Date('2026-10-03T22:30:00Z')), []);
  // sabato 3 ottobre 12:00 a Roma
  assert.deepEqual(todayRanges(week, new Date('2026-10-03T10:00:00Z')), [['09:00', '13:00']]);
  assert.equal(todayRanges({}, new Date()), null);
});

test('15-09: ora e «Oggi/Ieri» del registro sono quelli del salone', () => {
  setSalonTz('Europe/Rome');
  // 10:15 a Roma (08:15 UTC): prima compariva alle 08:15 da una postazione in UTC
  assert.equal(logDateLabel('2026-09-22T08:15:00Z', 'it', '2026-09-22'), 'Oggi · 10:15');
  // 00:30 del 22 a Roma = 22:30 UTC del 21: è di oggi, non di «Ieri»
  assert.equal(logDateLabel('2026-09-21T22:30:00Z', 'it', '2026-09-22'), 'Oggi · 00:30');
  assert.equal(logDateLabel('2026-09-21T08:00:00Z', 'en', '2026-09-22'), 'Yesterday · 10:00');
  assert.equal(logDateLabel('2026-09-03T16:02:00Z', 'it', '2026-09-22'), '3 set 2026 · 18:02');
});

test('i periodi del registro partono dal giorno del salone', () => {
  assert.equal(salonDaysAgo(7, '2026-03-02'), '2026-02-23');
  assert.equal(salonDaysAgo(1, '2026-01-01'), '2025-12-31');
  assert.equal(salonDaysAgo(30, '2026-03-29'), '2026-02-27');
});

/* ---- l'esito dei collegamenti: il messaggio della finestra di servizio ---- */

const tIt = (it) => it;
const tEn = (it, en) => en;
const ORIGIN = 'http://localhost:5173';
/** window con l'origine della dashboard e l'API che risponde subito;
 *  `message(data)` è il postMessage del popup. */
function popupWorld() {
  const dom = installDom();
  globalThis.window.location = { origin: ORIGIN };
  globalThis.__api = { get: () => Promise.resolve(null) };
  return (data) => dom.fire('message', { origin: ORIGIN, data });
}

test('collegamento Yourang: il toast nella lingua di adesso, anche cambiata in questa pagina (voce 44)', () => {
  const message = popupWorld();
  const fireToast = spy();
  globalThis.__dash = {
    t: tIt, lang: 'it', setLang: () => {}, session: { is_owner: true }, hasScope: () => true,
    salon: { name: 'The Parlour', slug: 'the-parlour' }, settings: {}, locations: [], openModal: () => {},
    fireToast, deepLink: null, setDeepLink: () => {},
  };
  const m = mount(ImpostazioniSection);
  try {
    // la lingua si cambia proprio qui: da IT a EN, poi «Collega Yourang»
    globalThis.__dash = { ...globalThis.__dash, t: tEn, lang: 'en' };
    m.render();
    message({ type: 'yourang-oauth', ok: true });
    assert.deepEqual(fireToast.calls[0], [{ msg: 'Yourang connected', icon: 'check' }]);
    message({ type: 'yourang-oauth', ok: false, error: 'state scaduto' });
    assert.deepEqual(fireToast.calls[1], [{ msg: 'Yourang connection failed: state scaduto', icon: 'info' }]);
    globalThis.__dash = { ...globalThis.__dash, t: tIt, lang: 'it' };
    m.render();
    message({ type: 'yourang-oauth', ok: true });
    assert.deepEqual(fireToast.calls[2], [{ msg: 'Yourang collegato', icon: 'check' }]);
    // un solo ascolto alla volta: un toast per messaggio
    assert.equal(fireToast.calls.length, 3);
  } finally { m.unmount(); }
});

test('collegamento Stripe (PaymentsDrawer): lo stesso, il toast nella lingua di adesso (voce 44)', () => {
  const message = popupWorld();
  const fireToast = spy();
  const reloads = [];
  globalThis.__dash = {
    t: tIt, session: { is_owner: true }, settings: {}, fireToast,
    reload: { salon: () => { reloads.push('salon'); return Promise.resolve(); } },
  };
  const m = mount(PaymentsDrawer, { onClose: () => {} });
  try {
    globalThis.__dash = { ...globalThis.__dash, t: tEn };
    m.render();
    message({ type: 'stripe-connect', ok: true });
    message({ type: 'stripe-connect', ok: false, error: 'code scaduto' });
    assert.deepEqual(fireToast.calls, [
      [{ msg: 'Stripe account connected', icon: 'check' }],
      [{ msg: 'Stripe connection failed: code scaduto', icon: 'alert' }],
    ]);
    assert.deepEqual(reloads, ['salon']);
  } finally { m.unmount(); }
});

/* ---- «Copia»: l'esito vero della copia ---- */

/** Gli appunti del browser: `writeText` come lo darebbe navigator.clipboard. */
function clipboard(writeText) {
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText } }, configurable: true, writable: true });
}

test('«Copia» (link dell\'app, del modulo, token d\'invito): «Copiato» solo se la copia riesce (voce 47)', async () => {
  installDom();
  const written = [];
  for (const [t, ok, ko] of [
    [tIt, 'Copiato negli appunti', 'Copia non riuscita: seleziona il testo e copialo a mano'],
    [tEn, 'Copied to clipboard', 'Copy failed: select the text and copy it by hand'],
  ]) {
    const fireToast = spy();
    const m = mount(CopyField, { value: 'https://app.youty.it/the-parlour', t, fireToast });
    try {
      const copy = () => findAll(m.tree, (el) => el.type === 'button')[0].props.onClick();
      clipboard(async (text) => { written.push(text); });
      await copy();
      assert.deepEqual(fireToast.calls, [[{ msg: ok, icon: 'check' }]]);
      // permesso negato: niente «Copiato», e gli appunti restano quelli di prima
      clipboard(async () => { throw new Error('NotAllowedError'); });
      await copy();
      // pagina non sicura: niente clipboard (e il ripiego qui non c'è)
      clipboard(undefined);
      await copy();
      assert.deepEqual(fireToast.calls.slice(1), [[{ msg: ko, icon: 'alert' }], [{ msg: ko, icon: 'alert' }]]);
    } finally { m.unmount(); }
  }
  assert.deepEqual(written, ['https://app.youty.it/the-parlour', 'https://app.youty.it/the-parlour']);
});

// Assistente Yourang: cosa può leggere e fare (impostazioni/voiceTools.js).

test('assistente: scrivere accende le letture che servono, spegnere una lettura spegne chi ne ha bisogno', () => {
  assert.deepEqual(toggleTool([], 'cancel_appointment', true), ['find_appointments', 'cancel_appointment']);
  const all = toggleTool(['list_services'], 'create_appointment', true);
  assert.deepEqual(all, ['list_services', 'check_availability', 'create_appointment']);
  assert.deepEqual(toggleTool(all, 'check_availability', false), ['list_services']);
  assert.deepEqual(toggleTool(all, 'create_appointment', false), ['list_services', 'check_availability']);
});

test('assistente: con più sedi e strumenti di prima si propone di aggiornarli, altrimenti niente', () => {
  const on = { active: true, connected: true, needs_reconnect: false };
  assert.equal(needsToolsUpdate({ ...on, tools_outdated: true }), true);
  // lo stato di un backend di prima, senza il campo: niente avviso
  assert.equal(needsToolsUpdate(on), false);
  assert.equal(needsToolsUpdate({ ...on, tools_outdated: false }), false);
  // spento, o da ricollegare: prima quello
  assert.equal(needsToolsUpdate({ ...on, active: false, tools_outdated: true }), false);
  assert.equal(needsToolsUpdate({ ...on, needs_reconnect: true, tools_outdated: true }), false);
  assert.equal(needsToolsUpdate(null), false);
});

test('05-07: assistente spento dal salone, ricollegando Yourang non si promette che si attiva da solo', () => {
  for (const connected of [true, false]) {
    assert.match(reconnectHint({ connected, switched_off: false }, t), /si attiva da solo/);
    const off = reconnectHint({ connected, switched_off: true }, t);
    assert.doesNotMatch(off, /da solo/);
    assert.match(off, /disattivato da qui.*riattiva/);
  }
});

test('11-01: bonus carta VIP da «1.000» €: la soglia salvata è mille, non uno', async () => {
  const { default: BonusDrawer } = await loadComponent('apps/dashboard/src/sections/impostazioni/BonusDrawer.jsx');
  const sent = [];
  globalThis.__dash = {
    t, lang: 'it', session: { is_owner: true }, settings: { gift_card_bonus_rules: [{ min_amount: '49.50', bonus: '5.00' }] },
    reload: { salon: () => Promise.resolve() }, fireToast: () => {},
  };
  globalThis.__api = { put: (url, body) => { sent.push(body); return Promise.resolve({}); } };
  const m = mount(BonusDrawer, { onClose: () => {} });
  const inputs = () => findAll(m.tree, (el) => el.type === 'input');
  // il valore di partenza si legge con la virgola: un punto lì diventerebbe migliaia
  assert.deepEqual(inputs().map((i) => i.props.value), ['49,5', '5']);
  inputs()[0].props.onChange({ target: { value: '1.000' } });
  inputs()[1].props.onChange({ target: { value: '200' } });
  m.render();
  assert.equal(inputs()[0].props.value, '1.000');
  await findAll(m.tree, (el) => el.type === 'button').find((b) => textOf(b).includes('Salva')).props.onClick();
  assert.deepEqual(sent, [{ gift_card_bonus_rules: [{ min_amount: '1000.00', bonus: '200.00' }] }]);
});

test('11-09: la quota a zero scelta dal titolare resta zero; 30, 25 e 10 si propongono solo a chi non ha mai configurato la carta', async () => {
  const { default: ExclusiveDrawer } = await loadComponent('apps/dashboard/src/sections/impostazioni/ExclusiveDrawer.jsx');
  const open = (exclusive_card) => {
    const sent = [];
    globalThis.__dash = { t, lang: 'it', session: { is_owner: true }, settings: { exclusive_card }, reload: { salon: () => Promise.resolve() }, fireToast: () => {} };
    globalThis.__api = { put: (url, body) => { sent.push(body.exclusive_card); return Promise.resolve({}); } };
    const m = mount(ExclusiveDrawer, { onClose: () => {} });
    const inputs = () => findAll(m.tree, (el) => el.type === 'input' && el.props.type !== 'checkbox').map((el) => el.props);
    return { m, sent, inputs, save: () => findAll(m.tree, (el) => el.type === 'button').find((b) => textOf(b).includes('Salva')).props.onClick() };
  };
  const free = open({ enabled: true, price: '30.00', renewal_price: '0.00', product_discount_pct: 15 });
  assert.deepEqual(free.inputs().map((i) => i.value), ['30', '0', '15']);
  free.inputs()[2].onChange({ target: { value: '20' } });
  free.m.render();
  await free.save();
  assert.deepEqual(free.sent, [{ enabled: true, price: '30.00', renewal_price: '0.00', product_discount_pct: 20 }]);
  assert.deepEqual(open({ enabled: true, price: '0', renewal_price: '0', product_discount_pct: 0 }).inputs().map((i) => i.value), ['0', '0', '0']);
  assert.deepEqual(open({ enabled: false, price: '0', renewal_price: '0', product_discount_pct: 0 }).inputs().map((i) => i.value), ['30', '25', '10']);
  // lo stesso per il coupon di chi accetta di spostarsi: «0» si può scegliere
  const { default: BookingsOptimPage } = await loadComponent('apps/dashboard/src/sections/impostazioni/BookingsOptimPage.jsx');
  globalThis.__dash.settings = { flexible_enabled: true, flexible_reward_pct: 0, flexible_window_min: 30 };
  const page = mount(BookingsOptimPage, { onBack: () => {} });
  assert.deepEqual(findAll(page.tree, (el) => el.type?.name === 'AoStepper').map((el) => el.props.value), [30, 0]);
});

test('regole deposito: la «x» chiede prima di eliminare (11-20 della revisione del 22/12/2026)', async () => {
  installDom();
  const rule = { id: 4, name: 'A rischio', conditions: { op: 'and', rules: [{ field: 'reliability', cmp: 'lt', value: 60 }] }, amount_type: 'pct', amount: '30.00', priority: 0, active: true };
  const deleted = [];
  let list = () => Promise.resolve([rule]);
  globalThis.__api = { get: () => list(), del: async (url) => { deleted.push(url); } };
  const fireToast = spy();
  globalThis.__dash = { t, lang: 'it', session: { is_owner: true }, clientCategories: cats, fireToast };
  const m = mount(DepositRules, {});
  const settle = async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setImmediate(r)); m.render(); };
  const named = (name) => findAll(m.tree, (el) => el.type?.name === name).map((el) => el.props);
  await settle();
  named('RuleCard')[0].onDelete();
  m.render();
  const [ask] = named('DkConfirm');
  assert.deepEqual([ask.open, ask.message, deleted], [true, '«A rischio» · Affidabilità < 60', []]);
  ask.onClose();
  m.render();
  assert.deepEqual([named('DkConfirm')[0].open, named('RuleCard').length], [false, 1]);
  // un'etichetta rinominata altrove fa rileggere: se la richiesta cade le regole restano
  list = () => Promise.reject(new globalThis.__ApiError(0, 'Errore di rete'));
  globalThis.__useLive([{ type: 'client_category.updated' }]);
  await settle();
  assert.equal(named('RuleCard').length, 1);
  named('RuleCard')[0].onDelete();
  m.render();
  await named('DkConfirm')[0].onConfirm();
  m.render();
  assert.deepEqual([deleted, named('RuleCard').length, named('DkConfirm')[0].open], [['/api/core/deposit-rules/4'], 0, false]);
  m.unmount();
});
