// Il pannello della visita e i cassetti di prenotazione in un salone con due
// sedi (revisione del 22/12/2026, area 09; componenti veri, montati con
// test/grid-harness.mjs). 09-04: si sceglieva fra le operatrici di tutto il
// salone. Federica di Africano, scelta a Prati, dava «Nessun orario libero»
// (falso) e un rifiuto anche forzando; un servizio aggiunto nasceva suo e il
// salvataggio falliva; con «Passa a» la visita di Prati finiva a chi lavora ad
// Africano. 09-05: «Proponi» dalla lista d'attesa e «Riprenota» prenotavano
// nella sede che si guardava, senza scriverla da nessuna parte.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const STEPS = ['BookingShell', 'BookingFoot', 'DateBar', 'ServiceStep', 'TimeStep', 'ManualTime', 'DepositPaid', 'NoteFlexible'];
const AG = 'apps/dashboard/src/sections/agenda/modals/';
const { default: NewApptModal } = await loadComponent(AG + 'NewApptModal.jsx', { stubs: ['ClientPicker.jsx'], expand: STEPS });
const { default: GroupBookingDrawer } = await loadComponent(AG + 'GroupBookingDrawer.jsx', { stubs: ['ClientPicker.jsx'], expand: STEPS });
const { default: WaitlistModal } = await loadComponent(AG + 'WaitlistModal.jsx');
const { default: FreedSlotModal } = await loadComponent(AG + 'FreedSlotModal.jsx');
const { default: RightRail } = await loadComponent('apps/dashboard/src/sections/agenda/RightRail.jsx', { expand: ['WaitListRail'] });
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
const SALON = { name: 'Beauty', locations: [{ id: PRATI, name: 'Prati' }, { id: AFRICANO, name: 'Africano' }] };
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

/* ---- 09-05: la sede di «Proponi» e «Riprenota» ---- */
const wait = (fn) => { const real = globalThis.setTimeout; globalThis.setTimeout = (f) => { f(); return 0; }; try { fn(); } finally { globalThis.setTimeout = real; } };
const ILARIA = { id: 5, client_id: 225, client_name: 'Ilaria Colonna', service_id: 5, service_name: 'Pedicure', operator_id: null, status: 'active', preference: 'any', location_id: AFRICANO, location_name: 'Africano', created_at: at(600) };

test('pannello: con più sedi dice dov\'è la visita, anche in una chiusa', async () => {
  const g = setup(ApptDetailModal, { appointment: visit({ location_id: AFRICANO }) }, { salon: SALON });
  const sub = () => find(g.m.tree, (el) => el.type?.name === 'DkPanel').props.sub;
  assert.match(sub(), /10:00–10:30 · Africano$/);
  globalThis.__dash.salon = { locations: [SALON.locations[0]], closed_locations: [SALON.locations[1]] };
  g.m.render();
  assert.match(sub(), / · Africano$/);
  globalThis.__dash.salon = { locations: [SALON.locations[1]] };
  g.m.render();
  assert.match(sub(), /10:00–10:30$/);
});

test('«Proponi» prenota nella sede chiesta dalla cliente, non in quella che si guarda', async () => {
  const g = setup(WaitlistModal, {}, { salon: SALON });
  globalThis.__api.get = () => Promise.resolve([ILARIA, { ...ILARIA, id: 6, client_name: 'Rita Neri', location_id: null, location_name: '' }]);
  const m = mount(WaitlistModal, { onClose: spy() });
  mounted.push(m);
  await flush();
  m.render();
  const buttons = findAll(m.tree, (el) => el.type === 'button' && textOf(el) === 'Proponi');
  wait(() => buttons.forEach((b) => b.props.onClick()));
  assert.deepEqual(g.dash.openModal.calls.map(([name, props, opts]) => [name, props.prefill.clientName, opts.locationId]), [
    ['newappt', 'Ilaria Colonna', AFRICANO],
    ['newappt', 'Rita Neri', null],             // le va bene qualsiasi sede: quella della postazione
  ]);
});

test('lo slot liberato si propone, e si riprenota, nella sua sede', async () => {
  const appointment = visit({ location_id: AFRICANO, operator_id: 1, items: [item(411, 5, 1, 'Pedicure')] });
  const g = setup(FreedSlotModal, { appointment, matches: [ILARIA] }, { salon: SALON });
  wait(() => {
    find(g.m.tree, (el) => el.type === 'button' && textOf(el) === 'Proponi lo slot').props.onClick();
    find(g.m.tree, (el) => el.type === 'button' && textOf(el) === 'Nuova prenotazione').props.onClick();
  });
  assert.deepEqual(g.dash.openModal.calls.map(([name, , opts]) => [name, opts]), [['newappt', { locationId: AFRICANO }], ['newappt', { locationId: AFRICANO }]]);
});

test('il cassetto prenota nella sede con cui è stato aperto, e la scrive in alto e nell\'avviso', async () => {
  const prefill = { clientId: 7, clientName: 'Ilaria Colonna', serviceIds: [5], date: DAY, start: at(600) };
  // si è passati a un'altra sezione: la sede attiva è di nuovo Prati, il cassetto resta ad Africano
  const g = setup(NewApptModal, { prefill }, { salon: SALON, locationId: PRATI, panelLocationId: AFRICANO });
  globalThis.__api.get = ((get) => (url, opts) => (url === '/api/agenda/availability' ? (g.calls.get.push({ url, opts }), Promise.resolve([{ start: at(600), assignment: [{ service_id: 5, operator_id: 1 }] }])) : get(url, opts)))(globalThis.__api.get);
  await g.settle();
  const place = () => textOf(find(g.m.tree, (el) => el.props?.['data-place'] === ''));
  assert.equal(place(), 'Africano');
  assert.equal(g.calls.get.filter((x) => x.url === '/api/agenda/availability').at(-1).opts.params.location_id, AFRICANO);
  find(g.m.tree, (el) => el.type?.name === 'BookingFoot').props.create();
  await flush();
  assert.equal(g.calls.post.find((x) => x.url === '/api/agenda/appointments').body.location_id, AFRICANO);
  assert.match(g.dash.fireToast.calls.at(-1)[0].msg, /appuntamento creato per Maria · Africano$/);
  // con una sede sola niente da scrivere
  const one = setup(NewApptModal, { prefill }, { salon: { locations: [SALON.locations[0]] } });
  assert.equal(find(one.m.tree, (el) => el.props?.['data-place'] === ''), null);
  const group = setup(GroupBookingDrawer, { date: DAY }, { salon: SALON, locationId: AFRICANO });
  assert.equal(textOf(find(group.m.tree, (el) => el.props?.['data-place'] === '')), 'Africano');
});

test('«da richiamare»: «Fatto» toglie la scheda, solo a chi può scrivere in agenda (09-11)', () => {
  installDom();
  const released = [visit({ id: 8, deposit_amount: '10.00', client: { id: 9, full_name: 'Sonia Ruggiero' } })];
  const onCalledBack = spy();
  const done = (canWrite) => {
    globalThis.__dash = { t: (it) => it, lang: 'it', showRevenue: false, hasScope: () => canWrite, salon: SALON, location: SALON.locations[0] };
    const el = find(mount(RightRail, { released, onCalledBack }).tree, (x) => x.type?.name === 'ReleasedRail');
    return find(mount(el.type, el.props).tree, (x) => x.props?.['data-called-back'] === 8);
  };
  assert.equal(done(false), null);
  done(true).props.onClick();
  assert.deepEqual(onCalledBack.calls, [[released[0]]]);
});

test('nella colonna di destra lista d\'attesa e «da richiamare» dicono la sede', () => {
  installDom();
  globalThis.__dash = { t: (it) => it, lang: 'it', showRevenue: false, hasScope: () => true, salon: SALON, location: SALON.locations[0] };
  const released = [visit({ id: 8, location_id: AFRICANO, deposit_amount: '10.00', client: { id: 9, full_name: 'Sonia Ruggiero' } })];
  const rail = (salon) => { globalThis.__dash.salon = salon; const m = mount(RightRail, { summary: null, waitlist: [ILARIA], released }); return m.tree; };
  const cards = (tree) => { const el = find(tree, (x) => x.type?.name === 'ReleasedRail'); const m = mount(el.type, el.props); return textOf(m.tree); };
  const tree = rail(SALON);
  assert.match(textOf(tree), /Ilaria Colonna.*Pedicure · .* · Africano/);
  assert.match(cards(tree), /Taglio · Africano/);
  const single = rail({ locations: [SALON.locations[0]] });
  assert.doesNotMatch(textOf(single) + cards(single), /Africano/);
});
