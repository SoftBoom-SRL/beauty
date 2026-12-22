// Il drawer «Nuova prenotazione» (NewApptModal.jsx vero, montato con
// test/grid-harness.mjs; il picker della cliente è muto): che cosa manda al
// server e che cosa dice. Sono i comportamenti da tenere fermi mentre il
// drawer si divide in pezzi: l'orario libero, l'orario cliccato in agenda che
// non è libero (si forza, deciso), quello libero preso nel frattempo (ci si
// ferma), l'orario a mano, la caparra da versare, ciò che manca. Bug sospetti
// del 24/09/2026: n. 52 (i pulsanti degli orari si rimontavano) e, trovato
// correggendolo, il «selezionato» del pannello verde. 15/10: i servizi col
// colore loro (o della categoria) anche qui, come in agenda.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: NewApptModal } = await loadComponent('apps/dashboard/src/sections/agenda/modals/NewApptModal.jsx', {
  stubs: ['ClientPicker.jsx'],
  // i pezzi senza hook del drawer, che per i test fanno parte del drawer
  expand: ['BookingShell', 'BookingFoot', 'DateBar', 'ServiceStep', 'TimeStep', 'ManualTime', 'DepositPaid'],
});

const TODAY = todayStr();
const plus = (n) => { const d = parseISO(TODAY); d.setDate(d.getDate() + n); return toDateStr(d); };
const DAY = plus(3);
const at = (min) => isoAtMin(DAY, min);
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const OPS = [
  { id: 1, first_name: 'Anna', last_name: 'Neri', initials: 'AN', service_ids: [3, 4, 5] },
  { id: 4, first_name: 'Bea', last_name: 'Rossi', initials: 'BR', service_ids: [3, 4] },
];
const SERVICES = [
  { id: 3, name_it: 'Taglio', duration_min: 30, soak_min: 0, price: '35.00', category_id: 1 },
  { id: 4, name_it: 'Colore', duration_min: 60, soak_min: 30, price: '60.00', category_id: 1 },
];
const PREFILL = { clientId: 7, clientName: 'Maria Russo', serviceIds: [3], date: DAY, start: at(600), operatorId: 1 };
const slot = (min) => ({ start: at(min), assignment: [{ service_id: 3, operator_id: 1 }] });
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

function setup({ prefill = PREFILL, slots = [slot(600), slot(630)], services = SERVICES, cards = [] } = {}) {
  installDom();
  const ApiError = globalThis.__ApiError;
  const calls = { get: [], post: [] };
  const state = { slots, onPost: null };
  globalThis.__api = {
    get: (url, opts) => {
      calls.get.push({ url, opts });
      if (url === '/api/clients/7') return Promise.resolve({ id: 7, full_name: 'Maria Russo' });
      if (url === '/api/marketing/gift-cards') return Promise.resolve({ items: opts.params.client_id === 7 ? cards : [] });
      if (url === '/api/agenda/availability') return Promise.resolve(state.slots);
      if (url === '/api/agenda/day') return Promise.resolve([]);
      return Promise.resolve([]);
    },
    post: (url, body) => {
      calls.post.push({ url, body });
      return state.onPost ? state.onPost(body, calls.post.length) : Promise.resolve({ id: 99, start: body.start, deposit_status: 'none' });
    },
    put: () => Promise.resolve({}), patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t: (it) => it, lang: 'it', services, serviceCategories: [], operators: OPS, fireToast: spy(),
    hasScope: () => true, settings: { slot_interval_min: 15 }, agendaPick: null, setAgendaPick: spy(), setTab: spy(), locationId: null,
  };
  const props = { prefill, onClose: spy(), onCreated: spy() };
  const m = mount(NewApptModal, props);
  mounted.push(m);
  const g = {
    m, calls, state, props, ApiError, dash: globalThis.__dash,
    render: () => m.render(),
    button: (text) => find(m.tree, (el) => el.type === 'button' && textOf(el).includes(text)),
    creates: () => calls.post.filter((p) => p.url === '/api/agenda/appointments'),
    lastToast: () => g.dash.fireToast.calls.at(-1)?.[0],
  };
  return g;
}
async function settle(g) { await flush(); g.render(); await flush(); g.render(); }
const conflict = (g) => new g.ApiError(409, 'Orario non più disponibile', { detail: 'Orario non più disponibile' });
const body = (start, force) => ({
  client_id: 7, items: [{ service_id: 3, operator_id: 1 }], start, note: '', flexible: false, location_id: null, force,
});

test('l\'orario cliccato in agenda è libero: si crea senza forzare e il drawer si chiude', async () => {
  const g = setup();
  await settle(g);
  const avail = g.calls.get.filter((x) => x.url === '/api/agenda/availability');
  assert.deepEqual(avail.at(-1).opts.params, { date: DAY, location_id: null, items: [{ service_id: 3, operator_id: 1 }] });
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  assert.deepEqual(g.creates().map((p) => p.body), [body(at(600), false)]);
  assert.deepEqual(g.lastToast(), { msg: '10:00 · appuntamento creato per Maria', icon: 'check', undo: undefined, undoFn: undefined });
  assert.equal(g.props.onCreated.calls.length, 1);
  assert.equal(g.props.onClose.calls.length, 1);
});

test('l\'orario cliccato in agenda non è libero: lo si è scelto apposta, al 409 si forza', async () => {
  const g = setup({ slots: [slot(630)] });
  g.state.onPost = (b, n) => (n === 1 ? Promise.reject(conflict(g)) : Promise.resolve({ id: 99, start: b.start, deposit_status: 'none' }));
  await settle(g);
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  assert.deepEqual(g.creates().map((p) => p.body), [body(at(600), false), body(at(600), true)]);
  assert.equal(g.lastToast().msg, '10:00 · appuntamento creato per Maria');
});

test('l\'orario era libero e intanto lo ha preso un\'altra: ci si ferma, si ricarica e lo si dice', async () => {
  const g = setup();
  g.state.onPost = () => Promise.reject(conflict(g));
  await settle(g);
  const before = g.calls.get.filter((x) => x.url === '/api/agenda/availability').length;
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  assert.equal(g.creates().length, 1, 'nessuna seconda richiesta forzata');
  assert.equal(g.lastToast().msg, 'Le 10:00 sono appena state occupate: scegli un altro orario, o scrivilo in «Orario a mano» per inserirla comunque');
  assert.ok(g.calls.get.filter((x) => x.url === '/api/agenda/availability').length > before, 'orari ricaricati');
  assert.equal(g.props.onClose.calls.length, 0);
});

test('orario a mano fuori dagli orari liberi: al 409 si forza', async () => {
  const g = setup();
  g.state.onPost = (b, n) => (n === 1 ? Promise.reject(conflict(g)) : Promise.resolve({ id: 99, start: b.start, deposit_status: 'none' }));
  await settle(g);
  find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Orario manuale').props.onChange({ target: { value: '18:00' } });
  g.render();
  g.button('Usa').props.onClick();
  g.render();
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  assert.deepEqual(g.creates().map((p) => p.body), [body(at(18 * 60), false), body(at(18 * 60), true)]);
});

test('caparra da versare: l\'avviso lo dice e offre di copiare il link', async () => {
  const g = setup();
  g.state.onPost = (b) => Promise.resolve({ id: 99, start: b.start, deposit_status: 'required', deposit_payment_link: 'https://pay.example/x' });
  await settle(g);
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  const toast = g.lastToast();
  assert.equal(toast.msg, '10:00 · appuntamento creato per Maria · caparra da versare');
  assert.equal(toast.undo, 'Copia link caparra');
  assert.equal(typeof toast.undoFn, 'function');
});

test('senza cliente il pulsante dice che cosa manca, e non parte niente', async () => {
  const g = setup({ prefill: { serviceIds: [3], date: DAY, start: at(600), operatorId: 1 } });
  await settle(g);
  const btn = g.button('Manca');
  assert.match(textOf(btn), /Manca cliente/);
  btn.props.onClick();
  await settle(g);
  assert.equal(g.creates().length, 0);
  assert.deepEqual(g.lastToast(), { msg: 'Manca: cliente', icon: 'alert' });
});

test('scegliendo un\'alternativa i pulsanti degli orari non si rimontano: il fuoco resta', async () => {
  // le 10:00 cliccate in agenda non sono libere: il pannello propone le alternative
  const g = setup({ slots: [slot(570), slot(630), slot(660)] });
  await settle(g);
  const chips = () => findAll(g.m.tree, (el) => typeof el.type === 'function' && el.props?.s?.start);
  const before = chips();
  assert.deepEqual(before.map((el) => el.props.s.start), [at(570), at(630), at(660)]);
  // Invio (o clic) sul bottone delle 10:30: il drawer si ridisegna
  before[1].type(before[1].props).props.onClick();
  g.render();
  const after = chips();
  assert.deepEqual(after.map((el) => el.props.s.start), [at(570), at(630), at(660)]);
  // lo stesso componente da un disegno all'altro: React aggiorna i bottoni
  // invece di rimontarli, e il fuoco resta su quello scelto
  after.forEach((el, i) => assert.equal(el.type, before[i].type, `il bottone delle ${el.props.s.start} si rimonta`));
  assert.deepEqual(after.map((el) => el.type(el.props).props.className), ['dk-slot', 'dk-slot dk-slot--on', 'dk-slot']);
});

test('scelto un altro orario da «Altri orari», il pannello verde non dice «selezionato» per quello chiesto', async () => {
  const g = setup();
  await settle(g);
  // l'esito dell'orario chiesto, nel pannello verde
  const esito = () => {
    const verde = find(g.m.tree, (el) => el.type === 'div' && el.props?.style?.background === 'var(--ok-tint)');
    return textOf(find(verde, (el) => el.props?.className === 't-sm'));
  };
  // le 10:00 cliccate in agenda sono libere, e sono l'orario scelto
  assert.equal(esito(), 'Disponibile · selezionato');
  g.button('Altri orari').props.onClick();
  g.render();
  const chip = findAll(g.m.tree, (el) => typeof el.type === 'function' && el.props?.s?.start === at(630))[0];
  chip.type(chip.props).props.onClick();
  g.render();
  // si prenota alle 10:30: le 10:00 restano libere, ma non sono più quelle scelte
  assert.equal(esito(), 'Disponibile');
});

test('cliccata la colonna di chi il servizio non lo fa: si legge con chi si prenota (09-06)', async () => {
  // Martina non fa il taglio: alle 10:00 è libera Anna
  const g = setup({ prefill: { ...PREFILL, operatorId: 5 } });
  g.dash.operators = [...OPS, { id: 5, first_name: 'Martina', last_name: 'Riva', initials: 'MR', service_ids: [4] }];
  await settle(g);
  const card = () => textOf(find(g.m.tree, (el) => el.type === 'div' && el.props?.style?.background === 'var(--warn-tint)'));
  assert.ok(card().startsWith('10:00 · si prenota con Anna, non con MartinaMartina non esegue Taglio'), card());
  assert.equal(find(g.m.tree, (el) => el.props?.style?.background === 'var(--ok-tint)' && textOf(el).includes('Disponibile')), null);
  // scelto un altro orario, le 10:00 non sono più quelle che si prenotano
  g.button('Tutti gli orari del giorno').props.onClick();
  g.render();
  const chip = findAll(g.m.tree, (el) => typeof el.type === 'function' && el.props?.s?.start === at(630))[0];
  chip.type(chip.props).props.onClick();
  g.render();
  assert.ok(card().startsWith('10:00 · libero con Anna, non con Martina'), card());
  // «Altre…», Martina: glielo si affida a mano, e il pannello torna verde col suo nome
  g.state.slots = [{ start: at(600), assignment: [{ service_id: 3, operator_id: 5 }] }];
  g.button('Altre…').props.onClick();
  g.render();
  g.button('Martina').props.onClick();
  await settle(g);
  const green = find(g.m.tree, (el) => el.type === 'div' && el.props?.style?.background === 'var(--ok-tint)');
  assert.ok(textOf(green).startsWith('10:00–10:30 · Martina'), textOf(green));
});

test('ricliccato in agenda lo stesso punto, l\'orario resta scelto (09-08)', async () => {
  const g = setup();
  await settle(g);
  // doppio clic su Anna, poi la colonna di Bea alla stessa ora
  for (const [operatorId, nonce] of [[1, 1], [1, 2], [4, 3]]) {
    g.dash.agendaPick = { operatorId, start: at(600), date: DAY, nonce };
    await settle(g);
    await settle(g);
    assert.ok(g.button('Crea prenotazione'), `clic ${nonce}: manca l'orario`);
  }
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  assert.deepEqual(g.creates().map((p) => [p.body.start, p.body.items[0].operator_id, p.body.force]), [[at(600), 4, false]]);
});

test('pillole e righe dei servizi col colore del servizio: il suo, o quello della categoria', async () => {
  const g = setup();
  g.dash.serviceCategories = [{ id: 1, name_it: 'Capelli', color: '#FDE2E4' }];
  g.dash.services = [SERVICES[0], { ...SERVICES[1], color: '#1A237E' }];
  await settle(g);
  const pill = (name) => find(g.m.tree, (el) => el.type === 'button' && el.props.className === 'dk-pill' && textOf(el).startsWith(name));
  // il Taglio (scelto) resta del colore della categoria, il Colore ha il suo
  assert.ok(pill('Taglio').props.style.background.includes('#FDE2E4'), pill('Taglio').props.style.background);
  assert.ok(pill('Colore').props.style.background.includes('#1A237E'), pill('Colore').props.style.background);
  assert.equal(pill('Colore').props.style.color, 'var(--ink)', 'non scelto: tinta leggera, testo scuro');
  pill('Colore').props.onClick();
  g.render();
  // scelta, la pillola è quasi piena: sul blu notte il testo diventa bianco
  assert.equal(pill('Colore').props.style.color, '#FFFFFF');
  assert.equal(pill('Taglio').props.style.color, 'var(--ink)', 'sul rosa tenue resta scuro');
  const dots = findAll(g.m.tree, (el) => el.type === 'span' && el.props.style?.width === 9 && el.props.style?.borderRadius === 99).map((el) => el.props.style.background);
  assert.deepEqual(dots, ['#FDE2E4', '#1A237E'], 'le righe dei servizi scelti');
});

test('il servizio archiviato di cui la cliente ha ancora le sedute si prenota, a lei sola (07-05)', async () => {
  // Venduto il pacchetto e archiviata la pedicure, le sedute rimaste non si
  // potevano prenotare più nemmeno dal banco (revisione del 22/12/2026).
  const PEDICURE = { id: 5, name_it: 'Pedicure', duration_min: 45, soak_min: 0, price: '45.00', category_id: 1, active: false, archived_at: '2026-12-01T10:00:00Z' };
  const card = { id: 31, kind: 'package', gift_service_id: 5, balance: '90.00', sessions_total: 5, sessions_left: 2, status: 'active', payment_status: 'paid', recipient_client_id: 7, buyer_client_id: 7 };
  const asked = (g) => g.calls.get.filter((x) => x.url === '/api/agenda/availability').at(-1).opts.params;
  const pill = (g) => find(g.m.tree, (el) => el.type === 'button' && el.props.className === 'dk-pill' && textOf(el).startsWith('Pedicure'));

  const g = setup({ services: [...SERVICES, PEDICURE], cards: [card], prefill: { ...PREFILL, serviceIds: [] } });
  await settle(g);
  assert.match(pill(g).props.title, /Pacchetto · 2\/5 sedute/);
  g.button('Taglio').props.onClick();
  await settle(g);
  assert.equal('client_id' in asked(g), false, 'per il listino gli orari non dipendono dalla cliente');
  pill(g).props.onClick();
  await settle(g);
  assert.equal(asked(g).client_id, 7);
  assert.deepEqual(asked(g).items.map((i) => i.service_id), [3, 5]);

  // chi non le ha comprate non lo trova fra le scelte
  const other = setup({ services: [...SERVICES, PEDICURE], cards: [], prefill: { ...PREFILL, serviceIds: [] } });
  await settle(other);
  assert.equal(pill(other), null);
});

test('caparra già versata: parte con la prenotazione e l\'avviso lo dice', async () => {
  const g = setup();
  g.state.onPost = (b) => Promise.resolve({ id: 99, start: b.start, deposit_status: 'paid' });
  await settle(g);
  g.button('Caparra già versata').props.onClick();
  g.render();
  const field = () => find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Importo della caparra');
  // si apre con la metà del totale (35 €), che segue i servizi finché nessuno la tocca
  assert.equal(field().props.value, '17,50');
  // svuotata: il pulsante dice che manca l'importo, e non parte niente
  field().props.onChange({ target: { value: '' } });
  g.render();
  const btn = g.button('Manca');
  assert.match(textOf(btn), /Manca importo della caparra/);
  btn.props.onClick();
  await settle(g);
  assert.equal(g.creates().length, 0);
  assert.equal(g.lastToast().msg, 'Manca: importo della caparra');
  field().props.onChange({ target: { value: '20,00' } });
  g.render();
  g.button('contanti').props.onClick();
  g.render();
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  assert.deepEqual(g.creates().map((p) => p.body), [{ ...body(at(600), false), deposit_paid: { amount: '20.00', method: 'cash' } }]);
  assert.equal(g.lastToast().msg, '10:00 · appuntamento creato per Maria · caparra registrata');
});

test('caparra oltre il totale della visita: non parte, e si dice perché', async () => {
  const g = setup();
  await settle(g);
  g.button('Caparra già versata').props.onClick();
  g.render();
  find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Importo della caparra').props.onChange({ target: { value: '40' } });
  g.render();
  assert.ok(textOf(g.m.tree).includes('Più del totale della visita'));
  g.button('Manca importo della caparra').props.onClick();
  await settle(g);
  assert.equal(g.creates().length, 0);
  // tolta, si prenota senza caparra
  find(g.m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Togli la caparra').props.onClick();
  g.render();
  g.button('Crea prenotazione').props.onClick();
  await settle(g);
  assert.deepEqual(g.creates().map((p) => p.body), [body(at(600), false)]);
});

test('senza il permesso della cassa la caparra già versata non compare', async () => {
  const g = setup();
  g.dash.hasScope = (s) => s !== 'sales';
  g.render();
  await settle(g);
  assert.equal(g.button('Caparra già versata'), null);
});
