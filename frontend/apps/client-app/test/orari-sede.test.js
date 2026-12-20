// Gli orari in fondo alla Home con le sedi (lib/hours.js, Home.jsx).
// La Home mostrava sempre gli orari del salone, anche quando una sede ha orari
// suoi: con Mare aperto la domenica e il Centro no, la cliente con la visita a
// Mare leggeva «Dom chiuso». Senza orari per sede la Home è quella di sempre.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { addDays, isoAtMin, parseISO, todayStr, toDateStr } from '@youty/shared';
import { BRAND, fakeCtx, loadScreen, pending, reply, text } from './fake-app.mjs';
import { findAll, mount, renderHook } from './load.mjs';
import { homeHours, weekText } from '../src/lib/hours.js';

const t = (it) => it;
const tEn = (it, en) => en;
const WEEK = { ...Object.fromEntries([0, 1, 2, 3, 4].map((d) => [String(d), [['09:00', '13:00'], ['14:00', '19:00']]])), 5: [['09:00', '13:00']], 6: [] };
const MARE_WEEK = { ...Object.fromEntries([0, 1, 2, 3, 4, 5].map((d) => [String(d), [['10:00', '19:00']]])), 6: [['10:00', '14:00']] };
const SALON_TEXT = 'Lun–Ven 9:00–13:00, 14:00–19:00 · Sab 9:00–13:00 · Dom chiuso';
const CENTRO = { id: 1, name: 'Centro', address: 'Via Roma 1', phone: '', is_default: true, opening_hours_week: null };
const MARE = { id: 2, name: 'Mare', address: 'Lungomare 5', phone: '', is_default: false, opening_hours_week: MARE_WEEK };
const MARE_TEXT = 'Lun–Sab 10:00–19:00 · Dom 10:00–14:00';

test('la settimana in una riga, come il riassunto del server, nelle due lingue', () => {
  assert.equal(weekText(WEEK, 'it', t), SALON_TEXT);
  assert.equal(weekText(WEEK, 'en', tEn), 'Mon–Fri 9:00–13:00, 14:00–19:00 · Sat 9:00–13:00 · Sun closed');
  assert.equal(weekText(MARE_WEEK, 'it', t), MARE_TEXT);
  // giorni uguali ma non di fila restano separati
  assert.equal(weekText({ 0: [['09:00', '12:00']], 2: [['09:00', '12:00']] }, 'it', t),
    'Lun 9:00–12:00 · Mar chiuso · Mer 9:00–12:00 · Gio–Dom chiuso');
  assert.equal(weekText({}, 'it', t), '');
  assert.equal(weekText(null, 'it', t), '');
});

test('senza orari per sede: gli orari del salone, come sempre', () => {
  const salon = [{ name: null, text: SALON_TEXT }];
  // sedi non ancora arrivate, o senza risposta
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: undefined, t }), salon);
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: null, t }), salon);
  // due sedi, nessuna con orari suoi, anche con la visita in una delle due
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: [CENTRO, { ...MARE, opening_hours_week: null }], visitLocationId: 2, t }), salon);
  // un salone senza orari scritti non mostra niente
  assert.deepEqual(homeHours({ salonText: '', locations: [CENTRO], t }), []);
});

test('con orari per sede: quelli della sede della prossima visita', () => {
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: [CENTRO, MARE], visitLocationId: 2, t }), [{ name: 'Mare', text: MARE_TEXT }]);
  // la visita al Centro, che segue il salone
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: [CENTRO, MARE], visitLocationId: 1, t }), [{ name: 'Centro', text: SALON_TEXT }]);
});

test('con orari per sede e nessuna visita: ogni sede col suo nome, o la sola sede', () => {
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: [CENTRO, MARE], t }), [
    { name: 'Centro', text: SALON_TEXT },
    { name: 'Mare', text: MARE_TEXT },
  ]);
  // la visita in una sede che non si prenota online: di quella non si sa, si dicono tutte
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: [CENTRO, MARE], visitLocationId: 9, t }).map((r) => r.name), ['Centro', 'Mare']);
  // una sede prenotabile sola, con orari suoi: i suoi, senza nome
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: [{ ...CENTRO, opening_hours_week: MARE_WEEK }], t }), [{ name: null, text: MARE_TEXT }]);
  // in inglese
  assert.deepEqual(homeHours({ salonText: SALON_TEXT, locations: [CENTRO, MARE], visitLocationId: 2, lang: 'en', t: tEn }),
    [{ name: 'Mare', text: 'Mon–Sat 10:00–19:00 · Sun 10:00–14:00' }]);
});

/* ---- la Home ---- */

const day = toDateStr(addDays(parseISO(todayStr()), 3));
const APPT = {
  id: 12, start: isoAtMin(day, 600), end: isoAtMin(day, 630), status: 'confirmed',
  services: [{ service_id: 10, operator_id: 5, name: 'Taglio' }],
  operator: { id: 5, name: 'Sole' }, deposit_status: 'none', deposit_amount: '0.00', gifts: [],
};
const SESSION = { session: { access: 'x' }, client: { first_name: 'Giada' } };
const LOCATIONS = '/api/agenda/public/locations';
/* Le righe degli orari in fondo: i div col testo grigio sotto il nome del salone. */
const hourRows = (s) => findAll(s.tree, (el) => el.type === 'div' && el.props.style?.whiteSpace === 'pre-line');
/* Le sedi della Home si leggono una volta per apertura dell'app: ogni prova
 * riparte da un'app appena aperta. */
const { default: Home, forgetHomeLocations } = await loadScreen('test/fixtures/home-orari.js', ['DepositDue.jsx']);
const freshHome = () => { forgetHomeLocations(); return Home; };
function mountLoggedHome(Home) {
  const outer = renderHook(Home, {});
  const logged = outer.result.type;
  outer.unmount();
  return mount(logged);
}

test('Home senza orari per sede: la stessa riga di prima, con il testo del salone', async () => {
  const Home = freshHome();
  fakeCtx({ brand: { ...BRAND, openingHours: SALON_TEXT } });
  const s = mount(Home);
  try {
    assert.equal(hourRows(s).length, 1);   // mentre le sedi arrivano: quella di sempre
    const [call] = pending('get', LOCATIONS);
    assert.deepEqual(call.args, [{ params: { salon: 'the-parlour' }, auth: false }]);
    await reply(call, [CENTRO, { ...MARE, opening_hours_week: null }]);
    s.render();
    const rows = hourRows(s);
    assert.equal(rows.length, 1);
    assert.equal(text({ tree: rows[0] }), SALON_TEXT);
  } finally { s.unmount(); }
});

test('Home senza sessione, sedi con orari propri: ogni sede col suo nome', async () => {
  const Home = freshHome();
  fakeCtx({ brand: { ...BRAND, openingHours: SALON_TEXT } });
  const s = mount(Home);
  try {
    await reply(pending('get', LOCATIONS)[0], [CENTRO, MARE]);
    s.render();
    assert.deepEqual(hourRows(s).map((r) => text({ tree: r })), [`Centro: ${SALON_TEXT}`, `Mare: ${MARE_TEXT}`]);
  } finally { s.unmount(); }
});

test('Home con la prossima visita a Mare: gli orari di Mare, non «Dom chiuso» del salone', async () => {
  const Home = freshHome();
  fakeCtx({ ...SESSION, brand: { ...BRAND, openingHours: SALON_TEXT } });
  const s = mountLoggedHome(Home);
  try {
    await reply(pending('get', LOCATIONS)[0], [CENTRO, MARE]);
    await reply(pending('get', '/api/agenda/client/appointments')[0], { upcoming: [{ ...APPT, location: { id: 2, name: 'Mare', address: 'Lungomare 5', phone: '' } }], past: [] });
    s.render();
    assert.deepEqual(hourRows(s).map((r) => text({ tree: r })), [`Mare: ${MARE_TEXT}`]);
    // le sedi si leggono una volta sola, anche se la Home le chiede due volte
    assert.equal(pending('get', LOCATIONS).length, 1);
  } finally { s.unmount(); }
});

test('Home: sedi senza risposta (rete, troppe richieste) = gli orari del salone', async () => {
  const Home = freshHome();
  fakeCtx({ brand: { ...BRAND, openingHours: SALON_TEXT } });
  const s = mount(Home);
  try {
    const [call] = pending('get', LOCATIONS);
    call.d.reject(new TypeError('Failed to fetch'));
    await new Promise((r) => setImmediate(r));
    s.render();
    assert.deepEqual(hourRows(s).map((r) => text({ tree: r })), [SALON_TEXT]);
  } finally { s.unmount(); }
});
