// Gli schermi quando il server non risponde (12-03 della revisione del
// 22/12/2026). Durante un aggiornamento la Home scriveva «Non hai appuntamenti in
// programma» a chi ne aveva uno il sabato, il Portafoglio «Nessuna gift card
// attiva», e i servizi restavano quattro riquadri grigi: ora ogni schermo dice che
// cosa non è arrivato, e «Riprova» lo richiede.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { addDays, isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { fail, fakeCtx, loadScreen, lost, pending, reply, tap, text } from './fake-app.mjs';
import { findAll, mount, renderHook, textOf } from './load.mjs';

globalThis.localStorage = { getItem: () => JSON.stringify({ lines: [{ listing_id: 4, qty: 1 }] }), setItem() {} };   // il carrello
const SESSION = { session: { access: 'x' }, client: { first_name: 'Giada' } };
const skeletons = (s) => findAll(s.tree, (el) => el.props.className === 'skel').length;
const day = toDateStr(addDays(parseISO(todayStr()), 3));
const APPT = {
  id: 12, start: isoAtMin(day, 600), end: isoAtMin(day, 630), status: 'confirmed',
  services: [{ service_id: 10, operator_id: 5, name: 'Taglio' }],
  operator: { id: 5, name: 'Sole' }, deposit_status: 'none', deposit_amount: '0.00', gifts: [],
};
const CATS = [{ id: 1, name_it: 'Capelli', name_en: 'Hair', services: [{ id: 10, name_it: 'Taglio', name_en: 'Haircut', price: '30.00', duration_min: 45 }] }];
const PRODUCT = { id: 4, title_it: 'Maschera', price: '18.50', max_qty: 3, in_stock: true };
const DOC = { id: 3, title_it: 'Informativa privacy', body_it: 'Testo del modulo', warnings_it: '', requires_signature: false };

/** Monta lo schermo `entry` (`pick`: quale componente del modulo, `props`: le sue). */
async function open(entry, { stubs = [], pick = 'default', props = {}, ctx = {} } = {}) {
  const mod = await loadScreen(entry, stubs);
  const { toasts } = fakeCtx({ ...SESSION, ...ctx });
  let Screen = mod[pick];
  if (entry.endsWith('Home.jsx')) {
    // con la sessione la Home è un componente suo, con i suoi hook
    const outer = renderHook(Screen, {});
    Screen = outer.result.type;
    outer.unmount();
  }
  return { s: mount(Screen, props), toasts };
}

// [schermo, chiamata, che cosa non si è caricato, quello che non deve dire, la risposta, che cosa si legge dopo, opzioni]
const SCREENS = [
  ['Home', '/api/agenda/client/appointments', 'i tuoi appuntamenti', /Non hai appuntamenti/, { upcoming: [APPT], past: [] }, /Taglio/, { stubs: ['DepositDue.jsx'] }],
  ['Prenotazioni', '/api/agenda/client/appointments', 'le tue prenotazioni', /Nessun appuntamento|Storico/, { upcoming: [APPT], past: [] }, /Taglio.*Storico/, { stubs: ['DepositDue.jsx'] }],
  ['Wallet', '/api/marketing/client/wallet', 'il tuo portafoglio', /Nessun|Saldo/, { gift_cards: [], coupons: [], loyalty: [] }, /Nessuna gift card attiva/],
  ['GiftCard', '/api/marketing/client/wallet', 'le tue gift card', /Nessuna|Saldo/, { gift_cards: [], coupons: [], loyalty: [] }, /Saldo gift card/],
  ['Negozio', '/api/shop/client/products', 'i prodotti', /Nessun prodotto/, [PRODUCT], /Maschera/],
  ['Carrello', '/api/shop/client/products', 'i prodotti', /vuoto|Totale/, [PRODUCT], /Maschera.*Totale/],
  ['Ordini', '/api/shop/client/orders', 'i tuoi ordini', /Non hai ancora/, [], /Non hai ancora ordini/],
  ['Pacchetti', '/api/catalog/public/packages', 'i pacchetti', /Nessun pacchetto/, [], /Nessun pacchetto disponibile/],
  ['Waitlist', '/api/agenda/client/waitlist', 'le tue richieste', /In lista/, [{ id: 7, service_name: 'Taglio', status: 'active', preference: 'any', created_at: APPT.start }], /Le tue richieste.*Taglio/],
  ['WaitlistNew', '/api/catalog/public/services', 'i servizi', /Capelli/, CATS, /Capelli.*Taglio/],
  ['Profilo', '/api/auth/client/me', 'i tuoi dati', /Telefono|Promemoria/, { first_name: 'Giada', phone: '+39 333 1', lang: 'it' }, /Telefono\+39 333 1.*Promemoria WhatsApp/, { stubs: ['Consensi.jsx'] }],
  ['Consensi', '/api/consents/client/overview', 'questa pagina', /Nessun modulo/, { documents: [], signatures: [], preferences: null, health: null }, /Nessun modulo da firmare/],
  ['Consensi', '/api/consents/client/documents/3', 'il modulo', /Firma$/, DOC, /Testo del modulo/, { pick: 'DocSign', props: { id: 3, health: null, onBack() {}, onOutdated() {}, onSigned() {} } }],
  ['Consensi', '/api/consents/client/signatures/3', 'il modulo firmato', /Firmato il/, { document: DOC, lang: 'it', signed_at: APPT.start, document_version: 1 }, /Firmato il.*Testo del modulo/, { pick: 'SignedDoc', props: { id: 3, onBack() {} } }],
];

for (const [name, path, what, lie, answer, after, opts] of SCREENS) {
  test(`${opts?.pick || name}: il server non risponde, lo dice e «Riprova» richiede`, async () => {
    const { s, toasts } = await open(`src/screens/${name}.jsx`, opts);
    try {
      await fail(pending('get', path)[0], 502, 'Il server non risponde');
      s.render();
      const said = new RegExp(`Non siamo riusciti a caricare ${what}\\.Riprova`);
      assert.match(text(s), said);
      assert.doesNotMatch(text(s), lie);
      assert.equal(skeletons(s), 0);
      assert.deepEqual(toasts, [{ msg: 'Il server non risponde', icon: 'alert' }]);

      await tap(s, 'Riprova');          // si torna al caricamento, poi l'elenco vero
      s.render();
      assert.doesNotMatch(text(s), said);
      assert.ok(skeletons(s) > 0);
      const again = pending('get', path);
      assert.equal(again.length, 2);
      await reply(again[1], answer);
      s.render();
      assert.match(text(s), after);
    } finally { s.unmount(); }
  });
}

test('Prenota: servizi, operatrici e orari che non arrivano si richiedono, senza dire che gli orari sono finiti', async () => {
  const SERVICES = '/api/catalog/public/services';
  const STYLISTS = '/api/staff/public/operators';
  const TIMES = '/api/agenda/client/availability';
  const OPS = [{ id: 5, first_name: 'Sole', last_name: 'Rossi', initials: 'SR', color: '#eee', service_ids: [10] }];
  const { s } = await open('src/screens/prenota/index.jsx', { stubs: ['DepositDue.jsx'] });
  try {
    // tutto giù: «Riprova» ai servizi richiede anche le operatrici
    await fail(pending('get', SERVICES)[0], 502, 'Il server non risponde');
    await fail(pending('get', STYLISTS)[0], 502, 'Il server non risponde');
    s.render();
    await tap(s, /Prenota nell’app/);
    assert.match(text(s), /Non siamo riusciti a caricare i servizi\.Riprova/);
    assert.equal(skeletons(s), 0);
    await tap(s, 'Riprova');
    await reply(pending('get', SERVICES)[1], CATS);
    await fail(pending('get', STYLISTS)[1], 502, 'Il server non risponde');
    s.render();
    await tap(s, /^Taglio/);
    await tap(s, /^Continua/);

    // le operatrici ancora no, gli orari sì: si può andare avanti, ma si legge che manca la scelta
    await reply(pending('get', TIMES)[0], [{ start: isoAtMin(todayStr(), 660), assignment: [] }]);
    s.render();
    assert.match(text(s), /Non siamo riusciti a caricare le operatrici\.Riprova.*11:00/);
    await tap(s, 'Riprova');
    await reply(pending('get', STYLISTS)[2], OPS);
    s.render();
    assert.match(text(s), /Prima disponibileSRSole/);
    assert.equal(pending('get', TIMES).length, 1);        // gli orari c'erano già

    // un altro giorno, e la rete cade
    findAll(s.tree, (el) => el.type === 'button' && /^\D+\d+$/.test(textOf(el)))[2].props.onClick();
    s.render();
    await lost(pending('get', TIMES)[1]);
    s.render();
    assert.match(text(s), /Non siamo riusciti a caricare gli orari di questo giorno\.Riprova/);
    assert.doesNotMatch(text(s), /Nessun orario libero|lista d’attesa/);
    await tap(s, 'Riprova');
    assert.equal(skeletons(s), 9);
    await reply(pending('get', TIMES)[2], []);
    s.render();
    assert.match(text(s), /Nessun orario libero questo giorno/);
  } finally { s.unmount(); }
});

test('Sposta: gli orari che non arrivano si richiedono', async () => {
  const TIMES = '/api/agenda/client/availability';
  const { s } = await open('src/screens/Sposta.jsx', { ctx: { viewParams: { appt: APPT } } });
  try {
    await lost(pending('get', TIMES)[0]);
    s.render();
    assert.match(text(s), /Non siamo riusciti a caricare gli orari di questo giorno\.Riprova/);
    assert.doesNotMatch(text(s), /Nessun orario libero/);
    await tap(s, 'Riprova');
    s.render();
    await reply(pending('get', TIMES)[1], [{ start: isoAtMin(todayStr(), 660) }]);
    s.render();
    assert.match(text(s), /11:00/);
  } finally { s.unmount(); }
});

test('Il negozio che non risponde si richiede allo schermo dopo; chiuso, si ricorda', async () => {
  const { default: Home } = await loadScreen('src/screens/Home.jsx');
  const visit = async (answer) => {
    fakeCtx({});
    const s = mount(Home);
    try {
      const asked = pending('get', '/api/shop/public/shop');
      if (asked.length) await answer(asked[0]);
      s.render();
      return [asked.length, /Negozio/.test(text(s))];
    } finally { s.unmount(); }
  };
  assert.deepEqual(await visit((call) => fail(call, 502, 'Il server non risponde')), [1, false]);
  assert.deepEqual(await visit((call) => fail(call, 404, 'Negozio online non disponibile')), [1, false]);
  assert.deepEqual(await visit(() => {}), [0, false]);
});

test('Carrello: il salone ha chiuso il negozio, lo dice invece di restare in caricamento', async () => {
  const { s, toasts } = await open('src/screens/Carrello.jsx');
  try {
    await fail(pending('get', '/api/shop/client/products')[0], 404, 'Negozio online non disponibile');
    s.render();
    assert.match(text(s), /Il negozio online non è disponibile in questo momento\./);
    assert.equal(skeletons(s), 0);
    assert.deepEqual(toasts, []);
  } finally { s.unmount(); }
});
