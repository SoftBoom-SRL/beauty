// La finestra del conto aperta dalla visita (pos/modals/SellModal.jsx vera,
// montata con test/grid-harness.mjs).
// Revisione del 22/12/2026: 09-10 (nomi lunghi: la colonna del pagamento
// usciva dalla finestra), 09-16 («Incassa» spento senza dire perché).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { find, findAll, installDom, loadComponent, mount, textOf } from './grid-harness.mjs';

const { default: SellModal } = await loadComponent('apps/dashboard/src/sections/pos/modals/SellModal.jsx', { expand: ['OperatorBlock'] });

const LONG = 'Rimozione gel/softgel/acrilico + Manicure flash + ';
const VISIT = {
  id: 41, status: 'confirmed', location_id: 1, start: '2026-10-01T10:00:00+02:00', deposit_status: 'none', gifts: [],
  client: { id: 141, full_name: 'Maria Russo' },
  items: ['semipermanente', 'fortificante'].map((end, i) => ({
    id: 411 + i, service_id: 11 + i, service_name: LONG + end, operator_id: 1, operator_name: 'Anna Neri', duration_min: 30, price: '40.90',
  })),
};

function setup({ scopes = ['sales'] } = {}) {
  installDom();
  globalThis.__api = { get: () => Promise.resolve([]), post: () => Promise.resolve({}) };
  globalThis.__dash = {
    t: (it) => it, lang: 'it', hasScope: (s) => scopes.includes(s), fireToast() {},
    services: [], serviceCategories: [], operators: [{ id: 1, first_name: 'Anna', last_name: 'Neri', initials: 'AN' }], opColors: {},
    salon: { locations: [{ id: 1, name: 'Prati' }] }, locations: [{ id: 1, name: 'Prati' }],
  };
  return mount(SellModal, { appointment: VISIT, onDone() {}, onClose() {} });
}

test('«Incassa» spento: il motivo si legge accanto, senza passarci sopra col mouse (09-16)', () => {
  const foot = (m) => find(m.tree, (el) => el.type?.name === 'DkModal').props.foot;
  const button = (m) => find(foot(m), (el) => el.type === 'button' && textOf(el).includes('Incassa'));
  const senza = setup({ scopes: ['agenda'] });
  assert.equal(button(senza).props.disabled, true);
  assert.match(textOf(foot(senza)), /Serve il permesso "vendite" per incassare/);
  const con = setup();
  assert.equal(button(con).props.disabled, false);
  assert.doesNotMatch(textOf(foot(con)), /Serve il permesso/);
  find(con.tree, (el) => el.type?.name === 'PaymentsPanel').props.onChange((p) => ({ ...p, method: 'gift_card' }));
  con.render();
  assert.equal(button(con).props.disabled, true);
  assert.match(textOf(foot(con)), /Inserisci il codice della gift card/);
});

test('due servizi dal nome lungo: si leggono interi, e non spingono fuori il totale da incassare (09-10)', () => {
  const m = setup();
  const columns = find(m.tree, (el) => el.props?.style?.gridTemplateColumns);
  // con «1.1fr» da solo il minimo della colonna è il suo contenuto: il nome più lungo la allargava
  assert.deepEqual(columns.props.style.gridTemplateColumns.match(/minmax\([^)]*\)/g), ['minmax(0, 1.1fr)', 'minmax(0, 0.9fr)']);
  for (const it of VISIT.items) {
    const name = findAll(columns, (el) => el.type === 'span' && textOf(el) === it.service_name).at(-1);
    assert.ok(name, it.service_name);
    assert.notEqual(name.props.style.whiteSpace, 'nowrap', 'tagliati coi puntini i due servizi erano la stessa riga');
  }
});
