// La sede nella prenotazione della cliente. Con più sedi, prima dei servizi
// «Scegli la sede» (proposta quella dell'ultima volta, o la principale) e da lì
// listino, operatrici, orari e prenotazione portano `location_id`: prima l'app
// prenotava sempre nella sede principale. Con una sede sola il passo non c'è e
// le chiamate sono quelle di sempre, senza `location_id`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isoAtMin, todayStr } from '@youty/shared';
import { hasLocationChoice, pickLocation, recallLocation, rememberLocation, withLocation } from '../src/lib/locations.js';
import { BRAND, bookingSent, calls, fail, fakeCtx, loadScreen, lost, pending, reply, tap, text } from './fake-app.mjs';
import { button, findAll, mount } from './load.mjs';

const { default: Prenota } = await loadScreen('src/screens/prenota/index.jsx', ['DepositDue.jsx']);

const CATS = [
  { id: 1, name_it: 'Capelli', name_en: 'Hair', services: [
    { id: 10, name_it: 'Taglio', name_en: 'Haircut', price: '30.00', duration_min: 45 },
  ] },
];
const SOLE = { id: 5, first_name: 'Sole', last_name: 'Rossi', initials: 'SR', color: '#eee', service_ids: [10] };
const LUNA = { id: 6, first_name: 'Luna', last_name: 'Bianchi', initials: 'LB', color: '#ddd', service_ids: [10] };
const LOCS = [
  { id: 1, name: 'Centro', address: 'Via Roma 1', phone: '', is_default: true },
  { id: 2, name: 'Mare', address: 'Lungomare 5', phone: '', is_default: false },
];
const today = todayStr();
const SESSION = { access: 'jwt', client: { id: 1, first_name: 'Giada' } };
const AVAIL_CLIENT = '/api/agenda/client/availability';
const AVAIL_PUBLIC = '/api/agenda/public/availability';

/** Il localStorage del browser, finto: una Map. */
function fakeStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    map,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => { map.set(k, String(v)); },
  };
}
const last = (method, path) => pending(method, path).slice(-1)[0];
const pressed = (s) => findAll(s.tree, (el) => el.type === 'button' && el.props['aria-pressed'] === true).map((el) => el.key);
/* Il React finto non ridisegna da sé: dopo una risposta, un disegno fa girare
 * l'effetto che propone la sede (o riporta alla sede), il secondo ne mostra
 * l'esito, come farebbe il React vero. */
const redraw = (s) => { s.render(); s.render(); };

test('le funzioni della sede: quale proporre, ricordarla, passarla solo se scelta', () => {
  assert.equal(hasLocationChoice(null), false);
  assert.equal(hasLocationChoice([LOCS[0]]), false);
  assert.equal(hasLocationChoice(LOCS), true);
  assert.equal(pickLocation(LOCS), 1);
  assert.equal(pickLocation(LOCS, 2), 2);
  assert.equal(pickLocation(LOCS, 99), 1);          // sede che non c'è più: la principale
  assert.equal(pickLocation([LOCS[1], { ...LOCS[0], is_default: false }]), 2);  // nessuna principale: la prima
  assert.equal(pickLocation([]), null);
  const store = fakeStorage();
  assert.equal(recallLocation('the-parlour', store), null);
  rememberLocation('the-parlour', 2, store);
  assert.equal(recallLocation('the-parlour', store), 2);
  assert.equal(recallLocation('altro-salone', store), null);
  assert.equal(recallLocation('x', fakeStorage({ 'yt.location.x': 'boh' })), null);
  // navigazione privata: il magazzino lancia, e si va avanti senza
  const broken = { getItem() { throw new Error('no'); }, setItem() { throw new Error('no'); } };
  assert.equal(recallLocation('the-parlour', broken), null);
  rememberLocation('the-parlour', 2, broken);
  const params = { salon: 'the-parlour' };
  assert.equal(withLocation(params, null), params);
  assert.deepEqual(withLocation(params, 2), { salon: 'the-parlour', location_id: 2 });
});

test('con più sedi: si sceglie la sede e listino, operatrici, orari e prenotazione sono suoi', async () => {
  globalThis.localStorage = fakeStorage();
  fakeCtx({ session: SESSION });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/catalog/public/services')[0], CATS);
    await reply(pending('get', '/api/staff/public/operators')[0], [SOLE, LUNA]);
    await reply(pending('get', '/api/marketing/client/wallet')[0], { gift_cards: [] });
    await reply(pending('get', '/api/agenda/public/locations')[0], LOCS);
    redraw(s);
    // proposta la principale: listino e operatrici si richiedono per lei
    assert.deepEqual(last('get', '/api/catalog/public/services').args, [{ params: { salon: 'the-parlour', location_id: 1 }, auth: false }]);
    assert.deepEqual(last('get', '/api/staff/public/operators').args, [{ params: { salon: 'the-parlour', location_id: 1 }, auth: false }]);
    await tap(s, /Prenota nell’app/);
    assert.match(text(s), /Scegli la sede.*In quale sede vuoi venire\?CentroVia Roma 1MareLungomare 5/);
    assert.deepEqual(pressed(s), [1]);
    await tap(s, /^Mare/);
    assert.deepEqual(pressed(s), [2]);
    assert.deepEqual(last('get', '/api/catalog/public/services').args, [{ params: { salon: 'the-parlour', location_id: 2 }, auth: false }]);
    await reply(last('get', '/api/catalog/public/services'), CATS);
    await reply(last('get', '/api/staff/public/operators'), [LUNA]);
    s.render();
    await tap(s, 'Continua');
    // ricordata per la prossima volta, e avanti con i servizi della sede
    assert.equal(globalThis.localStorage.map.get('yt.location.the-parlour'), '2');
    assert.match(text(s), /Scegli il servizio/);
    await tap(s, /^Taglio/);
    await tap(s, /^Continua/);
    // solo le operatrici della sede
    assert.match(text(s), /LBLuna/);
    assert.doesNotMatch(text(s), /Sole/);
    const req = pending('get', AVAIL_CLIENT);
    assert.deepEqual(req[0].args, [{ params: { date: today, items: [{ service_id: 10, operator_id: null }], location_id: 2 } }]);
    await reply(req[0], [{ start: isoAtMin(today, 600), assignment: [] }]);
    s.render();
    await tap(s, '10:00');
    await tap(s, 'Continua');
    assert.match(text(s), /SedeMare/);
    await tap(s, /Conferma prenotazione/);
    const post = pending('post', '/api/agenda/client/appointments');
    assert.deepEqual(bookingSent(post[0]), { items: [{ service_id: 10, operator_id: null }], start: isoAtMin(today, 600), location_id: 2 });
    await reply(post[0], { id: 77, start: isoAtMin(today, 600), deposit_status: 'none', deposit_amount: '0.00', location: LOCS[1], confirmation_on_whatsapp: true });
    s.render();
    assert.match(text(s), /Fatto!.*Ti arriva la conferma su WhatsApp.*Mare · Lungomare 5/);
  } finally { s.unmount(); delete globalThis.localStorage; }
});

test('la sede dell’ultima volta è già scelta; «indietro» dai servizi torna alla sede', async () => {
  globalThis.localStorage = fakeStorage({ 'yt.location.the-parlour': '2' });
  const { views } = fakeCtx({ session: null });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/agenda/public/locations')[0], LOCS);
    redraw(s);
    await tap(s, /Prenota nell’app/);
    assert.deepEqual(pressed(s), [2]);
    await tap(s, 'Continua');
    await reply(last('get', '/api/catalog/public/services'), CATS);
    await reply(last('get', '/api/staff/public/operators'), [LUNA]);
    s.render();
    await tap(s, /^Taglio/);
    await tap(s, /^Continua/);
    // senza sessione: l'endpoint pubblico, con la sede
    assert.deepEqual(pending('get', AVAIL_PUBLIC)[0].args[0].params.location_id, 2);
    const back = () => {
      findAll(s.tree, (el) => el.type === 'button' && findAll(el, (x) => x.props?.name === 'chevL').length)[0].props.onClick();
      s.render();
    };
    const title = () => findAll(s.tree, (el) => el.type === 'div' && el.props.style?.fontSize === 21)[0]?.props.children;
    const titles = [];
    for (let i = 0; i < 4; i++) { titles.push(title()); back(); }
    assert.deepEqual(titles, ['Scegli giorno e ora', 'Scegli il servizio', 'Scegli la sede', 'Prenota']);
    assert.deepEqual(views, [['home', undefined]]);
  } finally { s.unmount(); delete globalThis.localStorage; }
});

test('se le sedi arrivano quando la cliente è già ai servizi, prima le si chiede la sede', async () => {
  fakeCtx({ session: null });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/catalog/public/services')[0], CATS);
    await reply(pending('get', '/api/staff/public/operators')[0], [SOLE, LUNA]);
    s.render();
    await tap(s, /Prenota nell’app/);
    assert.match(text(s), /Scegli il servizio/);
    await reply(pending('get', '/api/agenda/public/locations')[0], LOCS);
    redraw(s);
    assert.match(text(s), /Scegli la sede/);
  } finally { s.unmount(); }
});

test('più sedi, e l’elenco non arriva: si richiede, senza prenotare nella principale di nascosto (12-04)', async () => {
  globalThis.localStorage = fakeStorage({ 'yt.location.the-parlour': '2' });
  fakeCtx({ session: SESSION, brand: { ...BRAND, multiLocation: true } });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/catalog/public/services')[0], CATS);
    await reply(pending('get', '/api/staff/public/operators')[0], [SOLE, LUNA]);
    await fail(pending('get', '/api/agenda/public/locations')[0], 502, 'Il server non risponde');
    s.render();
    await tap(s, /Prenota nell’app/);
    assert.match(text(s), /Scegli la sede.*Non siamo riusciti a caricare le sedi\.Riprova/);
    assert.equal(button(s.tree, 'Continua').props.disabled, true);
    await tap(s, 'Riprova');
    await reply(pending('get', '/api/agenda/public/locations')[1], LOCS);
    redraw(s);
    assert.deepEqual(pressed(s), [2]);                 // quella dell'ultima volta
    await tap(s, 'Continua');
    assert.match(text(s), /Scegli il servizio/);
    assert.deepEqual(last('get', '/api/catalog/public/services').args[0].params, { salon: 'the-parlour', location_id: 2 });
  } finally { s.unmount(); delete globalThis.localStorage; }
});

test('più sedi per il branding, e intanto ne è rimasta una: si va ai servizi', async () => {
  fakeCtx({ session: null, brand: { ...BRAND, multiLocation: true } });
  const s = mount(Prenota);
  try {
    await tap(s, /Prenota nell’app/);
    assert.match(text(s), /Scegli la sede/);
    await reply(pending('get', '/api/agenda/public/locations')[0], [LOCS[0]]);
    redraw(s);
    assert.match(text(s), /Scegli il servizio/);
  } finally { s.unmount(); }
});

test('la seconda sede si scopre al riepilogo: si chiede quale, e gli orari sono i suoi', async () => {
  // L'app era aperta da prima che il salone aprisse Mare alle prenotazioni: cambiava la
  // sede sotto l'orario già scelto, che era della principale (nota dell'area 12).
  globalThis.localStorage = fakeStorage({ 'yt.location.the-parlour': '2' });
  fakeCtx({ session: SESSION });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/catalog/public/services')[0], CATS);
    await reply(pending('get', '/api/staff/public/operators')[0], [SOLE, LUNA]);
    s.render();
    await tap(s, /Prenota nell’app/);
    await tap(s, /^Taglio/);
    await tap(s, /^Continua/);
    await reply(last('get', AVAIL_CLIENT), [{ start: isoAtMin(today, 600), assignment: [] }]);
    s.render();
    await tap(s, '10:00');
    await tap(s, 'Continua');
    assert.match(text(s), /Conferma prenotazione/);
    await reply(pending('get', '/api/agenda/public/locations')[0], LOCS);
    redraw(s);
    assert.match(text(s), /Scegli la sede/);
    await reply(last('get', '/api/catalog/public/services'), CATS);
    await reply(last('get', '/api/staff/public/operators'), [LUNA]);
    redraw(s);
    await tap(s, 'Continua');
    await tap(s, /^Continua/);                         // il taglio è rimasto scelto
    assert.equal(last('get', AVAIL_CLIENT).args[0].params.location_id, 2);
    assert.equal(button(s.tree, 'Continua').props.disabled, true);   // l'orario di prima no
  } finally { s.unmount(); delete globalThis.localStorage; }
});

test('con una sede sola l’elenco che non arriva non ferma nessuno', async () => {
  fakeCtx({ session: SESSION });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/catalog/public/services')[0], CATS);
    await lost(pending('get', '/api/agenda/public/locations')[0]);
    s.render();
    await tap(s, /Prenota nell’app/);
    await tap(s, /^Taglio/);
    await tap(s, /^Continua/);
    assert.deepEqual(last('get', AVAIL_CLIENT).args[0].params, { date: today, items: [{ service_id: 10, operator_id: null }] });
  } finally { s.unmount(); }
});

test('con una sede sola nessun passo in più e nessuna sede nelle chiamate', async () => {
  fakeCtx({ session: SESSION });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/agenda/public/locations')[0], [LOCS[0]]);
    await reply(pending('get', '/api/catalog/public/services')[0], CATS);
    await reply(pending('get', '/api/staff/public/operators')[0], [SOLE]);
    await reply(pending('get', '/api/marketing/client/wallet')[0], { gift_cards: [] });
    s.render();
    await tap(s, /Prenota nell’app/);
    assert.match(text(s), /Scegli il servizio/);
    await tap(s, /^Taglio/);
    await tap(s, /^Continua/);
    await reply(pending('get', AVAIL_CLIENT)[0], [{ start: isoAtMin(today, 600), assignment: [] }]);
    s.render();
    await tap(s, '10:00');
    await tap(s, 'Continua');
    assert.doesNotMatch(text(s), /Sede/);
    await tap(s, /Conferma prenotazione/);
    // le chiamate di sempre: niente location_id da nessuna parte
    assert.doesNotMatch(JSON.stringify(calls()), /location_id/);
    assert.equal(pending('get', '/api/catalog/public/services').length, 1);
    assert.deepEqual(bookingSent(pending('post', '/api/agenda/client/appointments')[0]), { items: [{ service_id: 10, operator_id: null }], start: isoAtMin(today, 600) });
  } finally { s.unmount(); }
});

test('cambiando sede, il servizio che lì non si prenota si toglie e la cliente lo legge', async () => {
  // Il massaggio si prenota solo al Centro: al Mare spariva dal listino ma
  // restava scelto, non si poteva togliere e gli orari rispondevano 400.
  const withMassage = [{ ...CATS[0], services: [
    ...CATS[0].services,
    { id: 11, name_it: 'Massaggio', name_en: 'Massage', price: '50.00', duration_min: 60 },
  ] }];
  globalThis.localStorage = fakeStorage();
  const { toasts } = fakeCtx({ session: null });
  const s = mount(Prenota);
  try {
    await reply(pending('get', '/api/agenda/public/locations')[0], LOCS);
    redraw(s);
    await reply(last('get', '/api/catalog/public/services'), withMassage);
    await reply(last('get', '/api/staff/public/operators'), [SOLE]);
    s.render();
    await tap(s, /Prenota nell’app/);
    await tap(s, 'Continua');
    await tap(s, /^Taglio/);
    await tap(s, /^Massaggio/);
    assert.equal(toasts.length, 0);
    // indietro alla sede, e si sceglie il Mare
    findAll(s.tree, (el) => el.type === 'button' && findAll(el, (x) => x.props?.name === 'chevL').length)[0].props.onClick();
    s.render();
    await tap(s, /^Mare/);
    await reply(last('get', '/api/catalog/public/services'), CATS);
    await reply(last('get', '/api/staff/public/operators'), [LUNA]);
    redraw(s);
    await tap(s, 'Continua');
    assert.equal(toasts.length, 1);
    assert.match(toasts[0].msg, /non si prenotano in questa sede/);
    assert.doesNotMatch(text(s), /Massaggio/);
    // resta il taglio, e la richiesta degli orari porta solo lui
    await tap(s, /^Continua/);
    assert.deepEqual(last('get', AVAIL_PUBLIC).args[0].params.items, [{ service_id: 10, operator_id: null }]);
  } finally { s.unmount(); delete globalThis.localStorage; }
});
