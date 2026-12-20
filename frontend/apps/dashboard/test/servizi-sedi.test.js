// Listino e cabine per sede, aggiuntivi che allungano: la scheda del servizio
// e la finestra delle cabine. Con due sedi lo stesso taglio può costare
// diverso, un servizio può non farsi in una sede e una cabina sta in una sede
// sola; un salone con una sede sola non vede niente di nuovo, e i suoi
// salvataggi non toccano il listino per sede.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  bookableAt, cabinsForLocation, hasLocationCabins, locationPriceRows, locationPricesPayload, serviceAt, servicesAt, servicesForSale,
} from '../src/app/locationPrices.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: SvcEditModal } = await loadComponent('apps/dashboard/src/sections/servizi/SvcEditModal.jsx');
const { default: CabinsModal } = await loadComponent('apps/dashboard/src/sections/servizi/CabinsModal.jsx');
const { default: ServiziSub } = await loadComponent('apps/dashboard/src/sections/servizi/ServiziSub.jsx');

const t = (it) => it;
const CENTRO = { id: 1, name: 'Centro', is_default: true };
const PERIFERIA = { id: 2, name: 'Periferia', is_default: false };
const CUT = {
  id: 5, name_it: 'Taglio', category_id: 1, duration_min: 30, soak_min: 0, price: '35.00', active: true, order: 0,
  location_prices: [{ location_id: 2, price: '30.00', duration_min: null, available: true }],
};

/* ---- regole pure ------------------------------------------------------------ */

test('il servizio visto da una sede: prezzo e durata suoi, o quelli del listino', () => {
  assert.equal(serviceAt(CUT, null), CUT, 'senza sede, il servizio com\'è');
  assert.equal(serviceAt(CUT, 1), CUT, 'senza riga per la sede, il listino del salone');
  const there = serviceAt(CUT, 2);
  assert.deepEqual([there.price, there.duration_min, bookableAt(there)], ['30.00', 30, true]);
  const closed = serviceAt({ ...CUT, location_prices: [{ location_id: 2, price: null, duration_min: 25, available: false }] }, 2);
  assert.deepEqual([closed.price, closed.duration_min, bookableAt(closed)], ['35.00', 25, false]);
  assert.deepEqual(servicesAt([CUT, { id: 6, price: '10.00' }], 2).map((s) => s.price), ['30.00', '10.00']);
  assert.deepEqual(servicesAt(null, 2), []);
});

test('la tabella per sede: righe vuote dove vale il listino, e solo le sedi che cambiano nel corpo', () => {
  const rows = locationPriceRows([CENTRO, PERIFERIA], CUT.location_prices);
  assert.deepEqual(rows, [
    { location_id: 1, name: 'Centro', price: '', duration_min: '', available: true, cabin_id: null },
    { location_id: 2, name: 'Periferia', price: 30, duration_min: '', available: true, cabin_id: null },
  ]);
  assert.deepEqual(locationPricesPayload(rows), [{ location_id: 2, price: '30.00', duration_min: null, available: true, cabin_id: null }]);
  // svuotare tutto = tornare al listino del salone ovunque
  assert.deepEqual(locationPricesPayload(rows.map((r) => ({ ...r, price: '' }))), []);
  // «non prenotabile» da solo basta per avere una riga
  assert.deepEqual(locationPricesPayload([{ location_id: 1, price: '', duration_min: '', available: false }]),
    [{ location_id: 1, price: null, duration_min: null, available: false, cabin_id: null }]);
});

test('le righe di sedi che la tabella non mostra si rimandano com\'erano', () => {
  const saved = [...CUT.location_prices, { location_id: 9, price: '50.00', duration_min: 45, available: true }];
  const rows = locationPriceRows([CENTRO, PERIFERIA], saved);
  assert.deepEqual(locationPricesPayload(rows, saved).map((r) => r.location_id), [2, 9]);
});

/* ---- scheda del servizio ------------------------------------------------------- */

function card(service, props = {}) {
  installDom();
  const onSave = spy(() => Promise.resolve());
  const p = {
    service, categories: [{ id: 1, name_it: 'Capelli', color: '#FDE2E4', order: 0 }], operators: [], canTeam: false, canPricing: true,
    onSave, onClose: spy(), onCatColor: spy(), t, lang: 'it', ...props,
  };
  return { m: mount(SvcEditModal, p), onSave };
}
const save = async (m) => {
  find(find(m.tree, (el) => el.props?.foot).props.foot, (el) => el.type === 'button' && textOf(el).includes('Salva')).props.onClick();
  await Promise.resolve();
};

test('con una sede sola niente «Prezzi per sede», e il salvataggio non li tocca', async () => {
  const { m, onSave } = card(CUT, { locations: [CENTRO] });
  assert.equal(find(m.tree, (el) => el.props?.['data-location-prices']), null);
  await save(m);
  assert.equal('location_prices' in onSave.calls.at(-1)[0], false);
});

test('con due sedi la tabella c\'è, e il prezzo scritto parte col salvataggio', async () => {
  const { m, onSave } = card(CUT, { locations: [CENTRO, PERIFERIA] });
  const rows = findAll(m.tree, (el) => el.props?.['data-location-row'] != null);
  assert.deepEqual(rows.map((r) => textOf(r).trim().split('€')[0]), ['Centro', 'Periferia']);
  const priceOf = (id) => find(find(m.tree, (el) => el.props?.['data-location-row'] === id), (el) => el.props?.['aria-label'] === `Prezzo a ${id === 1 ? 'Centro' : 'Periferia'}`);
  assert.equal(priceOf(2).props.value, 30);
  assert.equal(priceOf(1).props.placeholder, '35.00', 'vuoto mostra il prezzo del listino');
  priceOf(1).props.onChange(40);
  m.render();
  const toggle = find(find(m.tree, (el) => el.props?.['data-location-row'] === 2), (el) => el.props?.label === 'Prenotabile');
  toggle.props.onChange(false);
  m.render();
  await save(m);
  assert.deepEqual(onSave.calls.at(-1)[0].location_prices, [
    { location_id: 1, price: '40.00', duration_min: null, available: true, cabin_id: null },
    { location_id: 2, price: '30.00', duration_min: null, available: false, cabin_id: null },
  ]);
});

test('«Allunga la durata» c\'è solo per un aggiuntivo e parte col salvataggio', async () => {
  const { m, onSave } = card({ ...CUT, location_prices: [], is_addon: false });
  const row = () => find(m.tree, (el) => typeof el.type === 'function' && el.type.name === 'FRow' && el.props.label === 'Allunga la durata');
  assert.equal(row(), null);
  find(find(m.tree, (el) => el.props?.label === 'Aggiuntivo'), (el) => 'on' in (el.props || {})).props.onChange(true);
  m.render();
  assert.ok(find(m.tree, (el) => el.props?.label === 'Durata indicativa'), 'di serie l\'aggiuntivo resta senza tempo');
  find(row(), (el) => 'on' in (el.props || {})).props.onChange(true);
  m.render();
  assert.ok(find(m.tree, (el) => el.props?.label === 'Tempo aggiunto'));
  await save(m);
  const body = onSave.calls.at(-1)[0];
  assert.deepEqual([body.is_addon, body.addon_adds_time], [true, true]);
});

test('un servizio di prima si salva con «Allunga la durata» spento', async () => {
  const { m, onSave } = card({ ...CUT, location_prices: [] });
  await save(m);
  assert.equal(onSave.calls.at(-1)[0].addon_adds_time, false);
});

/* ---- finestra delle cabine ------------------------------------------------------ */

function cabins(locations) {
  installDom();
  const puts = [];
  globalThis.__api = {
    get: () => Promise.resolve([]), post: () => Promise.resolve({}), patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
    put: (url, body) => { puts.push([url, body]); return Promise.resolve({}); },
  };
  const list = [{ id: 7, name: 'Laser', quantity: 1, active: true, order: 0, location_id: null }];
  const m = mount(CabinsModal, { cabins: list, locations, canEdit: true, onChanged: spy(() => Promise.resolve()), onError: spy(), onClose: spy(), t });
  return { m, puts };
}

test('cabine: la sede si sceglie solo con più sedi, e «Tutte le sedi» è com\'era', async () => {
  assert.equal(find(cabins([CENTRO]).m.tree, (el) => el.props?.['data-cabin-location']), null);
  const { m, puts } = cabins([CENTRO, PERIFERIA]);
  const select = find(m.tree, (el) => el.props?.['data-cabin-location']);
  assert.equal(select.props.value, '');
  assert.deepEqual(findAll(select, (el) => el.type === 'option').map((o) => textOf(o)), ['Tutte le sedi', 'Centro', 'Periferia']);
  select.props.onChange({ target: { value: '2' } });
  await Promise.resolve();
  assert.deepEqual(puts.at(-1), ['/api/catalog/cabins/7', { name: 'Laser', quantity: 1, active: true, order: 0, location_id: 2 }]);
});

/* ---- elenco dei servizi --------------------------------------------------------- */

test('nell\'elenco l\'aggiuntivo che allunga ha un tempo vero, «+15m», non indicativo', () => {
  installDom();
  const services = [
    { ...CUT, id: 8, name_it: 'Nail art', duration_min: 15, is_addon: true, location_prices: [] },
    { ...CUT, id: 9, name_it: 'Capelli lunghi', duration_min: 15, is_addon: true, addon_adds_time: true, location_prices: [] },
  ];
  const m = mount(ServiziSub, {
    services, loading: false, categories: [{ id: 1, name_it: 'Capelli', color: '#FDE2E4', order: 0 }], operators: [],
    canEdit: true, onCats: spy(), onEdit: spy(), onNew: spy(), onToggleActive: spy(), onArchive: spy(), onRestore: spy(), t, lang: 'it',
  });
  const duration = (id) => find(find(m.tree, (el) => el.props?.['data-svc'] === id), (el) => el.type === 'span' && /tabnum/.test(el.props?.className || ''));
  assert.equal(duration(8).props.title, 'Durata indicativa: in agenda l’aggiuntivo non occupa tempo');
  assert.equal(duration(9).props.title, undefined);
  assert.match(textOf(duration(9)), /^\+15/);
});

test('un prezzo di sede a 0 € resta 0 €: non diventa «come il listino»', async () => {
  // «Taglio bimbi» gratis in Periferia: riaperta la scheda, il campo sembrava
  // vuoto e un passaggio col Tab lo svuotava davvero; il salvataggio dopo
  // toglieva la riga e tornava il prezzo del listino.
  const free = { ...CUT, location_prices: [{ location_id: 2, price: '0.00', duration_min: null, available: true }] };
  const { m, onSave } = card(free, { locations: [CENTRO, PERIFERIA] });
  const price = find(find(m.tree, (el) => el.props?.['data-location-row'] === 2), (el) => el.props?.['aria-label'] === 'Prezzo a Periferia');
  assert.equal(price.props.value, 0);
  assert.equal(price.props.zeroIsValue, true);
  await save(m);
  assert.deepEqual(onSave.calls.at(-1)[0].location_prices, [
    { location_id: 2, price: '0.00', duration_min: null, available: true, cabin_id: null },
  ]);
});

test('in cassa i servizi costano quanto nella sede della vendita', () => {
  // A Nord la manicure costa 25 € (listino 20 €): al banco partiva a 20 €.
  const nord = servicesForSale([CUT], 2, 2);
  assert.equal(nord[0].price, '30.00');
  // una sede sola, o nessuna sede scelta: il listino del salone, lo stesso array
  const list = [CUT];
  assert.equal(servicesForSale(list, 1, 2), list);
  assert.equal(servicesForSale(list, 2, null), list);
  assert.equal(servicesForSale(list, 2, 1)[0].price, CUT.price);  // al Centro nessuna riga: il listino
});

/* ---- la cabina del servizio per sede ------------------------------------------------
 * Milano e Monza con una «Cabina laser» ciascuna: il servizio poteva puntare a
 * una sola, e nell'altra sede due laser alla stessa ora passavano. La cabina
 * si sceglie anche per sede, nella tabella «Prezzi per sede». */

const LASER_C = { id: 11, name: 'Cabina laser', quantity: 1, active: true, location_id: 1 };
const LASER_P = { id: 12, name: 'Cabina laser', quantity: 1, active: true, location_id: 2 };
const SOLARIUM = { id: 13, name: 'Solarium', quantity: 1, active: true, location_id: null };

test('la colonna «Cabina» c\'è solo se qualche cabina sta in una sede', () => {
  assert.equal(hasLocationCabins([]), false);
  assert.equal(hasLocationCabins([SOLARIUM]), false, 'le cabine di tutte le sedi: come prima');
  assert.equal(hasLocationCabins([SOLARIUM, LASER_P]), true);
  // per la sede: le sue e quelle di tutte le sedi, non quelle delle altre
  assert.deepEqual(cabinsForLocation([LASER_C, LASER_P, SOLARIUM], 2).map((c) => c.id), [12, 13]);
  assert.deepEqual(cabinsForLocation([{ ...LASER_P, active: false }], 2).map((c) => c.id), []);
  assert.deepEqual(cabinsForLocation([{ ...LASER_P, active: false }], 2, 12).map((c) => c.id), [12], 'quella scelta resta');
});

test('senza cabine di sede la tabella è quella di prima', () => {
  const { m } = card(CUT, { locations: [CENTRO, PERIFERIA], cabins: [SOLARIUM] });
  assert.equal(find(m.tree, (el) => el.props?.['data-location-cabin'] != null), null);
});

test('con le cabine di sede la cabina si sceglie per sede e parte col salvataggio', async () => {
  const laser = { ...CUT, cabin_id: 11 };
  const { m, onSave } = card(laser, { locations: [CENTRO, PERIFERIA], cabins: [LASER_C, LASER_P, SOLARIUM] });
  const select = (id) => find(m.tree, (el) => el.props?.['data-location-cabin'] === id);
  assert.equal(select(2).props.value, '', 'vuota = la cabina del servizio');
  assert.deepEqual(findAll(select(2), (el) => el.type === 'option').map((o) => o.props.value), ['', 12, 13]);
  select(2).props.onChange({ target: { value: '12' } });
  m.render();
  await save(m);
  assert.deepEqual(onSave.calls.at(-1)[0].location_prices, [
    { location_id: 2, price: '30.00', duration_min: null, available: true, cabin_id: 12 },
  ]);
});

test('una sede che torna alla cabina del servizio si manda lo stesso, con cabin_id null', async () => {
  // il server tiene la cabina di una sede assente dall'elenco (la dashboard di
  // prima non la conosce): per toglierla la riga deve esserci
  const saved = [{ location_id: 1, price: null, duration_min: null, available: true, cabin_id: 13 }];
  const rows = locationPriceRows([CENTRO, PERIFERIA], saved).map((r) => ({ ...r, cabin_id: null }));
  assert.deepEqual(locationPricesPayload(rows, saved), [
    { location_id: 1, price: null, duration_min: null, available: true, cabin_id: null },
  ]);
  // e una sede che la tabella non mostra la rimanda com'era
  assert.deepEqual(locationPricesPayload(locationPriceRows([PERIFERIA], saved), saved), [
    { location_id: 1, price: null, duration_min: null, available: true, cabin_id: 13 },
  ]);
});

test('il servizio visto da una sede porta la cabina della sede', () => {
  const laser = { ...CUT, cabin_id: 11, location_prices: [{ location_id: 2, price: null, duration_min: null, available: true, cabin_id: 12 }] };
  assert.equal(serviceAt(laser, 2).cabin_id, 12);
  assert.equal(serviceAt(laser, 1).cabin_id, 11);
  assert.equal(serviceAt({ ...laser, location_prices: [{ location_id: 2, price: '20.00' }] }, 2).cabin_id, 11);
});
