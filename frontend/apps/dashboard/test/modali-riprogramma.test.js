// «Riprogramma» dal pannello: gli orari arrivano dalla visita stessa (C1) e,
// per le righe di un'operatrice che non si prenota più, la ricerca propone una
// collega che lo spostamento deve ricevere (operator_id + from_operator_id).
// Caccia ai bug del 22/09/2026: 01-05, 02-24, 13-17 (lato pannello).
// Con «Sposta tutta la seduta» gli orari sono quelli in cui ci stanno tutti gli
// appuntamenti (09-07 della revisione del 22/12/2026; componente vero, montato
// con test/grid-harness.mjs).
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { slotReassignment } from '../src/sections/agenda/modals/rules.js';
import { find, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const items = [
  { id: 1, service_id: 3, operator_id: 1, order: 0 },   // taglio con Anna
  { id: 2, service_id: 4, operator_id: 9, order: 1 },   // colore con Dora, disattivata
];

test('tutte le operatrici si prenotano ancora: si sposta e basta', () => {
  const r = slotReassignment(items, [{ service_id: 3, operator_id: 1 }, { service_id: 4, operator_id: 9 }]);
  assert.deepEqual(r, { pair: null, extra: 0 });
});

test('la collega proposta al posto di chi non lavora più lì si manda allo spostamento', () => {
  const r = slotReassignment(items, [{ service_id: 3, operator_id: 1 }, { service_id: 4, operator_id: 2 }]);
  assert.deepEqual(r, { pair: { from: 9, to: 2 }, extra: 0 });
});

test('l’ordine è quello delle righe della visita, non quello in cui arrivano', () => {
  const shuffled = [items[1], items[0]];
  const r = slotReassignment(shuffled, [{ service_id: 3, operator_id: 1 }, { service_id: 4, operator_id: 2 }]);
  assert.deepEqual(r.pair, { from: 9, to: 2 });
});

test('due operatrici da riassegnare: se ne porta una, l’altra si segnala', () => {
  const both = [{ ...items[0], operator_id: 8 }, items[1]];
  const r = slotReassignment(both, [{ service_id: 3, operator_id: 1 }, { service_id: 4, operator_id: 2 }]);
  assert.deepEqual(r, { pair: { from: 8, to: 1 }, extra: 1 });
});

test('righe non allineate o slot senza proposta: niente riassegnazione inventata', () => {
  assert.deepEqual(slotReassignment(items, [{ service_id: 4, operator_id: 2 }, { service_id: 3, operator_id: 1 }]).pair, null);
  assert.deepEqual(slotReassignment(items, undefined), { pair: null, extra: 0 });
});

/* ---- «Sposta tutta la seduta» ------------------------------------------------ */
const { default: RescheduleFlow } = await loadComponent('apps/dashboard/src/sections/agenda/modals/RescheduleFlow.jsx');
const DAY = (() => { const d = parseISO(todayStr()); d.setDate(d.getDate() + 3); return toDateStr(d); })();
const at = (min) => isoAtMin(DAY, min);
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

/** Anna: mani alle 10 (la visita aperta) e piedi alle 11. `free(together)` = gli orari del server. */
function open(free) {
  installDom();
  const asked = [];
  globalThis.__api = {
    get: (url, opts) => { asked.push(opts.params); return Promise.resolve(free(!!opts.params.with_stay).map((m) => ({ start: at(m), assignment: [] }))); },
    post: () => Promise.resolve({ appointment: {}, moved_ids: [] }),
  };
  const appt = { id: 41, location_id: 2, operator_id: 1, start: at(600), total_duration_min: 60, client: { full_name: 'Anna Conti' }, items: [{ id: 1, service_id: 3, operator_id: 1, order: 0 }] };
  const stay = [
    { id: 41, start: at(600), status: 'confirmed', bill_id: null, items: [] },
    { id: 42, start: at(660), status: 'confirmed', bill_id: null, items: [{ service_name: 'Pedicure' }] },
  ];
  const fireToast = spy();
  const m = mount(RescheduleFlow, { appt, stay, t: (it) => it, lang: 'it', fireToast, busy: false, setBusy: spy(), onBack: spy(), onClose: spy(), onDone: spy(), onMutate: spy() });
  mounted.push(m);
  return {
    m, asked, fireToast,
    settle: async () => { await flush(); m.render(); await flush(); m.render(); },
    time: (label) => find(m.tree, (el) => el.type === 'button' && textOf(el) === label),
    toggle: (checked) => { find(m.tree, (el) => el.type === 'input' && el.props.type === 'checkbox').props.onChange({ target: { checked } }); m.render(); },
  };
}

test('con la spunta si chiedono gli orari di tutta la seduta, senza quelli di questa visita sola', async () => {
  const g = open((together) => (together ? [630] : [600, 630]));
  await g.settle();
  assert.deepEqual(g.asked, [{ date: DAY, items: [{ service_id: 3, operator_id: 1 }], location_id: 2, exclude_appointment_id: 41, with_stay: true }]);
  assert.equal(g.time('10:00'), null, 'alle 10 i piedi delle 11 finirebbero sopra un\'altra cliente');
  assert.ok(g.time('10:30'));
  g.toggle(false);
  await g.settle();
  assert.equal(g.asked.at(-1).with_stay, undefined);
  g.time('10:00').props.onClick();
  g.m.render();
  // rimessa la spunta, le 10 scelte non tengono la seduta: si dice perché
  g.toggle(true);
  await g.settle();
  assert.equal(g.fireToast.calls.at(-1)[0].msg, 'Alle 10:00 non ci sta tutta la seduta: scegli un altro orario');
  const foot = find(g.m.tree, (el) => el.type?.name === 'DkPanel').props.foot;
  assert.equal(find(foot, (el) => el.type === 'button' && textOf(el) === 'Sposta qui').props.disabled, true, 'nessun orario scelto');
});

test('spostata tutta la seduta: l\'avviso dice quante altre visite sono andate con lei', async () => {
  // con una sola diceva «spostati con lui altri 1»
  for (const [moved, tail] of [[[], ''], [[42], ' · con l’altra visita della seduta'], [[42, 43], ' · con le altre 2 visite della seduta']]) {
    const g = open(() => [630]);
    globalThis.__api.post = () => Promise.resolve({ appointment: {}, moved_ids: moved });
    await g.settle();
    g.time('10:30').props.onClick();
    g.m.render();
    find(find(g.m.tree, (el) => el.type?.name === 'DkPanel').props.foot, (el) => el.type === 'button' && textOf(el).startsWith('Sposta qui')).props.onClick();
    await g.settle();
    assert.equal(g.fireToast.calls.at(-1)[0].msg, 'Appuntamento riprogrammato alle 10:30' + tail);
  }
});

test('nessun orario per tutta la seduta: si dice come spostare solo questa visita', async () => {
  const g = open((together) => (together ? [] : [600]));
  await g.settle();
  assert.match(textOf(g.m.tree), /tutta la seduta non ci sta.*togli la spunta per spostare solo questa visita/);
  g.toggle(false);
  await g.settle();
  assert.ok(g.time('10:00'));
});
