// Il pannello della visita con servizi o nota non salvati: prima di chiudersi o
// di lasciare il posto a un altro chiede che farne (09-13 della revisione del
// 22/12/2026: si scriveva «allergica al lattice» al telefono, si premeva Esc o
// si cliccava un'altra visita, e la nota spariva senza una domanda). Il pannello
// è quello vero, e veri sono openModal, closeModal e la guardia di ctx.jsx: la
// dashboard si monta accanto, e il pannello ne legge il contesto.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { find, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { DashboardProvider } = await loadComponent('apps/dashboard/src/ctx.jsx', { realCtx: true });
const { default: ApptDetailModal } = await loadComponent('apps/dashboard/src/sections/agenda/modals/ApptDetailModal.jsx', {
  expand: ['DetailFooter', 'ClientMetaBar', 'WhoWhenCard', 'NoteEditor', 'ServicesEditor', 'ReasonPicker', 'WhoCancels', 'StayCard', 'UnsavedDialog'],
});

const day = parseISO(todayStr());
day.setDate(day.getDate() + 3);
const DAY = toDateStr(day);
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const OPS = [{ id: 1, first_name: 'Anna', last_name: 'Neri', initials: 'AN', service_ids: [3, 4] }];
const SERVICES = [
  { id: 3, name_it: 'Taglio', duration_min: 30, soak_min: 0, price: '35.00', category_id: 1 },
  { id: 4, name_it: 'Piega', duration_min: 20, soak_min: 0, price: '25.00', category_id: 1 },
];
const visit = (extra = {}) => ({
  id: 41, status: 'confirmed', operator_id: 1, start: isoAtMin(DAY, 10 * 60), total_duration_min: 30, total_price: '35.00',
  client: { id: 7, full_name: 'Maria Russo' }, note: '', deposit_status: 'none', deposit_amount: '0.00', location_id: null,
  items: [{ id: 411, service_id: 3, service_name: 'Taglio', operator_id: 1, operator_name: 'Anna', duration_min: 30, soak_min: 0, price: '35.00' }],
  updated_at: '2026-12-20T08:00:00.000000+00:00',
  ...extra,
});

const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); globalThis.__session = null; });

async function setup(appt = visit()) {
  installDom();
  document.visibilityState = 'hidden';      // niente stream né polling
  globalThis.__session = { user: { id: 1 }, is_owner: true };
  const ApiError = globalThis.__ApiError;
  const state = { server: appt, onPut: null, gone: false };
  const calls = { post: [], put: [] };
  globalThis.__api = {
    get: (url) => {
      if (url === '/api/core/salon') return Promise.resolve({ id: 1, name: 'Beauty', settings: { timezone: 'Europe/Rome' }, locations: [], closed_locations: [] });
      if (url === '/api/agenda/appointments/41') return state.gone ? Promise.reject(new ApiError(404, 'Non trovato', {})) : Promise.resolve(state.server);
      if (url === '/api/clients/7') return Promise.resolve({ id: 7, visits: 0 });
      return Promise.resolve([]);
    },
    post: (url, body) => { calls.post.push({ url, body }); return Promise.resolve({ ...state.server }); },
    put: (url, body) => {
      calls.put.push({ url, body });
      if (state.onPut) return state.onPut(body);
      state.server = { ...state.server, ...(body.note != null ? { note: body.note } : {}) };
      return Promise.resolve(state.server);
    },
  };
  const board = mount(DashboardProvider, { children: null });
  mounted.push(board);
  await flush();
  const ctx = () => board.render().props.value;
  ctx().openModal('apptdetail', { appointment: appt });
  const fireToast = spy();
  globalThis.__dash = { ...ctx(), operators: OPS, services: SERVICES, fireToast, session: { is_owner: true } };
  const m = mount(ApptDetailModal, { appointment: appt, onMutate: spy(), onShowDate: spy(), onClose: ctx().closeModal });
  mounted.push(m);
  await flush();
  m.render();
  const note = () => find(m.tree, (el) => el.type === 'textarea' && el.props.placeholder === 'Aggiungi una nota…');
  return {
    m, ctx, state, calls, fireToast, note,
    settle: async () => { await flush(); m.render(); await flush(); m.render(); },
    write: (text) => { note().props.onChange({ target: { value: text } }); m.render(); },
    /** Esc e la «x» del pannello */
    close: () => { find(m.tree, (el) => el.type?.name === 'DkPanel').props.onClose(); m.render(); },
    button: (text) => find(m.tree, (el) => el.type === 'button' && textOf(el).includes(text)),
    foot: (text) => find(find(m.tree, (el) => el.type?.name === 'DkPanel').props.foot, (el) => el.type === 'button' && textOf(el).includes(text)),
    /** la domanda aperta, o null */
    question: () => find(m.tree, (el) => el.type?.name === 'DkConfirm' && el.props.open && el.props.title === 'Modifiche non salvate'),
  };
}

test('senza niente da salvare il pannello si chiude e basta', async () => {
  const g = await setup();
  g.close();
  assert.equal(g.ctx().modal, null);
});

test('Esc con la nota non salvata: si chiede; restando, la nota è ancora lì', async () => {
  const g = await setup();
  g.write('allergica al lattice');
  g.close();
  assert.equal(g.question()?.props.message, 'La nota di Maria Russo non è ancora salvata.');
  assert.equal(g.ctx().modal?.name, 'apptdetail', 'il pannello non si è chiuso');
  g.question().props.onClose();                    // Esc sulla domanda: si torna a scrivere
  g.m.render();
  assert.equal(g.question(), null);
  assert.equal(g.note().props.value, 'allergica al lattice');
  g.close();
  g.question().props.onCancel();                   // «Esci senza salvare»
  assert.equal(g.ctx().modal, null);
  assert.deepEqual(g.calls.put, []);
});

test('un clic su un\'altra visita: «Salva» scrive la nota, poi apre quella', async () => {
  const g = await setup();
  g.write('allergica al lattice');
  g.ctx().openModal('apptdetail', { appointment: { id: 99 } });
  g.m.render();
  assert.equal(g.ctx().modal.props.appointment.id, 41, 'prima si risponde');
  g.question().props.onConfirm();
  await g.settle();
  assert.deepEqual(g.calls.put.map((p) => p.body.note), ['allergica al lattice']);
  assert.equal(g.ctx().modal.props.appointment.id, 99);
});

test('se non si riesce a salvare si resta nel pannello, con la nota e il perché', async () => {
  const g = await setup();
  g.write('allergica al lattice');
  g.close();
  g.state.onPut = () => Promise.reject(new globalThis.__ApiError(500, 'Errore interno', {}));
  g.question().props.onConfirm();
  await g.settle();
  assert.equal(g.question(), null);
  assert.equal(g.ctx().modal?.name, 'apptdetail');
  assert.equal(g.note().props.value, 'allergica al lattice');
  assert.equal(g.fireToast.calls.length, 1);
});

test('«Incassa» salva da sé e non chiede; «Salva» premuto un attimo prima di Esc basta', async () => {
  const g = await setup();
  g.write('allergica al lattice');
  g.foot('Incassa').props.onClick();
  await flush();                                   // il pannello non si è ancora ridisegnato
  assert.equal(g.calls.put.length, 1);
  assert.equal(g.ctx().modal.name, 'sell');

  const h = await setup();
  h.write('allergica al lattice');
  let saved;
  h.state.onPut = () => new Promise((r) => { saved = r; });
  h.foot('Salva').props.onClick();
  await h.settle();
  h.close();
  assert.equal(h.question().props.busy, true, 'sta salvando');
  saved({ ...visit(), note: 'allergica al lattice', updated_at: '2026-12-20T09:00:00.000000+00:00' });
  await h.settle();
  assert.equal(h.ctx().modal, null, 'salvata: si chiude da sé, senza un altro clic');
});

test('«Cancella» con la nota scritta la salva prima, e dei servizi in bozza non chiede niente', async () => {
  const g = await setup();
  g.write('ha l’influenza, richiamare lunedì');
  g.button('Aggiungi servizio').props.onClick();
  g.m.render();
  g.button('Piega').props.onClick();
  g.m.render();
  g.foot('Cancella').props.onClick();
  g.m.render();
  g.button('Malattia').props.onClick();
  g.m.render();
  g.foot('Conferma cancellazione').props.onClick();
  await g.settle();
  assert.equal(g.calls.put.length, 1);
  assert.equal(g.calls.put[0].body.note, 'ha l’influenza, richiamare lunedì');
  assert.equal(g.calls.put[0].body.items, undefined, 'i servizi non salvati di una visita annullata non si scrivono');
  assert.equal(g.calls.post.at(-1).url, '/api/agenda/appointments/41/cancel');
  assert.equal(g.question(), null);
  assert.equal(g.ctx().modal, null);
});

test('la visita tolta altrove: niente domanda, non c\'è più dove salvare', async () => {
  const g = await setup();
  g.write('allergica al lattice');
  g.state.gone = true;
  globalThis.__useLive([{ type: 'appointment.updated', payload: { appointment_id: 41 } }]);
  await g.settle();
  assert.match(g.fireToast.calls.at(-1)[0].msg, /non esiste più/);
  assert.equal(g.ctx().modal, null);
});

test('la scheda della cliente e «Personalizza»: si cambia sezione dopo aver risposto', async () => {
  const g = await setup();
  g.write('allergica al lattice');
  g.button('Apri scheda cliente').props.onClick();
  g.m.render();
  assert.deepEqual([g.ctx().tab, g.ctx().modal?.name], ['agenda', 'apptdetail']);
  g.question().props.onCancel();
  assert.deepEqual([g.ctx().tab, g.ctx().selClient, g.ctx().modal], ['clienti', 7, null]);

  const h = await setup();
  h.write('allergica al lattice');
  h.foot('Cancella').props.onClick();
  h.m.render();
  h.button('Personalizza').props.onClick();
  h.m.render();
  assert.equal(h.ctx().tab, 'agenda');
  h.question().props.onCancel();
  assert.deepEqual([h.ctx().tab, h.ctx().deepLink, h.ctx().modal], ['impostazioni', 'reasons', null]);
});
