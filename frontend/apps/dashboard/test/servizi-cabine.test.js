// Cabine nella sezione Servizi. La finestra «Cabine» e la scelta della cabina
// nella scheda del servizio c'erano (CabinsModal, SvcEditModal), ma nessuno le
// apriva: la lista riceveva `onCabins` senza un pulsante, e la scheda non
// riceveva le cabine. Il salone poteva impostarle solo dall'admin.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { find, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

const { default: ServiziSub } = await loadComponent('apps/dashboard/src/sections/servizi/ServiziSub.jsx');
const { default: ServiziSection } = await loadComponent('apps/dashboard/src/sections/servizi/index.jsx', {
  stubs: ['SubTabs.jsx', 'PacchettiSub.jsx', 'SvcEditModal.jsx', 'PkgEditModal.jsx', 'CabinsModal.jsx'],
});

const t = (it) => it;
const CATS = [{ id: 1, name_it: 'Unghie', color: '#FDE2E4', order: 0 }];
const SVC = {
  id: 1, name_it: 'Pedicure', name_en: '', category_id: 1, duration_min: 45, soak_min: 0, price: '35.00',
  product_cost: '0', supplier_cost: '0', active: true, order: 0, archived_at: null, cabin_id: null,
};
const CABINS = [{ id: 7, name: 'Cabina piedi', quantity: 1, active: true, order: 0, location_id: null }];

test('la lista ha il pulsante «Cabine» quando qualcuno le gestisce', () => {
  installDom();
  const onCabins = spy();
  const props = {
    services: [SVC], loading: false, categories: CATS, operators: [], canEdit: true,
    onCats: spy(), onEdit: spy(), onNew: spy(), onToggleActive: spy(), onArchive: spy(), onRestore: spy(), t, lang: 'it',
  };
  const m = mount(ServiziSub, { ...props, onCabins });
  const extra = find(m.tree, (el) => el.props?.extra).props.extra;
  const button = find(extra, (el) => el.props?.['data-cabins']);
  assert.equal(textOf(button), 'Cabine');
  button.props.onClick();
  assert.equal(onCabins.calls.length, 1);
  const without = mount(ServiziSub, props);
  assert.equal(find(find(without.tree, (el) => el.props?.extra).props.extra, (el) => el.props?.['data-cabins']), null);
});

function section({ canPricing = true } = {}) {
  installDom();
  globalThis.__api = {
    get: (url) => Promise.resolve(url === '/api/catalog/services' ? [SVC] : url === '/api/catalog/cabins' ? CABINS : []),
    post: () => Promise.resolve({}), put: () => Promise.resolve({}), patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t, lang: 'it', subTab: 'servizi', setSubTab: spy(), serviceCategories: CATS, operators: [], locations: [],
    reload: { services: spy(() => Promise.resolve()) }, fireToast: spy(), hasScope: (s) => canPricing || s !== 'pricing', openModal: spy(),
  };
  return mount(ServiziSection, {});
}
const byName = (m, name) => find(m.tree, (el) => typeof el.type === 'function' && el.type.name === name);

test('la scheda del servizio riceve le cabine e apre la loro finestra', async () => {
  const m = section();
  await tick(); m.render();
  byName(m, 'ServiziSub').props.onEdit(SVC);
  m.render();
  const card = byName(m, 'SvcEditModal');
  assert.deepEqual(card.props.cabins, CABINS);
  card.props.onCabins();
  m.render();
  assert.ok(byName(m, 'CabinsModal'), 'la finestra delle cabine si apre dalla scheda');
});

test('senza il permesso del listino la scheda non offre di gestire le cabine', async () => {
  const m = section({ canPricing: false });
  await tick(); m.render();
  byName(m, 'ServiziSub').props.onEdit(SVC);
  m.render();
  assert.equal(byName(m, 'SvcEditModal').props.onCabins, null);
});
