// Magazzino: le giacenze per sede (inventory.locations sul server). Spente, i
// corpi delle chiamate restano quelli di prima; accese, ogni sede ha la sua
// giacenza e il movimento porta la sede.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  atLocation, byLocationOn, defaultMoveLocation, levelAt, levelState, levelsLine, locationMissing, locationShortages,
  showLocationSwitch, thresholdValue, transferTargets, withLocation,
} from '../src/sections/magazzino/locations.js';
import { find, findAll, installDom, loadComponent, mount, textOf, tick } from './grid-harness.mjs';

const { default: MagazzinoSection } = await loadComponent('apps/dashboard/src/sections/magazzino/index.jsx', {
  stubs: ['ProdottiSub.jsx', 'OrdiniSub.jsx', 'FornitoriSub.jsx', 'StoricoSub.jsx'],
});

const t = (it) => it;
const CENTRO = { id: 1, name: 'Centro', is_default: true };
const MARE = { id: 2, name: 'Mare' };

test('spente di serie: senza risposta o con enabled false', () => {
  assert.equal(byLocationOn(null), false);
  assert.equal(byLocationOn({ enabled: false }), false);
  assert.equal(byLocationOn({ enabled: true }), true);
});

test('il pulsante «Sedi»: solo il titolare, con più sedi o con l’interruttore acceso', () => {
  assert.equal(showLocationSwitch({ isOwner: true, salonLocations: [CENTRO], settings: null }), false);
  assert.equal(showLocationSwitch({ isOwner: true, salonLocations: [CENTRO, MARE], settings: null }), true);
  assert.equal(showLocationSwitch({ isOwner: false, salonLocations: [CENTRO, MARE], settings: { enabled: true } }), false);
  // una sede eliminata dopo l'accensione: si deve poter spegnere
  assert.equal(showLocationSwitch({ isOwner: true, salonLocations: [CENTRO], settings: { enabled: true } }), true);
});

test('lo stato della sede come sul server', () => {
  assert.equal(levelState(2, 2), 'low');
  assert.equal(levelState(3, 2), 'warning');
  assert.equal(levelState(4, 2), 'ok');
  assert.equal(levelState(0, 0), 'low');
});

test('la giacenza in una sede: la riga del server, o zero con la soglia del prodotto', () => {
  const p = {
    min_threshold: '2.00',
    stock_levels: [{ location_id: 1, location_name: 'Centro', qty: '5.00', min_threshold: '4.00', stock_state: 'ok' }],
  };
  assert.deepEqual(levelAt(p, 1), { qty: 5, min: 4, ownMin: 4, state: 'ok' });
  assert.deepEqual(levelAt(p, 2), { qty: 0, min: 2, ownMin: null, state: 'low' });
  assert.equal(levelsLine(p, [CENTRO, MARE]), 'Centro 5 · Mare 0');
  assert.deepEqual(levelAt({ stock_levels: [] }, 1), { qty: 0, min: 0, ownMin: null, state: 'low' });
});

test('la sede proposta per un movimento', () => {
  const locations = [CENTRO, MARE];
  assert.equal(defaultMoveLocation({ selected: 2, activeId: 1, locations }), 2);
  assert.equal(defaultMoveLocation({ selected: 'all', activeId: 1, locations }), 1);
  assert.equal(defaultMoveLocation({ selected: 'all', activeId: 9, locations }), null);
  assert.equal(defaultMoveLocation({ selected: 'all', activeId: null, locations: [MARE] }), 2);
  assert.deepEqual(transferTargets(locations, 1), [MARE]);
});

test('spente, il corpo del movimento è quello di prima', () => {
  const body = { qty: 2, kind: 'internal_use', reason: 'Uso interno', operator_id: null };
  assert.equal(withLocation(body, { on: false, locationId: 2 }), body);
  assert.deepEqual(withLocation(body, { on: true, locationId: 2 }), { ...body, location_id: 2 });
  assert.deepEqual(
    withLocation({ ...body, kind: 'transfer' }, { on: true, locationId: 1, toLocationId: 2 }),
    { ...body, kind: 'transfer', location_id: 1, to_location_id: 2 },
  );
});

test('cosa manca per confermare', () => {
  assert.equal(locationMissing({ on: false, locationId: null }, t), '');
  assert.equal(locationMissing({ on: true, locationId: null }, t), 'Scegli la sede');
  assert.equal(locationMissing({ on: true, locationId: 1, transfer: true, toLocationId: null }, t), 'Scegli la sede di arrivo');
  assert.equal(locationMissing({ on: true, locationId: 1, transfer: true, toLocationId: 2 }, t), '');
});

test('la scorta minima della sede scritta nel campo', () => {
  assert.equal(thresholdValue(''), null);
  assert.equal(thresholdValue('  '), null);
  assert.equal(thresholdValue('3'), 3);
  assert.equal(thresholdValue('1,5'), 1.5);
  assert.equal(thresholdValue('1.000'), 1000);
  assert.equal(thresholdValue('-1'), undefined);
  assert.equal(thresholdValue('abc'), undefined);
});

test('la sezione passa l’interruttore alle sottosezioni: acceso solo se il server lo dice', async () => {
  for (const [answer, expected] of [[{ enabled: true, locations_count: 2 }, true], [{ enabled: false, locations_count: 2 }, false]]) {
    installDom();
    globalThis.__dash = { t, subTab: null, setSubTab: () => {}, fireToast: () => {}, hasScope: () => true };
    globalThis.__api = {
      get: (url) => {
        if (url === '/api/inventory/location-stock') return Promise.resolve(answer);
        if (url === '/api/inventory/products') return Promise.resolve({ items: [], count: 0 });
        return Promise.resolve([]);
      },
    };
    const m = mount(MagazzinoSection);
    try {
      await tick();
      m.render();
      const sub = findAll(m.tree, (el) => el.type?.name === 'ProdottiSub')[0];
      assert.equal(sub.props.byLocation, expected);
      assert.deepEqual(sub.props.stockSettings, answer);
    } finally { m.unmount(); }
  }
});

test('«Carico merce»: «Attuale» e «dopo» sono della sede in cui entra la merce', async () => {
  const { default: RestockModal } = await loadComponent('apps/dashboard/src/sections/magazzino/RestockModal.jsx');
  installDom();
  globalThis.__dash = { t, lang: 'it', fireToast() {}, locations: [CENTRO, MARE] };
  // cinque al Centro, niente a Mare: si leggeva «Attuale: 5 → 6» scegliendo Mare
  const cream = {
    id: 7, name: 'Crema', active: true, stock_qty: '5.00', min_threshold: '2.00', stock_state: 'ok',
    stock_levels: [{ location_id: 1, qty: '5.00', min_threshold: null, stock_state: 'ok' }],
  };
  assert.deepEqual([atLocation(cream, 2).stock_qty, atLocation(cream, 2).stock_state, atLocation(cream, null)], [0, 'low', cream]);
  const at = (byLocation, defaultLocationId) => {
    const m = mount(RestockModal, { allProds: [cream], suppliers: [], onClose() {}, onDone() {}, byLocation, defaultLocationId });
    try {
      const row = () => find(m.tree, (el) => el.type === 'button' && el.props.className === 'dk-row');
      const picker = textOf(row());
      row().props.onClick();
      m.render();
      return [picker.includes('sottoscorta'), textOf(m.tree).match(/Attuale: .*?→ \d+/)[0]];
    } finally { m.unmount(); }
  };
  assert.deepEqual(at(true, 2), [true, 'Attuale: 0 unità → 1']);
  assert.deepEqual(at(true, 1), [false, 'Attuale: 5 unità → 6']);
  assert.deepEqual(at(false, null), [false, 'Attuale: 5 unità → 6']);
});

/* ---- «Genera ordini» (08-05 della revisione del 22/12/2026) ---- */
const row = (location_id, qty, stock_state, min_threshold = null) => ({ location_id, qty, min_threshold, stock_state });
// quattordici al Centro e quattro a Mare: nel salone bastano, a Mare no
const gel = { id: 1, name: 'Gel', active: true, stock_qty: '18.00', min_threshold: '5.00', stock_state: 'ok', stock_levels: [row(1, '14.00', 'ok'), row(2, '4.00', 'low')] };
const lacca = { ...gel, id: 2, name: 'Lacca', stock_levels: [row(1, '18.00', 'ok')] };                        // a Mare non c'è mai stata
const tinta = { ...gel, id: 3, name: 'Tinta', stock_qty: '3.00', stock_state: 'low', stock_levels: [row(1, '3.00', 'low')] }; // da riordinare davvero
const crema = { ...gel, id: 4, name: 'Crema', stock_levels: [row(1, '0.00', 'low', '6.00'), row(2, '18.00', 'ok')] };

test('la merce da spostare: basta nel salone, manca in una sede che la tiene', () => {
  const short = (products, locations = [CENTRO, MARE]) => locationShortages(products, locations).map((s) => [s.product.name, s.location.name, s.qty, s.min]);
  assert.deepEqual(short([gel, lacca, tinta, crema]), [['Crema', 'Centro', 0, 6], ['Gel', 'Mare', 4, 5]]);
  assert.deepEqual(short([gel, crema], [MARE]), [['Gel', 'Mare', 4, 5]]); // chi vede una sede sola
  assert.deepEqual(short([{ ...gel, active: false }]), []);
  assert.deepEqual(short(null), []);
});

test('«Genera ordini» non dice «tutto sopra soglia» se una sede è sotto scorta', async () => {
  const { default: OrdiniSub } = await loadComponent('apps/dashboard/src/sections/magazzino/OrdiniSub.jsx', { stubs: ['OrderCard.jsx'] });
  installDom();
  const press = async (allProds, { orders = [], byLocation = true, locations = [CENTRO, MARE] } = {}) => {
    const toasts = [];
    globalThis.__dash = { t, lang: 'it', fireToast: (x) => toasts.push(x.msg), salon: { name: 'Prova' }, locations, locationId: 1 };
    globalThis.__api = { get: () => Promise.resolve({ items: [], count: 0 }), post: () => Promise.resolve(orders) };
    const m = mount(OrdiniSub, { suppliers: [], allProds, canWrite: true, refreshShared() {}, liveTick: 0, byLocation });
    try {
      await tick();
      m.render();
      assert.equal(find(m.tree, (el) => el.props['data-to-move']), null); // prima di premere, niente
      findAll(m.tree, (el) => el.type === 'button' && textOf(el).includes('Genera ordini'))[0].props.onClick();
      await tick();
      m.render();
      return [toasts, textOf(find(m.tree, (el) => el.props['data-to-move']) || '')];
    } finally { m.unmount(); }
  };

  const [toasts, note] = await press([gel, lacca]);
  assert.deepEqual(toasts, ['Nessun riordino necessario · nel totale del salone la merce basta']);
  assert.match(note, /Gel a Mare \(4, minimo 5\)/);
  assert.match(note, /Trasferimento ad altra sede/);
  // chi vede solo Mare non può trasferire dal Centro
  assert.match((await press([gel], { locations: [MARE] }))[1], /Chiedi a chi vede le altre sedi/);

  // bozze generate, e in più qualcosa da spostare
  assert.match((await press([gel, tinta], { orders: [{ id: 9 }] }))[1], /Gel a Mare/);
  // sotto soglia, ma già in un ordine aperto
  assert.deepEqual(await press([tinta]), [['Niente da aggiungere · i prodotti sotto soglia sono già in un ordine aperto'], '']);
  // spente le giacenze per sede, o tutto a posto: la frase di sempre
  assert.deepEqual(await press([gel], { byLocation: false }), [['Nessun riordino necessario · tutti i prodotti sono sopra soglia'], '']);
  assert.deepEqual(await press([lacca]), [['Nessun riordino necessario · tutti i prodotti sono sopra soglia'], '']);
});
