// Il pannello della visita e i cassetti di prenotazione in un salone con due
// sedi (revisione del 22/12/2026, area 09; componenti veri, montati con
// test/grid-harness.mjs). 09-04: si sceglieva fra le operatrici di tutto il
// salone. Federica di Africano, scelta a Prati, dava «Nessun orario libero»
// (falso) e un rifiuto anche forzando; un servizio aggiunto nasceva suo e il
// salvataggio falliva; con «Passa a» la visita di Prati finiva a chi lavora ad
// Africano.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const STEPS = ['BookingShell', 'BookingFoot', 'DateBar', 'ServiceStep', 'TimeStep', 'ManualTime', 'DepositPaid', 'NoteFlexible'];
const AG = 'apps/dashboard/src/sections/agenda/modals/';
const { default: NewApptModal } = await loadComponent(AG + 'NewApptModal.jsx', { stubs: ['ClientPicker.jsx'], expand: STEPS });
const { default: GroupBookingDrawer } = await loadComponent(AG + 'GroupBookingDrawer.jsx', { stubs: ['ClientPicker.jsx'], expand: STEPS });
const { default: ApptDetailModal } = await loadComponent(AG + 'ApptDetailModal.jsx', {
  expand: ['DetailFooter', 'ClientMetaBar', 'WhoWhenCard', 'NoteEditor', 'MarginSection', 'ServicesReadOnly', 'ServicesEditor', 'StayCard'],
});

const plus = (n) => { const d = parseISO(todayStr()); d.setDate(d.getDate() + n); return toDateStr(d); };
const DAY = plus(3);
const at = (min) => isoAtMin(DAY, min);
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const PRATI = 1, AFRICANO = 2;
// Federica è la prima dell'elenco e fa quasi tutto, ma ad Africano
const OPS = [
  { id: 1, first_name: 'Federica', initials: 'F', service_ids: [3, 5], location_id: AFRICANO },
  { id: 2, first_name: 'Anna', initials: 'A', service_ids: [3, 4], location_id: PRATI },
  { id: 3, first_name: 'Zoe', initials: 'Z', service_ids: [5], location_id: PRATI },
  { id: 4, first_name: 'Bea', initials: 'B', service_ids: [3, 4], location_id: null },
];
const SERVICES = [
  { id: 3, name_it: 'Taglio', duration_min: 30, soak_min: 0, price: '35.00', category_id: 1 },
  { id: 4, name_it: 'Colore', duration_min: 60, soak_min: 0, price: '60.00', category_id: 1 },
  { id: 5, name_it: 'Pedicure', duration_min: 45, soak_min: 0, price: '40.00', category_id: 1 },
];
const item = (id, sid, op, name) => ({ id, service_id: sid, service_name: name, operator_id: op, operator_name: '', duration_min: 30, soak_min: 0, price: '35.00' });
const visit = (extra = {}) => ({
  id: 41, status: 'confirmed', operator_id: 2, location_id: PRATI, start: at(600), total_duration_min: 30, total_price: '35.00',
  client: { id: 7, full_name: 'Maria Russo' }, note: '', deposit_status: 'none', deposit_amount: '0.00',
  items: [item(411, 3, 2, 'Taglio')], updated_at: '2026-09-20T08:00:00.000000+00:00', ...extra,
});

const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

function setup(Comp, props, dash = {}) {
  installDom();
  const calls = { get: [], post: [] };
  const state = { visit: props.appointment };
  globalThis.__api = {
    get: (url, opts) => {
      calls.get.push({ url, opts });
      if (url === '/api/agenda/appointments/41') return Promise.resolve(state.visit);
      if (url === '/api/clients/7') return Promise.resolve({ id: 7, full_name: 'Maria Russo', visits: 0 });
      if (url === '/api/marketing/gift-cards') return Promise.resolve({ items: [] });
      return Promise.resolve([]);
    },
    post: (url, body) => { calls.post.push({ url, body }); return Promise.resolve({ id: 99, start: body.start, items: [], deposit_status: 'none' }); },
    put: () => Promise.resolve({}), patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t: (it) => it, lang: 'it', operators: OPS, opColors: {}, services: SERVICES, serviceCategories: [], locationId: PRATI,
    settings: { slot_interval_min: 15, cancel_min_hours: 24 }, session: { is_owner: true }, fireToast: spy(), openModal: spy(),
    setTab: spy(), setDeepLink: spy(), setSelClient: spy(), hasScope: () => true, agendaPick: null, setAgendaPick: spy(), ...dash,
  };
  const m = mount(Comp, { onClose: spy(), onCreated: spy(), onMutate: spy(), onShowDate: spy(), ...props });
  mounted.push(m);
  return { m, calls, state, dash: globalThis.__dash, settle: async () => { await flush(); m.render(); await flush(); m.render(); } };
}
/** I nomi delle pillole delle operatrici, nell'ordine in cui si vedono. */
const names = (tree, pred = () => true) => findAll(tree, (el) => el.type === 'button' && String(el.props.className || '').includes('dk-pill--tint') && pred(el)).map(textOf);

test('pannello: «Passa a», «Altre…» e il servizio aggiunto restano fra le operatrici della sede della visita', async () => {
  const g = setup(ApptDetailModal, { appointment: visit() }, { locationId: AFRICANO });
  await g.settle();
  // «Passa a» (le pillole con `disabled`): Anna, che ce l'ha, e chi qui sa fare il taglio
  assert.deepEqual(names(g.m.tree, (el) => 'disabled' in el.props), ['Anna', 'Bea']);
  assert.deepEqual(names(g.m.tree, (el) => !('disabled' in el.props)), ['Anna', 'Bea'], 'la riga del taglio');
  const others = find(g.m.tree, (el) => el.type?.name === 'OthersSelect');
  assert.deepEqual(others.props.operators.map((o) => o.first_name), ['Anna', 'Zoe', 'Bea']);
  // la pedicure aggiunta nasce di Zoe, non di Federica che è la prima dell'elenco
  find(g.m.tree, (el) => el.type === 'button' && textOf(el) === 'Aggiungi servizio').props.onClick();
  g.m.render();
  find(g.m.tree, (el) => el.type === 'button' && textOf(el) === 'Pedicure').props.onClick();
  g.m.render();
  const rows = find(g.m.tree, (el) => el.type?.name === 'ServicesEditor').props.editItems;
  assert.deepEqual(rows.map((r) => [r.service_id, r.operator_id]), [[3, 2], [5, 3]]);
});

test('pannello: chi ha già la visita resta, anche se lavora in un\'altra sede', async () => {
  const g = setup(ApptDetailModal, { appointment: visit({ items: [item(411, 3, 2, 'Taglio'), item(412, 5, 1, 'Pedicure')] }) });
  await g.settle();
  const team = find(g.m.tree, (el) => el.type?.name === 'ServicesEditor').props.team;
  assert.deepEqual(team.map((o) => o.first_name), ['Federica', 'Anna', 'Zoe', 'Bea']);
  // una visita senza sede, com'era: chiunque
  const free = setup(ApptDetailModal, { appointment: visit({ location_id: null }) });
  assert.deepEqual(find(free.m.tree, (el) => el.type?.name === 'ServicesEditor').props.team.length, 4);
});

test('nuova prenotazione: si sceglie fra chi lavora nella sede in cui si prenota', async () => {
  const g = setup(NewApptModal, { prefill: { clientId: 7, clientName: 'Maria Russo', serviceIds: [3], date: DAY, operatorId: 1 } });
  await g.settle();
  assert.deepEqual(names(g.m.tree), ['Anna', 'Bea']);
  // Federica, chiesta da fuori, qui non c'è: «Prima disponibile»
  const asked = () => g.calls.get.filter((x) => x.url === '/api/agenda/availability').at(-1).opts.params;
  assert.deepEqual(asked(), { date: DAY, location_id: PRATI, items: [{ service_id: 3, operator_id: null }] });
  find(g.m.tree, (el) => el.type === 'button' && textOf(el) === 'Altre…').props.onClick();
  g.m.render();
  assert.deepEqual(names(g.m.tree), ['Anna', 'Bea', 'Zoe'], 'chi di solito non lo fa, ma qui');
  // scelta Anna, si cambia sede dalla barra: ad Africano Anna non c'è
  find(g.m.tree, (el) => el.type === 'button' && textOf(el) === 'Anna').props.onClick();
  await g.settle();
  assert.deepEqual(asked().items, [{ service_id: 3, operator_id: 2 }]);
  globalThis.__dash = { ...globalThis.__dash, locationId: AFRICANO };
  g.m.render();
  await g.settle();
  assert.deepEqual(asked(), { date: DAY, location_id: AFRICANO, items: [{ service_id: 3, operator_id: null }] });
  assert.deepEqual(names(g.m.tree).slice(0, 2), ['Federica', 'Bea']);
});

test('prenotazione di gruppo: anche qui, e cambiando sede chi non c\'è non resta scelta', async () => {
  const g = setup(GroupBookingDrawer, { date: DAY });
  const rowEl = () => find(g.m.tree, (el) => el.type?.name === 'GroupRow');
  const row = mount(rowEl().type, rowEl().props);
  mounted.push(row);
  const render = async () => { g.m.render(); row.render(rowEl().props); await flush(); g.m.render(); row.render(rowEl().props); };
  find(row.tree, (el) => el.type === 'button' && el.props.className === 'dk-pill' && textOf(el).startsWith('Taglio')).props.onClick();
  await render();
  assert.deepEqual(names(row.tree), ['Anna', 'Bea']);
  find(row.tree, (el) => el.type === 'button' && textOf(el) === 'Anna').props.onClick();
  await render();
  assert.deepEqual(rowEl().props.row.items.map((i) => i.operator_id), [2]);
  globalThis.__dash = { ...globalThis.__dash, locationId: AFRICANO };
  await render();
  assert.deepEqual(rowEl().props.row.items.map((i) => i.operator_id), [null]);
});
