// Magazzino: le giacenze per sede (inventory.locations sul server). Spente, i
// corpi delle chiamate restano quelli di prima; accese, ogni sede ha la sua
// giacenza e il movimento porta la sede.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  atLocation, byLocationOn, defaultMoveLocation, levelAt, levelState, levelsLine, locationMissing,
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
