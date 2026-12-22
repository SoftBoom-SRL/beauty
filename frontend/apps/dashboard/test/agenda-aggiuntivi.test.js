// Aggiuntivi in agenda (15/10): servizi che si fanno durante un altro — la
// nail art durante la manicure. La loro voce dura 0 minuti: niente blocco in
// griglia ma un'etichetta «+ Nail art» dentro il blocco del servizio, nessuna
// spina né parte in più in settimana, niente «occupata» negli slot; nel
// dettaglio e nella nuova prenotazione stanno sotto il servizio col prezzo, e
// non cambiano la durata. Prima le voci senza tempo sarebbero state blocchi
// alti zero, contati come servizi veri da trascinamento, stacco e slot.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import {
  addonGroups, addonMinutes, addonsForService, addsTime, bookingRows, explainSlot, insertAddonRow, isAddonItem, isAddonRow, itemBlocks, nextTimedIndex,
  prevTimedIndex, removeRowWithAddons, setRowOperator, visitSpines,
} from '../src/sections/agenda/lib.js';
import { dayDragContext, skillVerdict } from '../src/sections/agenda/lib/drag.js';
import { weekGhostSpans, weekParts } from '../src/sections/agenda/lib/week.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: ItemBlock } = await loadComponent('apps/dashboard/src/sections/agenda/grid/ItemBlock.jsx');
const { default: WeekBlock } = await loadComponent('apps/dashboard/src/sections/agenda/grid/WeekBlock.jsx');
const { default: ApptHoverCard } = await loadComponent('apps/dashboard/src/sections/agenda/grid/ApptHoverCard.jsx');
const { default: SvcEditModal } = await loadComponent('apps/dashboard/src/sections/servizi/SvcEditModal.jsx');
const { default: ServiziSub } = await loadComponent('apps/dashboard/src/sections/servizi/ServiziSub.jsx');
const { default: NewApptModal } = await loadComponent('apps/dashboard/src/sections/agenda/modals/NewApptModal.jsx', {
  stubs: ['ClientPicker.jsx'],
  expand: ['BookingShell', 'BookingFoot', 'DateBar', 'ServiceStep', 'TimeStep', 'ManualTime'],
});
const { default: ApptDetailModal } = await loadComponent('apps/dashboard/src/sections/agenda/modals/ApptDetailModal.jsx', {
  expand: [
    'DetailFooter', 'ClientMetaBar', 'WhoWhenCard', 'DepositCard', 'NoteEditor', 'MarginSection', 'ServicesReadOnly', 'ServicesEditor',
    'ReasonPicker', 'WhoCancels',
  ],
});

const t = (it) => it;
const TODAY = todayStr();
const plus = (n) => { const d = parseISO(TODAY); d.setDate(d.getDate() + n); return toDateStr(d); };
const DAY = plus(3);
const at = (min) => isoAtMin(DAY, min);
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

/* Una visita alle 10:00: manicure con Anna (60'), la sua nail art (0'), poi un
 * taglio con Bea (30'). */
const row = (id, sid, name, op, dur, soak, price, order) => ({
  id, service_id: sid, service_name: name, operator_id: op, operator_name: op === 1 ? 'Anna' : 'Bea',
  duration_min: dur, soak_min: soak, price, order,
});
const visit = (items) => ({
  id: 77, status: 'confirmed', operator_id: 1, start: at(600), client: { id: 7, full_name: 'Maria Russo' },
  items: items || [
    row(1, 10, 'Manicure', 1, 60, 0, '40.00', 0),
    row(2, 20, 'Nail art', 1, 0, 0, '10.00', 1),
    row(3, 30, 'Taglio', 4, 30, 0, '30.00', 2),
  ],
});

/* ---- regole pure -------------------------------------------------------- */

test('una voce senza tempo è un aggiuntivo; il campo svuotato mentre si scrive no', () => {
  assert.equal(isAddonItem({ duration_min: 0, soak_min: 0 }), true);
  assert.equal(isAddonItem({ duration_min: 0 }), true);
  assert.equal(isAddonItem({ duration_min: 0, soak_min: 20 }), false, 'un\'attesa è tempo');
  assert.equal(isAddonItem({ duration_min: '', soak_min: 0 }), false);
  assert.equal(isAddonItem({ duration_min: 30 }), false);
  // nelle bozze conta il segno messo alla nascita della riga
  assert.equal(isAddonRow({ duration_min: 0, addon: false }), false);
  assert.equal(isAddonRow({ duration_min: 45, addon: true }), true);
});

test('i blocchi sono i servizi con tempo: la nail art sta dentro la manicure', () => {
  const blocks = itemBlocks(visit());
  assert.deepEqual(blocks.map((b) => b.item.service_name), ['Manicure', 'Taglio']);
  assert.deepEqual(blocks[0].addons.map((x) => x.service_name), ['Nail art']);
  assert.deepEqual(blocks.map((b) => [b.startMin, b.dur, b.total, b.index]), [[600, 60, 2, 0], [660, 30, 2, 1]]);
  // un aggiuntivo in testa (visita di prima delle regole) non sparisce
  const odd = itemBlocks(visit([row(2, 20, 'Nail art', 1, 0, 0, '10.00', 0), row(1, 10, 'Manicure', 1, 60, 0, '40.00', 1)]));
  assert.deepEqual(odd.map((b) => [b.item.service_name, b.addons.map((x) => x.service_name)]), [['Manicure', ['Nail art']]]);
});

test('la nail art di una collega non la rende occupata in quel momento', () => {
  // Bea fa la nail art alla fine della manicure di Anna (11:00): dalle 10:30 alle 11:30 è libera
  const v = visit([row(1, 10, 'Manicure', 1, 60, 0, '40.00', 0), row(2, 20, 'Nail art', 4, 0, 0, '10.00', 1)]);
  const anna = { operator: { id: 1, name: 'Anna Neri' }, windows: [['09:00', '19:00']], appointments: [v], pauses: [] };
  const bea = { operator: { id: 4, name: 'Bea Rossi' }, windows: [['09:00', '19:00']], appointments: [], pauses: [] };
  const verdict = explainSlot(bea, 630, 60, { rows: [anna, bea], t });
  assert.equal(verdict.code, 'ok', verdict.label);
});

test('manicure + nail art è una visita da un servizio: niente spina né parti in più', () => {
  const v = visit([row(1, 10, 'Manicure', 1, 60, 0, '40.00', 0), row(2, 20, 'Nail art', 4, 0, 0, '10.00', 1)]);
  const placed = itemBlocks(v).map((b) => ({ b, pos: { startMin: b.startMin, activeMin: b.activeMin, soakMin: b.soakMin } }));
  assert.deepEqual(visitSpines(placed), []);
  // in settimana un blocco solo, anche se la nail art la fa Bea
  assert.deepEqual(weekParts(v).map((p) => p.items.map((it) => it.id)), [[1, 2]]);
  // con un servizio vero in più le parti sono due, la nail art con la manicure
  assert.deepEqual(weekParts(visit()).map((p) => [p.startMin, p.endMin, p.items.map((it) => it.service_name)]), [[600, 660, ['Manicure', 'Nail art']], [660, 690, ['Taglio']]]);
  // e in settimana l'ombra della visita aperta non ha un pezzo per lei
  assert.deepEqual(weekGhostSpans(visit()).map((s) => [s.startMin, s.dur]), [[600, 60], [660, 30]]);
});

test('passare la manicure a chi non fa la nail art si dice prima del rilascio', () => {
  const ctx = dayDragContext({
    rows: [{ operator: { id: 1, name: 'Anna Neri' }, windows: [], appointments: [visit()], pauses: [] },
      { operator: { id: 4, name: 'Bea Rossi' }, windows: [], appointments: [], pauses: [] }],
    operators: [{ id: 1, service_ids: [10, 20, 30] }, { id: 4, service_ids: [10, 30] }],
    step: 15, nowMin: null, t,
  });
  const manicure = itemBlocks(visit())[0];
  const verdict = skillVerdict(ctx, 4, [manicure]);
  assert.equal(verdict.code, 'skill');
  assert.equal(verdict.label, 'Bea non fa Nail art');
  assert.equal(skillVerdict(ctx, 1, [manicure]), null);
});

test('righe di una bozza: l\'aggiuntivo va dopo il suo servizio, lo segue e se ne va con lui', () => {
  const rows = [
    { key: 'a', service_id: 10, operator_id: 1 },
    { key: 'b', service_id: 20, operator_id: 1, addon: true },
    { key: 'c', service_id: 30, operator_id: 4 },
  ];
  const added = insertAddonRow(rows, 'a', { key: 'd', service_id: 21, operator_id: 1 });
  assert.deepEqual(added.map((r) => [r.key, !!r.addon]), [['a', false], ['b', true], ['d', true], ['c', false]]);
  assert.equal(insertAddonRow(rows, 'zz', { key: 'd' }), rows, 'senza servizio niente');
  // cambia mano la manicure: la seguono gli aggiuntivi che faceva Anna e che Bea sa fare
  const moved = setRowOperator(added, 'a', 4, (sid) => sid === 20);
  assert.deepEqual(moved.map((r) => [r.key, r.operator_id]), [['a', 4], ['b', 4], ['d', 1], ['c', 4]]);
  // l'attesa si scrive sul servizio prima, non sulla nail art che sta in mezzo
  assert.equal(prevTimedIndex(added, 3), 0);
  assert.equal(nextTimedIndex(added, 0), 3);
  assert.equal(nextTimedIndex(added, 3), -1);
  // togliendo la manicure se ne va anche la nail art; togliendo la nail art solo lei
  assert.deepEqual(removeRowWithAddons(added, 'a').map((r) => r.key), ['c']);
  assert.deepEqual(removeRowWithAddons(added, 'b').map((r) => r.key), ['a', 'd', 'c']);
  // «Rifai la visita»: l'aggiuntivo in testa non ha a chi appoggiarsi
  const mk = (id) => ({ key: 'k' + id, service_id: id });
  assert.deepEqual(bookingRows([20, 10, 20, 30], (id) => id === 20, mk).map((r) => [r.service_id, !!r.addon]), [[10, false], [20, true], [30, false]]);
  assert.deepEqual(addonGroups(added, isAddonRow).map((g) => [g.item.key, g.addons.map((x) => x.key)]), [['a', ['b', 'd']], ['c', []]]);
});

/* ---- come si vedono ----------------------------------------------------- */

test('in giornata la nail art è un\'etichetta nel blocco della manicure', () => {
  installDom();
  const block = itemBlocks(visit())[0];
  const tree = ItemBlock({
    block, startMin: block.startMin, activeMin: block.activeMin, soakMin: block.soakMin, color: '#FFD1DC',
    soakLabel: 'POSA', t, lang: 'it', canWrite: true, onDown: () => {}, onResizeDown: () => {},
  });
  const label = find(tree, (el) => el.props?.['data-addon'] === 2);
  assert.equal(textOf(label), '+ Nail art');
  // due blocchi in tutto: la manicure è il servizio 1 di 2, non di 3
  assert.ok(textOf(tree).includes('1/2'));
});

test('in settimana: «1/2» conta i servizi, e la nail art si legge col suo servizio dove c\'è posto', () => {
  const v = visit();
  const [manicure] = weekParts(v);
  const a = { ...v, client_name: 'Maria Russo', key: '77:0', part: 1, parts: 2, items: manicure.items, visitItems: v.items, startMin: 600, endMin: 660 };
  const tree = WeekBlock({ a, colorOf: () => '#AACCEE', t, canWrite: true, pxm: 2 });
  const text = textOf(tree);
  assert.ok(text.includes('1/2'), text);
  assert.ok(text.includes('Manicure + Nail art'), text);
});

test('nella scheda al passaggio del mouse la nail art è accanto alla manicure', () => {
  installDom();
  const tree = ApptHoverCard({ hover: { a: visit(), x: 0, y: 0, side: 'right' }, t, lang: 'it', operators: [], colorOf: () => '#ccc' });
  const text = textOf(tree);
  // un servizio per riga, con la sua ora e chi lo fa: la nail art non sposta il taglio
  assert.ok(text.includes('10:00Manicure+ Nail artAnna'), text);
  assert.ok(text.includes('11:00TaglioBea'), text);
});

/* ---- listino ------------------------------------------------------------ */

test('scheda del servizio: «Aggiuntivo» si accende e parte col salvataggio, senza la posa', async () => {
  installDom();
  const onSave = spy(() => Promise.resolve());
  const m = mount(SvcEditModal, {
    service: { id: 5, name_it: 'Nail art', category_id: 1, duration_min: 15, soak_min: 0, price: '10.00', active: true, order: 0 },
    categories: [{ id: 1, name_it: 'Unghie', color: '#FDE2E4', order: 0 }], operators: [], canTeam: false, canPricing: true,
    onSave, onClose: spy(), onCatColor: spy(), t, lang: 'it',
  });
  const toggle = () => find(m.tree, (el) => typeof el.type === 'function' && el.type.name === 'FRow' && el.props.label === 'Aggiuntivo');
  assert.ok(toggle(), 'c\'è l\'interruttore');
  assert.equal(toggle().props.hint, 'Si fa durante un altro servizio: aggiunge il prezzo, non il tempo');
  const sw = find(toggle(), (el) => typeof el.type === 'function' && 'on' in el.props);
  assert.equal(sw.props.on, false);
  sw.props.onChange(true);
  m.render();
  assert.ok(find(m.tree, (el) => el.props?.label === 'Durata indicativa'));
  assert.equal(find(m.tree, (el) => el.props?.label === 'Tempo di posa'), null, 'niente posa per un aggiuntivo');
  const foot = find(m.tree, (el) => el.props?.foot).props.foot;
  find(foot, (el) => el.type === 'button' && textOf(el).includes('Salva')).props.onClick();
  await Promise.resolve();
  assert.equal(onSave.calls.at(-1)[0].is_addon, true);
});

test('nell\'elenco dei servizi l\'aggiuntivo ha il suo segno', () => {
  installDom();
  const services = [
    { id: 5, name_it: 'Nail art', category_id: 1, duration_min: 15, soak_min: 0, price: '10.00', active: true, order: 1, is_addon: true },
    { id: 6, name_it: 'Manicure', category_id: 1, duration_min: 60, soak_min: 0, price: '40.00', active: true, order: 0 },
  ];
  const m = mount(ServiziSub, {
    services, loading: false, categories: [{ id: 1, name_it: 'Unghie', color: '#FDE2E4', order: 0 }], operators: [],
    canEdit: true, onCats: spy(), onEdit: spy(), onNew: spy(), onToggleActive: spy(), t, lang: 'it',
  });
  const marks = findAll(m.tree, (el) => el.type === 'span' && textOf(el) === '+ aggiuntivo');
  assert.equal(marks.length, 1);
});

/* ---- nuova prenotazione --------------------------------------------------- */

const OPS = [
  { id: 1, first_name: 'Anna', last_name: 'Neri', initials: 'AN', service_ids: [3, 4, 9] },
  { id: 4, first_name: 'Bea', last_name: 'Rossi', initials: 'BR', service_ids: [3, 4] },
];
const SERVICES = [
  { id: 3, name_it: 'Taglio', duration_min: 30, soak_min: 0, price: '35.00', category_id: 1 },
  { id: 4, name_it: 'Colore', duration_min: 60, soak_min: 30, price: '60.00', category_id: 1 },
  { id: 9, name_it: 'Nail art', duration_min: 15, soak_min: 0, price: '10.00', category_id: 1, is_addon: true },
];

function newBooking(prefill, giftCards = [], { services = SERVICES, operators = OPS, locationId = null } = {}) {
  installDom();
  const calls = { get: [], post: [] };
  globalThis.__api = {
    get: (url, opts) => {
      calls.get.push({ url, opts });
      if (url === '/api/clients/7') return Promise.resolve({ id: 7, full_name: 'Maria Russo' });
      if (url === '/api/marketing/gift-cards') return Promise.resolve({ items: giftCards });
      if (url === '/api/agenda/availability') return Promise.resolve([{ start: at(600), assignment: [] }]);
      return Promise.resolve([]);
    },
    post: (url, body) => { calls.post.push({ url, body }); return Promise.resolve({ id: 99, start: body.start, deposit_status: 'none' }); },
    put: () => Promise.resolve({}), patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t, lang: 'it', services, serviceCategories: [], operators, fireToast: spy(),
    hasScope: () => true, settings: { slot_interval_min: 15 }, agendaPick: null, setAgendaPick: spy(), setTab: spy(), locationId,
  };
  const m = mount(NewApptModal, { prefill, onClose: spy(), onCreated: spy() });
  mounted.push(m);
  return { m, calls, button: (text) => find(m.tree, (el) => el.type === 'button' && textOf(el).includes(text)) };
}
const settle = async (g) => { await flush(); g.m.render(); await flush(); g.m.render(); };

test('nuova prenotazione: la nail art non è fra i servizi, si aggiunge col «+» sotto il taglio', async () => {
  const g = newBooking({ clientId: 7, clientName: 'Maria Russo', serviceIds: [3], date: DAY, start: at(600), operatorId: 1 });
  await settle(g);
  // fra le pillole dei servizi non c'è: da sola non si prenota
  const pills = findAll(g.m.tree, (el) => el.type === 'button' && el.props.className === 'dk-pill' && el.props.title?.includes('€'));
  assert.deepEqual(pills.map((p) => textOf(p)), ['Taglio', 'Colore']);
  g.button('Aggiuntivo').props.onClick();
  g.m.render();
  g.button('+ Nail art').props.onClick();
  await settle(g);
  // la ricerca degli orari la porta dietro al taglio, con chi fa il taglio
  const avail = g.calls.get.filter((x) => x.url === '/api/agenda/availability');
  assert.deepEqual(avail.at(-1).opts.params.items, [{ service_id: 3, operator_id: 1 }, { service_id: 9, operator_id: 1 }]);
  // la durata resta quella del taglio, il prezzo cresce
  assert.ok(textOf(g.m.tree).includes('1 servizio + 1 aggiuntivo · 30m'));
  assert.ok(textOf(g.m.tree).includes('Crea prenotazione · €45,00'));
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  const create = g.calls.post.find((p) => p.url === '/api/agenda/appointments');
  assert.deepEqual(create.body.items, [{ service_id: 3, operator_id: 1 }, { service_id: 9, operator_id: 1 }]);
});

test('nuova prenotazione: togliendo il taglio se ne va anche la sua nail art; rifatta da una visita, la nail art in testa resta fuori', async () => {
  const g = newBooking({ clientId: 7, clientName: 'Maria Russo', serviceIds: [9, 3, 9], date: DAY, start: at(600), operatorId: 1 });
  await settle(g);
  let avail = g.calls.get.filter((x) => x.url === '/api/agenda/availability');
  assert.deepEqual(avail.at(-1).opts.params.items.map((i) => i.service_id), [3, 9]);
  const remove = find(g.m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Rimuovi');
  remove.props.onClick();
  await settle(g);
  assert.ok(textOf(g.m.tree).includes('Manca servizio'), 'nessun aggiuntivo rimasto da solo');
  avail = g.calls.get.filter((x) => x.url === '/api/agenda/availability');
  assert.deepEqual(avail.at(-1).opts.params.items.map((i) => i.service_id), [3, 9], 'nessuna ricerca con la sola nail art');
});

test('nuova prenotazione: la nail art già pagata ha l\'icona del suo tipo e il prezzo barrato, come il servizio', async () => {
  const card = {
    id: 50, code: 'PACC5678ABCD', gift_service_id: 9, gift_service_name: 'Nail art', payment_status: 'paid', status: 'active',
    balance: '30.00', expires_at: null, buyer_client_id: 7, recipient_client_id: 7, recipient_name: 'Maria Russo',
    kind: 'package', sessions_total: 3, sessions_left: 3, package_name: 'Mani da festa',
  };
  const g = newBooking({ clientId: 7, clientName: 'Maria Russo', serviceIds: [3, 9], date: DAY, start: at(600), operatorId: 1 }, [card]);
  await settle(g);
  const row = find(g.m.tree, (el) => el.props?.['data-addon-row'] != null);
  assert.equal(textOf(row), '+ Nail art€10,00');
  const mark = find(row, (el) => el.type === 'span' && /^Nail art · Pacchetto «Mani da festa» · 3 sedute rimaste su 3/.test(el.props?.title || ''));
  assert.ok(mark && find(mark, (el) => el.props?.name === 'box'), 'l\'icona del pacchetto, con le sedute al passaggio del mouse');
  assert.equal(find(row, (el) => el.props?.className === 't-num').props.style.textDecoration, 'line-through');
  // il taglio non è coperto: prezzo pieno
  const taglio = find(g.m.tree, (el) => el.props?.className === 't-num' && textOf(el) === '€35,00');
  assert.equal(taglio.props.style.textDecoration, 'none');
});

/* ---- dettaglio ------------------------------------------------------------ */

function detail(appt, extraServices = []) {
  installDom();
  const calls = { get: [], put: [] };
  globalThis.__api = {
    get: (url, opts) => {
      calls.get.push({ url, opts });
      if (url === '/api/agenda/appointments/41') return Promise.resolve(appt);
      if (url === '/api/clients/7') return Promise.resolve({ id: 7, visits: 0 });
      return Promise.resolve([]);
    },
    post: () => Promise.resolve({ ...appt }),
    put: (url, body) => { calls.put.push({ url, body }); return Promise.resolve({ ...appt }); },
    patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t, lang: 'it', operators: OPS, opColors: {}, services: SERVICES.concat([{ id: 8, name_it: 'Scrub', duration_min: 10, soak_min: 0, price: '8.00', category_id: 1, is_addon: true }], extraServices),
    serviceCategories: [], settings: { slot_interval_min: 15, cancel_min_hours: 24 }, session: { is_owner: true },
    fireToast: spy(), openModal: spy(), setTab: spy(), setDeepLink: spy(), setSelClient: spy(), hasScope: () => true,
  };
  const m = mount(ApptDetailModal, { appointment: appt, onMutate: spy(), onClose: spy(), onShowDate: spy() });
  mounted.push(m);
  return {
    m, calls,
    panelFoot: () => find(m.tree, (el) => el.type?.name === 'DkPanel').props.foot,
    button: (text) => find(m.tree, (el) => el.type === 'button' && textOf(el).includes(text)),
  };
}

test('dettaglio: la nail art sta sotto il taglio, senza orari, e se ne aggiunge un\'altra col «+»', async () => {
  const appt = {
    id: 41, status: 'confirmed', operator_id: 1, start: at(600), total_duration_min: 30, total_price: '45.00',
    client: { id: 7, full_name: 'Maria Russo' }, note: '', deposit_status: 'none', deposit_amount: '0.00',
    items: [
      { id: 411, service_id: 3, service_name: 'Taglio', operator_id: 1, operator_name: 'Anna', duration_min: 30, soak_min: 0, price: '35.00', order: 0 },
      { id: 412, service_id: 9, service_name: 'Nail art', operator_id: 1, operator_name: 'Anna', duration_min: 0, soak_min: 0, price: '10.00', order: 1 },
    ],
    updated_at: '2026-09-20T08:00:00.000000+00:00',
  };
  const g = detail(appt);
  await flush(); g.m.render();
  const addonRows = findAll(g.m.tree, (el) => el.props?.['data-addon-row'] != null);
  assert.deepEqual(addonRows.map((el) => textOf(el)), ['+ Nail art€10,00']);
  // una sola durata da scrivere: quella del taglio
  assert.equal(findAll(g.m.tree, (el) => el.props?.['aria-label'] === 'Durata in minuti').length, 1);
  // «Aggiungi servizio» offre solo i servizi veri
  g.button('Aggiungi servizio').props.onClick();
  g.m.render();
  assert.equal(g.button('Nail art'), null);
  // il «+» sotto il taglio: lo scrub va dopo la nail art, con chi fa il taglio se lo sa fare
  g.button('Aggiuntivo').props.onClick();
  g.m.render();
  g.button('+ Scrub').props.onClick();
  g.m.render();
  find(g.panelFoot(), (el) => el.type === 'button' && textOf(el).includes('Salva')).props.onClick();
  await flush(); g.m.render();
  assert.deepEqual(g.calls.put.at(-1).body.items, [
    { id: 411, service_id: 3, operator_id: 1, duration_min: 30, soak_min: 0 },
    { id: 412, service_id: 9, operator_id: 1, duration_min: 0, soak_min: 0 },
    { service_id: 8, operator_id: null, duration_min: 0, soak_min: 0 },
  ]);
});

/* ---- aggiuntivi che allungano e listino per sede ----------------------------
 * «Capelli lunghi +15'»: si aggiunge col «+» come la nail art, ma la visita si
 * allunga del suo tempo, e lo dice. In una sede con un listino suo, prezzi e
 * servizi sono quelli della sede: il server scrive quelli sulla visita. */

const LONG = { id: 11, name_it: 'Capelli lunghi', duration_min: 15, soak_min: 0, price: '8.00', category_id: 1, is_addon: true, addon_adds_time: true };
const OPS_LONG = OPS.map((o) => (o.id === 1 ? { ...o, service_ids: [...o.service_ids, 11] } : o));

test('quanto aggiunge un aggiuntivo: niente quelli di sempre, il suo tempo quelli che allungano', () => {
  assert.deepEqual([addsTime(LONG), addonMinutes(LONG)], [true, 15]);
  const nail = SERVICES.find((s) => s.id === 9);
  assert.deepEqual([addsTime(nail), addonMinutes(nail)], [false, 0]);
  // il segno vale solo per un aggiuntivo
  assert.equal(addonMinutes({ ...SERVICES[0], addon_adds_time: true }), 0);
  assert.equal(addonMinutes(undefined), 0);
});

test('nuova prenotazione: l\'aggiuntivo che allunga dice «+15 min» e la durata lo conta', async () => {
  const g = newBooking(
    { clientId: 7, clientName: 'Maria Russo', serviceIds: [3], date: DAY, start: at(600), operatorId: 1 }, [],
    { services: [...SERVICES, LONG], operators: OPS_LONG },
  );
  await settle(g);
  g.button('Aggiuntivo').props.onClick();
  g.m.render();
  const chip = g.button('+ Capelli lunghi');
  assert.ok(textOf(chip).includes('+15 min'), textOf(chip));
  assert.equal(textOf(g.button('+ Nail art')).includes('min'), false, 'la nail art non aggiunge tempo');
  chip.props.onClick();
  await settle(g);
  const row = find(g.m.tree, (el) => el.props?.['data-addon-row'] != null);
  assert.equal(textOf(find(row, (el) => el.props?.['data-addon-time'])), '+15 min');
  assert.ok(textOf(g.m.tree).includes('1 servizio + 1 aggiuntivo · 45m'), 'il taglio (30\') più i 15\'');
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  const create = g.calls.post.find((p) => p.url === '/api/agenda/appointments');
  assert.deepEqual(create.body.items, [{ service_id: 3, operator_id: 1 }, { service_id: 11, operator_id: 1 }]);
});

test('dettaglio: l\'aggiuntivo che allunga dice «+15 min» anche nel suggerimento', async () => {
  // Il suggerimento diceva «si fa durante il servizio, aggiunge il prezzo e non
  // il tempo» accanto a «+15 min»: due cose opposte sulla stessa riga.
  const appt = {
    id: 41, status: 'confirmed', operator_id: 1, start: at(600), total_duration_min: 30, total_price: '45.00',
    client: { id: 7, full_name: 'Maria Russo' }, note: '', deposit_status: 'none', deposit_amount: '0.00',
    items: [
      { id: 411, service_id: 3, service_name: 'Taglio', operator_id: 1, operator_name: 'Anna', duration_min: 30, soak_min: 0, price: '35.00', order: 0 },
      { id: 412, service_id: 9, service_name: 'Nail art', operator_id: 1, operator_name: 'Anna', duration_min: 0, soak_min: 0, price: '10.00', order: 1 },
    ],
    updated_at: '2026-09-20T08:00:00.000000+00:00',
  };
  const g = detail(appt, [LONG]);
  await flush(); g.m.render();
  g.button('Aggiuntivo').props.onClick();
  g.m.render();
  g.button('+ Capelli lunghi').props.onClick();
  g.m.render();
  const titles = findAll(g.m.tree, (el) => el.props?.['data-addon-row'] != null)
    .map((row) => find(row, (el) => el.type === 'span' && el.props?.title)?.props.title);
  assert.deepEqual(titles, [
    'Aggiuntivo: si fa durante il servizio, aggiunge il prezzo e non il tempo',
    'Aggiuntivo: allunga la visita di 15 min, subito dopo il servizio',
  ]);
});

test('dettaglio: l\'aggiuntivo che allunga conta negli orari dei servizi dopo, già prima di salvare', async () => {
  // Taglio 10:00-10:30, poi il colore. Aggiunti i «Capelli lunghi +15'» sotto il
  // taglio, il colore restava scritto alle 10:30 e dopo «Salva» era alle 10:45.
  const appt = {
    id: 41, status: 'confirmed', operator_id: 1, start: at(600), total_duration_min: 90, total_price: '95.00',
    client: { id: 7, full_name: 'Maria Russo' }, note: '', deposit_status: 'none', deposit_amount: '0.00',
    items: [
      { id: 411, service_id: 3, service_name: 'Taglio', operator_id: 1, operator_name: 'Anna', duration_min: 30, soak_min: 0, price: '35.00', order: 0 },
      { id: 413, service_id: 4, service_name: 'Colore', operator_id: 1, operator_name: 'Anna', duration_min: 60, soak_min: 0, price: '60.00', order: 1 },
    ],
    updated_at: '2026-09-20T08:00:00.000000+00:00',
  };
  const g = detail(appt, [LONG]);
  await flush(); g.m.render();
  const starts = () => findAll(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Ora di inizio del servizio');
  const times = () => starts().map((el) => el.props.value);
  assert.deepEqual(times(), ['10:00', '10:30']);
  g.button('Aggiuntivo').props.onClick();
  g.m.render();
  g.button('+ Capelli lunghi').props.onClick();
  g.m.render();
  assert.deepEqual(times(), ['10:00', '10:45']);
  // il colore alle 10:40 cadrebbe nei capelli lunghi; alle 11 lascia un quarto d'ora di attesa
  starts()[1].props.onBlur({ target: { value: '10:40' } });
  g.m.render();
  assert.match(globalThis.__dash.fireToast.calls.at(-1)[0].msg, /^Colore non può cominciare prima che finisca Taglio \(10:45\)/);
  assert.deepEqual(times(), ['10:00', '10:45']);
  starts()[1].props.onBlur({ target: { value: '11:00' } });
  g.m.render();
  assert.deepEqual(times(), ['10:00', '11:00']);
  // il taglio finisce alle 10:40: il colore slitta di dieci minuti, attesa compresa
  find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Ora di fine del servizio').props.onBlur({ target: { value: '10:40' } });
  g.m.render();
  assert.equal(globalThis.__dash.fireToast.calls.at(-1)[0].msg, 'Colore slitta alle 11:10: fra i due restano 15 minuti di attesa');
  assert.deepEqual(times(), ['10:00', '11:10']);
  // i minuti in più li scrive il server: nel salvataggio la riga è senza tempo
  find(g.panelFoot(), (el) => el.type === 'button' && textOf(el).includes('Salva')).props.onClick();
  await flush(); g.m.render();
  assert.deepEqual(g.calls.put.at(-1).body.items, [
    { id: 411, service_id: 3, operator_id: 1, duration_min: 40, soak_min: 15 },
    { service_id: 11, operator_id: null, duration_min: 0, soak_min: 0 },
    { id: 413, service_id: 4, operator_id: 1, duration_min: 60, soak_min: 0 },
  ]);
});

test('nuova prenotazione in una sede col suo listino: il prezzo della sede, e niente servizi che lì non si fanno', async () => {
  const local = SERVICES.map((s) => (
    s.id === 3 ? { ...s, location_prices: [{ location_id: 2, price: '30.00', duration_min: null, available: true }] }
      : s.id === 4 ? { ...s, location_prices: [{ location_id: 2, price: null, duration_min: null, available: false }] }
        : s
  ));
  const g = newBooking({ clientId: 7, clientName: 'Maria Russo', serviceIds: [3], date: DAY, start: at(600), operatorId: 1 }, [], { services: local, locationId: 2 });
  await settle(g);
  const pills = findAll(g.m.tree, (el) => el.type === 'button' && el.props.className === 'dk-pill' && el.props.title?.includes('€'));
  assert.deepEqual(pills.map((p) => textOf(p)), ['Taglio'], 'il colore lì non si prenota');
  assert.ok(textOf(g.m.tree).includes('Crea prenotazione · €30,00'));
  // in un'altra sede, il listino del salone
  const other = newBooking({ clientId: 7, clientName: 'Maria Russo', serviceIds: [3], date: DAY, start: at(600), operatorId: 1 }, [], { services: local, locationId: 1 });
  await settle(other);
  assert.ok(textOf(other.m.tree).includes('Crea prenotazione · €35,00'));
});

/* ---- aggiuntivi legati ai loro servizi (`addon_for`) -------------------------------
 * «Capelli lunghi +15'» si proponeva anche sotto la manicure, e il server dava a
 * una parrucchiera un quarto d'ora dopo la manicure. Legato ai suoi servizi
 * (scheda del servizio, «Si aggiunge a») compare solo sotto di loro; senza
 * servizi legati sotto tutti, come prima. */

const LONG_CUT = { ...LONG, addon_for: [3] };

test('un aggiuntivo legato si propone solo sotto i suoi servizi', () => {
  const nail = SERVICES.find((s) => s.id === 9);
  assert.deepEqual(addonsForService([nail, LONG_CUT], 4).map((a) => a.id), [9]);
  assert.deepEqual(addonsForService([nail, LONG_CUT], 3).map((a) => a.id), [9, 11]);
  assert.deepEqual(addonsForService([{ ...LONG, addon_for: [] }], 4).map((a) => a.id), [11], 'vuoto = sotto tutti');
  assert.deepEqual(addonsForService(undefined, 3), []);
});

test('nuova prenotazione: sotto il colore niente «Capelli lunghi», sotto il taglio sì', async () => {
  const g = newBooking(
    { clientId: 7, clientName: 'Maria Russo', serviceIds: [4], date: DAY, start: at(600), operatorId: 1 }, [],
    { services: [...SERVICES, LONG_CUT], operators: OPS_LONG },
  );
  await settle(g);
  g.button('Aggiuntivo').props.onClick();
  g.m.render();
  assert.ok(g.button('+ Nail art'));
  assert.equal(g.button('+ Capelli lunghi'), null);
});

test('dettaglio: il «+» sotto il colore non propone «Capelli lunghi»', async () => {
  const appt = {
    id: 41, status: 'confirmed', operator_id: 1, start: at(600), total_duration_min: 60, total_price: '60.00',
    client: { id: 7, full_name: 'Maria Russo' }, note: '', deposit_status: 'none', deposit_amount: '0.00',
    items: [
      { id: 411, service_id: 4, service_name: 'Colore', operator_id: 1, operator_name: 'Anna', duration_min: 60, soak_min: 30, price: '60.00', order: 0 },
    ],
    updated_at: '2026-09-20T08:00:00.000000+00:00',
  };
  const g = detail(appt, [LONG_CUT]);
  await flush(); g.m.render();
  g.button('Aggiuntivo').props.onClick();
  g.m.render();
  assert.ok(g.button('+ Scrub'));
  assert.equal(g.button('+ Capelli lunghi'), null);
});

test('scheda del servizio: «Si aggiunge a» c\u2019è per un aggiuntivo, e i servizi scelti partono col salvataggio', async () => {
  installDom();
  const onSave = spy(() => Promise.resolve());
  const m = mount(SvcEditModal, {
    service: { ...LONG, active: true, order: 0, addon_for: [] },
    services: [...SERVICES, LONG, { id: 12, name_it: 'Piega vecchia', is_addon: false, archived_at: '2026-01-01T00:00:00Z' }],
    categories: [{ id: 1, name_it: 'Capelli', color: '#FDE2E4', order: 0 }], operators: [], canTeam: false, canPricing: true,
    onSave, onClose: spy(), onCatColor: spy(), t, lang: 'it',
  });
  const box = () => find(m.tree, (el) => el.props?.['data-addon-for']);
  const pills = () => findAll(box(), (el) => el.type === 'button');
  // i servizi veri, non gli aggiuntivi né quelli archiviati
  assert.deepEqual(pills().map((b) => textOf(b)), ['Tutti i servizi', 'Taglio', 'Colore']);
  assert.equal(pills()[0].props['aria-pressed'], true, 'nessuno scelto = tutti');
  pills()[1].props.onClick();
  m.render();
  assert.deepEqual(pills().map((b) => b.props['aria-pressed']), [false, true, false]);
  const foot = find(m.tree, (el) => el.props?.foot).props.foot;
  find(foot, (el) => el.type === 'button' && textOf(el).includes('Salva')).props.onClick();
  await Promise.resolve();
  assert.deepEqual(onSave.calls.at(-1)[0].addon_for, [3]);
  // un servizio vero non ha «Si aggiunge a»
  const plain = mount(SvcEditModal, {
    service: { ...SERVICES[0], active: true, order: 0 }, services: SERVICES,
    categories: [{ id: 1, name_it: 'Capelli', color: '#FDE2E4', order: 0 }], operators: [], canTeam: false, canPricing: true,
    onSave, onClose: spy(), onCatColor: spy(), t, lang: 'it',
  });
  assert.equal(find(plain.tree, (el) => el.props?.['data-addon-for']), null);
});
