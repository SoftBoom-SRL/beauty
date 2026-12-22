// Il pannello di dettaglio (ApptDetailModal.jsx vero, montato con
// test/grid-harness.mjs; DkPanel non si disegna e se ne guardano le props):
// che cosa manda al server e che cosa dice, gesto per gesto. Sono i
// comportamenti da tenere fermi mentre il pannello si divide in pezzi:
// «Passa a», orario e giorno (409 → si forza, versione cambiata nel frattempo,
// «Annulla» dell'avviso), salvataggio di servizi e nota (409, 412),
// annullamento e no-show, caparra, «Riprogramma».
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { fmtDate, isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: ApptDetailModal } = await loadComponent('apps/dashboard/src/sections/agenda/modals/ApptDetailModal.jsx', {
  // i pezzi senza hook del dettaglio, che per i test fanno parte del pannello
  expand: [
    'DetailFooter', 'ClientMetaBar', 'WhoWhenCard', 'DepositCard', 'NoteEditor', 'MarginSection', 'ServicesReadOnly', 'ServicesEditor',
    'ReasonPicker', 'WhoCancels', 'DepositEntry', 'AddDepositCard', 'StayCard',
  ],
});

const TODAY = todayStr();
const plus = (n) => { const d = parseISO(TODAY); d.setDate(d.getDate() + n); return toDateStr(d); };
const DAY = plus(3);   // la visita: fra tre giorni alle 10:00 (niente penali, nessun timer)
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const OPS = [
  { id: 1, first_name: 'Anna', last_name: 'Neri', initials: 'AN', service_ids: [3, 4] },
  { id: 4, first_name: 'Bea', last_name: 'Rossi', initials: 'BR', service_ids: [3, 4] },
];
const SERVICES = [
  { id: 3, name_it: 'Taglio', duration_min: 30, soak_min: 0, price: '35.00', category_id: 1 },
  { id: 4, name_it: 'Colore', duration_min: 60, soak_min: 30, price: '60.00', category_id: 1 },
];
const item = (id, sid, name, dur, soak, price) => ({ id, service_id: sid, service_name: name, operator_id: 1, operator_name: 'Anna', duration_min: dur, soak_min: soak, price });
const visit = (extra = {}) => ({
  id: 41, status: 'confirmed', operator_id: 1, start: isoAtMin(DAY, 10 * 60), total_duration_min: 120, total_price: '95.00',
  client: { id: 7, full_name: 'Maria Russo' }, note: '', deposit_status: 'none', deposit_amount: '0.00',
  items: [item(411, 3, 'Taglio', 30, 0, '35.00'), item(412, 4, 'Colore', 60, 30, '60.00')],
  updated_at: '2026-09-20T08:00:00.000000+00:00',
  ...extra,
});

// la permanenza restituita da GET …/41/stay: si imposta prima di montare il pannello
let stayFixture = null;

function setup(appt = visit(), dash = {}) {
  installDom();
  const ApiError = globalThis.__ApiError;
  const calls = { get: [], post: [], put: [] };
  const state = {
    server: appt, undo: [{ id: 90, kind: 'move', label: 'Spostamento di Maria' }], waitlist: [], slots: [],
    onPost: null, onPut: null,
  };
  globalThis.__api = {
    get: (url, opts) => {
      calls.get.push({ url, opts });
      if (url === '/api/agenda/appointments/41') return Promise.resolve(state.server);
      if (url === '/api/agenda/appointments/41/stay') return Promise.resolve(stayFixture || []);
      if (url === '/api/agenda/appointments/77') return Promise.resolve({ ...state.server, id: 77 });
      if (url === '/api/agenda/undo') return Promise.resolve(state.undo);
      if (url === '/api/agenda/waitlist') return Promise.resolve(state.waitlist);
      if (url === '/api/agenda/availability') return Promise.resolve(state.slots);
      if (url === '/api/clients/7') return Promise.resolve({ id: 7, visits: 0 });
      return Promise.resolve([]);
    },
    post: (url, body) => {
      calls.post.push({ url, body });
      return state.onPost ? state.onPost(url, body, calls.post.length) : Promise.resolve({ ...state.server });
    },
    put: (url, body) => {
      calls.put.push({ url, body });
      return state.onPut ? state.onPut(body, calls.put.length) : Promise.resolve({ ...state.server, ...body });
    },
    patch: () => Promise.resolve({}),
    del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t: (it) => it, lang: 'it', operators: OPS, opColors: {}, services: SERVICES, serviceCategories: [],
    settings: { slot_interval_min: 15, cancel_min_hours: 24 }, session: { is_owner: true },
    fireToast: spy(), openModal: spy(), setTab: spy(), setDeepLink: spy(), setSelClient: spy(), hasScope: () => true,
    ...dash,
  };
  const props = { appointment: appt, onMutate: spy(), onClose: spy(), onShowDate: spy() };
  const m = mount(ApptDetailModal, props);
  mounted.push(m);
  const g = {
    m, calls, state, props, ApiError, dash: globalThis.__dash,
    render: () => m.render(),
    panel: () => find(m.tree, (el) => el.type?.name === 'DkPanel'),
    /** il primo bottone (nel corpo del pannello, o in `where`) che dice `text` */
    button: (text, where) => find(where ?? m.tree, (el) => el.type === 'button' && textOf(el).includes(text)),
    footButton: (text) => find(g.panel().props.foot, (el) => el.type === 'button' && textOf(el).includes(text)),
    toasts: () => g.dash.fireToast.calls.map(([x]) => x),
    lastToast: () => g.dash.fireToast.calls.at(-1)?.[0],
    moves: () => calls.post.filter((p) => p.url === '/api/agenda/appointments/41/move'),
  };
  return g;
}
async function settle(g) { await flush(); g.render(); }
const conflict = (g) => new g.ApiError(409, 'Orario non più disponibile', { detail: 'Orario non più disponibile' });
// ogni pannello montato si smonta a fine test, anche se un'asserzione fallisce:
// i timer del pannello (l'orologio del no-show) non devono tenere vivo il file
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); stayFixture = null; });

test('«Aggiungi servizio» offre anche quello archiviato che la cliente ha già pagato (07-05)', async () => {
  const PEDICURE = { id: 5, name_it: 'Pedicure', duration_min: 45, soak_min: 0, price: '45.00', category_id: 1, active: false };
  const card = { id: 31, kind: 'package', gift_service_id: 5, balance: '90.00', sessions_left: 2, status: 'active', payment_status: 'paid', recipient_client_id: 7 };
  const g = setup(visit(), { services: [...SERVICES, PEDICURE] });
  const get = globalThis.__api.get;
  globalThis.__api.get = (url, opts) => (url === '/api/marketing/gift-cards' ? (g.calls.get.push({ url, opts }), Promise.resolve({ items: [card] })) : get(url, opts));
  await settle(g);
  const cardCalls = () => g.calls.get.filter((x) => x.url === '/api/marketing/gift-cards').length;
  assert.equal(cardCalls(), 0, 'le carte si leggono solo quando si aggiunge');
  g.button('Aggiungi servizio').props.onClick();
  await settle(g);
  g.render();
  assert.equal(cardCalls(), 1);
  assert.ok(g.button('Pedicure'));
  g.button('Pedicure').props.onClick();
  g.render();
  assert.deepEqual(find(g.m.tree, (el) => el.type?.name === 'ServicesEditor').props.editItems.map((r) => r.service_id), [3, 4, 5]);
});

test('«Passa a Bea»: rilegge la visita, sposta con from_operator_id e dice a chi è passata', async () => {
  const g = setup();
  await settle(g);
  // la pillola di «Passa a» (quelle delle righe dei servizi non hanno `disabled`)
  const bea = find(g.m.tree, (el) => el.type === 'button' && textOf(el).includes('Bea') && 'disabled' in el.props);
  bea.props.onClick();
  await settle(g);
  assert.ok(g.calls.get.some((x) => x.url === '/api/agenda/appointments/41'), 'prima si rilegge la visita');
  assert.deepEqual(g.moves().map((p) => p.body), [{ start: isoAtMin(DAY, 600), operator_id: 4, from_operator_id: 1, force: false }]);
  const toast = g.lastToast();
  assert.equal(toast.msg, 'Passato a Bea, 10:00');
  assert.equal(toast.icon, 'calendar');
  assert.equal(toast.undo, 'Annulla');
  assert.deepEqual(g.props.onShowDate.calls.at(-1), [DAY]);
  assert.equal(g.props.onMutate.calls.length, 1);
});

test('spostamento dal pannello su uno slot occupato: al 409 si riscrive forzando', async () => {
  const g = setup();
  g.state.onPost = (url, body, n) => (n === 1 ? Promise.reject(conflict(g)) : Promise.resolve({ ...g.state.server }));
  await settle(g);
  // orario scritto a mano: 11:15
  let time = find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Ora di inizio');
  time.props.onChange({ target: { value: '11:15' } });
  g.render();
  time = find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Ora di inizio');
  time.props.onBlur();
  await settle(g);
  assert.deepEqual(g.moves().map((p) => p.body), [
    { start: isoAtMin(DAY, 675), force: false },
    { start: isoAtMin(DAY, 675), force: true },
  ]);
  assert.equal(g.lastToast().msg, 'Spostato · 11:15');
});

test('la visita spostata nel frattempo: niente spostamento, e lo si dice', async () => {
  const g = setup();
  await settle(g);
  g.state.server = visit({ start: isoAtMin(DAY, 14 * 60), updated_at: '2026-09-20T09:00:00.000000+00:00' });
  const later = find(g.m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Posticipa');
  later.props.onClick();
  await settle(g);
  assert.equal(g.moves().length, 0);
  assert.equal(g.lastToast().msg, 'L’appuntamento è cambiato nel frattempo: controlla l’orario e riprova');
});

test('un altro giorno sfogliato dal pannello: «Sposta a …» alla stessa ora, e «Annulla» passa dal torna indietro', async () => {
  const g = setup();
  await settle(g);
  const next = find(g.m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Giorno dopo');
  next.props.onClick();
  g.render();
  const day4 = plus(4);
  assert.deepEqual(g.props.onShowDate.calls.at(-1), [day4], 'l\'agenda di fianco segue il giorno');
  g.button('Sposta a').props.onClick();
  await settle(g);
  assert.deepEqual(g.moves().map((p) => p.body), [{ start: isoAtMin(day4, 600), force: false }]);
  assert.equal(g.lastToast().msg, `Spostato · ${fmtDate(day4, 'it')} · 10:00`);
  // «Annulla» dell'avviso: la voce del gesto, dalla pila del server
  g.state.onPost = (url) => Promise.resolve(url === '/api/agenda/undo' ? { label: 'Spostamento di Maria', date: DAY } : {});
  g.lastToast().undoFn();
  await settle(g);
  const undo = g.calls.post.filter((p) => p.url === '/api/agenda/undo');
  assert.deepEqual(undo.map((p) => p.body), [{ entry_id: 90 }]);
  assert.equal(g.lastToast().msg, 'Annullato · Spostamento di Maria');
  assert.deepEqual(g.props.onShowDate.calls.at(-1), [DAY]);
});

test('«Annulla» di uno spostamento: se intanto un\'altra postazione ha fatto altro, si annulla lo spostamento', async () => {
  const g = setup();
  await settle(g);
  // stesso accesso su due computer: fra lo spostamento e la rilettura della pila
  // la collega ha annullato la visita di un'altra cliente
  g.state.undo = [
    { id: 92, kind: 'cancel', label: 'Annullamento di Bea' },
    { id: 91, kind: 'move', label: 'Spostamento di Maria' },
    { id: 80, kind: 'move', label: 'Spostamento di Carla' },
  ];
  find(g.m.tree, (el) => el.type === 'button' && el.props['aria-label'] === 'Posticipa').props.onClick();
  await settle(g);
  assert.equal(g.moves().length, 1);
  g.state.onPost = () => Promise.resolve({ label: 'Spostamento di Maria', date: DAY });
  g.lastToast().undoFn();
  await settle(g);
  assert.deepEqual(g.calls.post.filter((p) => p.url === '/api/agenda/undo').map((p) => p.body), [{ entry_id: 91 }]);
});

test('il giorno scelto nel campo del pannello: l\'agenda di fianco lo mostra', async () => {
  const g = setup();
  await settle(g);
  find(g.m.tree, (el) => el.type?.name === 'DateInput').props.onPick(plus(6));
  g.render();
  assert.deepEqual(g.props.onShowDate.calls.at(-1), [plus(6)]);
  assert.equal(find(g.m.tree, (el) => el.type?.name === 'DateInput').props.value, plus(6));
  assert.ok(g.button('Sposta a'));
});

test('un evento live sulla visita: il pannello si rilegge e mostra la versione nuova', async () => {
  const g = setup();
  await settle(g);
  const startInput = () => find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Ora di inizio');
  assert.equal(startInput().props.value, '10:00');
  g.state.server = visit({ start: isoAtMin(DAY, 14 * 60), updated_at: '2026-09-20T09:00:00.000000+00:00' });
  // un evento di un'altra visita non la fa rileggere
  const before = g.calls.get.filter((x) => x.url === '/api/agenda/appointments/41').length;
  globalThis.__useLive([{ type: 'appointment.moved', payload: { appointment_id: 55 } }]);
  await settle(g);
  assert.equal(g.calls.get.filter((x) => x.url === '/api/agenda/appointments/41').length, before);
  globalThis.__useLive([{ type: 'appointment.moved', payload: { appointment_id: 41 } }]);
  await settle(g);
  assert.equal(startInput().props.value, '14:00');
  assert.equal(g.panel().props.sub.includes('14:00'), true);
});

test('la nota non salvata resta sopra la versione nuova arrivata da fuori, e lo si dice', async () => {
  const g = setup();
  await settle(g);
  find(g.m.tree, (el) => el.type === 'textarea').props.onChange({ target: { value: 'Porta la foto' } });
  g.render();
  g.state.server = visit({ note: 'Allergia al nichel', updated_at: '2026-09-20T09:00:00.000000+00:00' });
  globalThis.__useLive([{ type: 'appointment.updated', payload: { appointment_id: 41 } }]);
  await settle(g);
  assert.equal(find(g.m.tree, (el) => el.type === 'textarea').props.value, 'Porta la foto');
  assert.deepEqual(g.lastToast(), {
    msg: 'Servizi o nota cambiati nel frattempo: le tue modifiche non salvate sono state riportate sulla versione nuova. Controlla prima di salvare.',
    icon: 'alert',
  });
});

test('nota modificata: «Salva» scrive sulla versione letta (expected_updated_at)', async () => {
  const g = setup();
  await settle(g);
  find(g.m.tree, (el) => el.type === 'textarea').props.onChange({ target: { value: 'Porta la foto' } });
  g.render();
  g.footButton('Salva').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.put.map((p) => [p.url, p.body]), [
    ['/api/agenda/appointments/41', { expected_updated_at: '2026-09-20T08:00:00.000000+00:00', note: 'Porta la foto' }],
  ]);
  assert.deepEqual(g.lastToast(), { msg: 'Appuntamento aggiornato', icon: 'check' });
  assert.equal(g.props.onMutate.calls.length, 1);
});

test('salvataggio sopra un altro impegno (409): si scrive forzando e lo si dice', async () => {
  const g = setup();
  g.state.onPut = (body, n) => (n === 1 ? Promise.reject(conflict(g)) : Promise.resolve({ ...g.state.server, ...body }));
  await settle(g);
  find(g.m.tree, (el) => el.type === 'textarea').props.onChange({ target: { value: 'Porta la foto' } });
  g.render();
  g.footButton('Salva').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.put.map((p) => p.body.force), [undefined, true]);
  assert.deepEqual(g.lastToast(), { msg: 'Appuntamento aggiornato · si sovrappone a un altro impegno', icon: 'alert' });
});

test('salvataggio su una versione superata (412): mai forzare, si ricarica e si dice perché', async () => {
  const g = setup();
  g.state.onPut = () => Promise.reject(new g.ApiError(412, 'L’appuntamento è stato modificato da un’altra postazione', {}));
  await settle(g);
  find(g.m.tree, (el) => el.type === 'textarea').props.onChange({ target: { value: 'Porta la foto' } });
  g.render();
  const before = g.calls.get.filter((x) => x.url === '/api/agenda/appointments/41').length;
  g.footButton('Salva').props.onClick();
  await settle(g);
  assert.equal(g.calls.put.length, 1);
  assert.ok(g.calls.get.filter((x) => x.url === '/api/agenda/appointments/41').length >= before + 2, 'rilettura prima e ricarico dopo');
  assert.deepEqual(g.lastToast(), { msg: 'L’appuntamento è stato modificato da un’altra postazione', icon: 'alert' });
});

test('mentre si salva i servizi non si toccano: la risposta riscrive le righe (09-18)', async () => {
  const g = setup();
  await settle(g);
  const editor = () => find(g.m.tree, (el) => el.type === 'fieldset');
  assert.ok(find(editor(), (el) => el.props?.['aria-label'] === 'Ora di fine del servizio'), 'le righe dei servizi stanno lì dentro');
  assert.equal(editor().props.disabled, false);
  g.button('Bea', editor()).props.onClick();          // il taglio passa a Bea
  g.render();
  let saved;
  g.state.onPut = () => new Promise((r) => { saved = r; });
  g.footButton('Salva').props.onClick();
  await settle(g);
  assert.equal(editor().props.disabled, true);
  saved({ ...visit(), updated_at: '2026-09-20T09:00:00.000000+00:00' });
  await settle(g);
  assert.equal(editor().props.disabled, false);
});

test('la fine di un servizio: se non cambia non si annuncia nessuno slittamento (09-19)', async () => {
  const g = setup(visit({ items: [item(412, 4, 'Colore', 60, 30, '60.00'), item(411, 3, 'Taglio', 30, 0, '35.00')] }));
  await settle(g);
  const end = () => find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Ora di fine del servizio');
  assert.equal(end().props.value, '11:00');
  end().props.onBlur({ target: { value: '11:00' } });
  g.render();
  assert.deepEqual(g.toasts(), []);
  assert.equal(g.footButton('Salva'), null, 'niente da salvare');
  end().props.onBlur({ target: { value: '11:15' } });
  g.render();
  assert.match(g.lastToast().msg, /^Taglio slitta alle 11:45: fra i due restano 30 minuti/);
  assert.ok(g.footButton('Salva'));
});

test('annullamento chiesto dalla cliente sotto le 24 ore: by_client e caparra trattenuta', async () => {
  const appt = visit({ start: new Date(Date.now() + 2 * 3600000).toISOString(), deposit_status: 'paid', deposit_amount: '20.00' });
  const g = setup(appt);
  await settle(g);
  g.footButton('Cancella').props.onClick();
  g.render();
  assert.equal(g.panel().props.title, 'Cancella appuntamento');
  g.button('La cliente, che ha disdetto').props.onClick();
  g.render();
  assert.match(textOf(g.panel()), /Mancano meno di 24 ore/);
  assert.equal(g.footButton('Conferma cancellazione').props.disabled, true, 'senza motivazione non si conferma');
  g.button('Richiesta cliente').props.onClick();
  g.render();
  g.footButton('Conferma cancellazione').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.post.map((p) => [p.url, p.body]), [
    ['/api/agenda/appointments/41/cancel', { reason: 'Richiesta cliente', by_client: true }],
  ]);
  assert.deepEqual(g.lastToast(), { msg: 'Appuntamento cancellato · caparra trattenuta', icon: 'x' });
  assert.equal(g.props.onMutate.calls.length, 1);
  assert.ok(g.calls.get.some((x) => x.url === '/api/agenda/waitlist'), 'lo slot liberato si offre alla lista d\'attesa');
  assert.equal(g.props.onClose.calls.length, 1, 'nessuna in attesa: il pannello si chiude');
});

test('no-show di una visita cominciata: la motivazione proposta e lo slot liberato', async () => {
  const g = setup(visit({ start: new Date(Date.now() - 3600000).toISOString() }));
  await settle(g);
  g.footButton('No-show').props.onClick();
  g.render();
  assert.equal(g.panel().props.title, 'Segna no-show');
  g.footButton('Conferma no-show').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.post.map((p) => [p.url, p.body]), [
    ['/api/agenda/appointments/41/no-show', { reason: 'Mancata presenza' }],
  ]);
  assert.deepEqual(g.lastToast(), { msg: 'No-show registrato · slot liberato', icon: 'alert' });
  assert.equal(g.props.onClose.calls.length, 1);
});

test('caparra da versare: link di pagamento, Stripe non configurato, incasso al banco', async () => {
  const due = new Date(Date.now() + 5 * 86400000).toISOString();
  const g = setup(visit({ deposit_status: 'required', deposit_amount: '20.00', deposit_due_at: due }));
  g.state.onPost = (url) => Promise.resolve(url.endsWith('/deposit-link') ? { url: 'https://pay.example/x', due_at: due } : { ...g.state.server, deposit_status: 'paid' });
  await settle(g);
  g.button('Invia link di pagamento').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.post.at(-1), { url: '/api/sales/appointments/41/deposit-link', body: {} });
  assert.deepEqual(g.lastToast(), { msg: 'Link di pagamento inviato alla cliente', icon: 'check' });
  assert.equal(g.props.onMutate.calls.at(-1)[0].deposit_payment_link, 'https://pay.example/x');
  // col link già mandato il bottone sollecita
  g.state.onPost = () => Promise.reject(new g.ApiError(503, 'Stripe non configurato', {}));
  g.button('Sollecita').props.onClick();
  await settle(g);
  assert.equal(g.lastToast().msg, 'Pagamenti online non configurati: collega Stripe in Impostazioni → Pagamenti');
  g.state.onPost = () => Promise.resolve({ ...g.state.server, deposit_status: 'paid' });
  g.button('Incassata: contanti').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.post.at(-1), { url: '/api/agenda/appointments/41/deposit-cashed', body: { method: 'cash' } });
  assert.deepEqual(g.lastToast(), { msg: 'Caparra incassata e registrata in cassa', icon: 'check' });
});

test('«Riprogramma»: orari liberi per questa visita, e l\'orario preso nel frattempo si forza solo al secondo «Sposta qui»', async () => {
  const g = setup();
  const s1 = isoAtMin(DAY, 11 * 60), s2 = isoAtMin(DAY, 11 * 60 + 30);
  g.state.slots = [{ start: s1, assignment: [] }, { start: s2, assignment: [] }];
  await settle(g);
  g.footButton('Riprogramma').props.onClick();
  await settle(g);
  const el = find(g.m.tree, (x) => x.type?.name === 'RescheduleFlow');
  assert.ok(el, 'il flusso di riprogrammazione');
  const rf = mount(el.type, el.props);
  mounted.push(rf);
  await flush(); rf.render();
  const avail = g.calls.get.filter((x) => x.url === '/api/agenda/availability');
  assert.deepEqual(avail.at(-1).opts.params, {
    date: DAY, items: [{ service_id: 3, operator_id: 1 }, { service_id: 4, operator_id: 1 }], location_id: undefined, exclude_appointment_id: 41,
  });
  const panel = () => find(rf.tree, (x) => x.type?.name === 'DkPanel');
  find(rf.tree, (x) => x.type === 'button' && textOf(x) === '11:00').props.onClick();
  rf.render();
  // 11:00 era libero, ma intanto lo ha preso un'altra: ci si ferma e si ricarica
  g.state.onPost = (url, body, n) => (n === 1 || (n === 2 && !body.force) ? Promise.reject(conflict(g)) : Promise.resolve({ ...g.state.server, start: s1 }));
  find(panel().props.foot, (x) => x.type === 'button' && textOf(x).includes('Sposta qui')).props.onClick();
  await flush(); rf.render();
  assert.deepEqual(g.moves().map((p) => p.body), [{ start: s1, force: false }]);
  assert.match(g.lastToast().msg, /^Le 11:00 sono state appena occupate/);
  assert.equal(g.calls.get.filter((x) => x.url === '/api/agenda/availability').length, avail.length + 1, 'orari ricaricati');
  // di nuovo «Sposta qui»: adesso si sposta comunque
  find(panel().props.foot, (x) => x.type === 'button' && textOf(x).includes('Sposta qui')).props.onClick();
  await flush(); rf.render();
  assert.deepEqual(g.moves().map((p) => p.body), [{ start: s1, force: false }, { start: s1, force: false }, { start: s1, force: true }]);
  assert.deepEqual(g.lastToast(), { msg: 'Appuntamento riprogrammato alle 11:00 · forzato', icon: 'alert' });
  assert.equal(g.props.onClose.calls.length, 1, 'riprogrammato: il pannello si chiude');
});

test('check-in e inizio trattamento in un passo: la scorciatoia accanto al check-in, o un bottone solo se il salone lo vuole', async () => {
  // Due passaggi (di partenza): «Check-in» com'era, e accanto «e inizia»
  const g = setup();
  await settle(g);
  const sent = [];
  const post = globalThis.__api.post;
  globalThis.__api.post = (url, body, opts) => { sent.push({ url, params: opts?.params || null }); return post(url, body); };
  assert.ok(g.footButton('Check-in'), 'il check-in di sempre');
  g.footButton('e inizia').props.onClick();
  await settle(g);
  assert.deepEqual(sent, [{ url: '/api/agenda/appointments/41/check-in', params: { start: true } }]);
  assert.equal(g.lastToast().msg, 'Check-in fatto · trattamento iniziato');
  assert.equal(g.props.onClose.calls.length, 1);
  // il check-in semplice resta senza parametri
  const g2 = setup();
  await settle(g2);
  sent.length = 0;
  globalThis.__api.post = (url, body, opts) => { sent.push({ url, params: opts?.params || null }); return post(url, body); };
  find(g2.panel().props.foot, (el) => el.type === 'button' && textOf(el).trim() === 'Check-in').props.onClick();
  await settle(g2);
  assert.deepEqual(sent, [{ url: '/api/agenda/appointments/41/check-in', params: null }]);
  // Un passaggio (Impostazioni): un bottone solo, nessun check-in separato
  const g3 = setup(visit(), { settings: { slot_interval_min: 15, cancel_min_hours: 24, checkin_starts_treatment: true } });
  await settle(g3);
  assert.ok(g3.footButton('Check-in e inizia trattamento'));
  assert.equal(find(g3.panel().props.foot, (el) => el.type === 'button' && textOf(el).trim() === 'Check-in'), null);
  const starts = findAll(g3.panel().props.foot, (el) => el.type === 'button' && textOf(el).includes('inizia'));
  assert.equal(starts.length, 1, 'nessuna scorciatoia a parte');
});

test('caparra versata fuori da beauty su una visita che non la chiedeva: importo e metodo', async () => {
  const g = setup();
  g.state.onPost = () => Promise.resolve({ ...g.state.server, deposit_status: 'paid', deposit_amount: '25.00' });
  await settle(g);
  assert.equal(g.button('Incassata: '), null, 'chiuso è un pulsante solo');
  g.button('Registra caparra versata').props.onClick();
  g.render();
  const field = () => find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Importo della caparra');
  // si apre con la metà del totale della visita (95 €)
  assert.equal(field().props.value, '47,50');
  assert.equal(g.button('Incassata: bonifico / Nexi').props.disabled, false);
  // vuoto o oltre il totale: i pulsanti non registrano
  field().props.onChange({ target: { value: '' } });
  g.render();
  assert.equal(g.button('Incassata: bonifico / Nexi').props.disabled, true);
  field().props.onChange({ target: { value: '120' } });
  g.render();
  assert.equal(g.button('Incassata: bonifico / Nexi').props.disabled, true);
  assert.ok(textOf(g.m.tree).includes('Più del totale della visita'));
  field().props.onChange({ target: { value: '25' } });
  g.render();
  g.button('Incassata: bonifico / Nexi').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.post.at(-1), { url: '/api/agenda/appointments/41/deposit-cashed', body: { method: 'transfer', amount: '25.00' } });
  assert.deepEqual(g.lastToast(), { msg: 'Caparra incassata e registrata in cassa', icon: 'check' });
});

test('caparra chiesta dalle regole ma versata una cifra diversa: parte l\'importo vero', async () => {
  const g = setup(visit({ deposit_status: 'required', deposit_amount: '20.00' }));
  g.state.onPost = () => Promise.resolve({ ...g.state.server, deposit_status: 'paid' });
  await settle(g);
  const field = find(g.m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Importo della caparra');
  assert.equal(field.props.value, '20,00', 'si parte da quella chiesta');
  field.props.onChange({ target: { value: '30,5' } });
  g.render();
  g.button('Incassata: POS').props.onClick();
  await settle(g);
  assert.deepEqual(g.calls.post.at(-1), { url: '/api/agenda/appointments/41/deposit-cashed', body: { method: 'card', amount: '30.50' } });
});

test('senza il permesso della cassa non si registra nessuna caparra', async () => {
  const g = setup(visit(), { hasScope: (s) => s !== 'sales' });
  await settle(g);
  assert.equal(g.button('Registra caparra versata'), null);
});

test('senza il permesso vendite niente «Incassa», e si dice perché (09-16)', async () => {
  const g = setup(visit({ status: 'in_progress' }), { hasScope: (s) => s !== 'sales' });
  await settle(g);
  assert.equal(g.footButton('Incassa'), null);
  assert.ok(g.footButton('Riprogramma'));
  assert.match(textOf(g.panel().props.foot), /Per incassare serve il permesso «vendite»/);
  const h = setup();
  await settle(h);
  assert.ok(h.footButton('Incassa'));
  assert.doesNotMatch(textOf(h.panel().props.foot), /permesso/);
});

test('il margine lo vede chi gestisce il personale: dentro c\'è il costo orario (04-05)', async () => {
  const g = setup(visit(), { hasScope: (s) => s !== 'team' });
  await settle(g);
  assert.equal(g.button('Mostra margine'), null);
  const h = setup();
  await settle(h);
  assert.ok(h.button('Mostra margine'));
});

test('stessa permanenza: le altre visite attaccate si vedono, si aprono, e l\'incasso diventa «Incassa tutto»', async () => {
  stayFixture = [
    { id: 41, start: isoAtMin(DAY, 600), end: isoAtMin(DAY, 690), status: 'confirmed', total_price: '95.00', bill_id: null, items: [] },
    { id: 77, start: isoAtMin(DAY, 690), end: isoAtMin(DAY, 730), status: 'confirmed', total_price: '40.00', bill_id: null,
      items: [{ service_name: 'Piega', operator_name: 'Bea Rossi', operator_id: 4, duration_min: 40 }] },
  ];
  const g = setup();
  await settle(g);
  assert.ok(textOf(g.m.tree).includes('Stessa permanenza'));
  assert.ok(textOf(g.m.tree).includes('Piega · Bea'));
  assert.ok(g.footButton('Incassa tutto · 2 visite'), 'il pulsante dice che si incassa tutto');
  g.button('Piega · Bea').props.onClick();
  await settle(g);
  const call = g.dash.openModal.calls.at(-1);
  assert.equal(call[0], 'apptdetail');
  assert.equal(call[1].appointment.id, 77);
});

test('stessa permanenza già incassata insieme: lo si legge, e niente «Incassa tutto»', async () => {
  stayFixture = [
    { id: 41, start: isoAtMin(DAY, 600), end: isoAtMin(DAY, 690), status: 'confirmed', total_price: '95.00', bill_id: 900, items: [] },
    { id: 77, start: isoAtMin(DAY, 690), end: isoAtMin(DAY, 730), status: 'closed', total_price: '40.00', bill_id: 900, items: [{ service_name: 'Piega' }] },
  ];
  const g = setup();
  await settle(g);
  assert.ok(textOf(g.m.tree).includes('Incassata insieme a'));
  assert.equal(g.footButton('Incassa tutto'), null);
});
