// La sede attiva nel contesto (ctx.jsx vero, montato con test/grid-harness.mjs):
// quella della postazione, o quella del pannello aperto sull'agenda. 09-05
// della revisione del 22/12/2026: guardando Prati, «Proponi» per una cliente
// che aveva chiesto Africano la prenotava a Prati.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { find, installDom, loadComponent, mount, tick } from './grid-harness.mjs';

const { DashboardProvider } = await loadComponent('apps/dashboard/src/ctx.jsx', { realCtx: true });
const { default: Sidebar } = await loadComponent('apps/dashboard/src/shell/Sidebar.jsx');

const PRATI = 1, AFRICANO = 2, OSTIA = 3;
const SALON = {
  id: 1, name: 'Beauty', settings: { timezone: 'Europe/Rome' },
  locations: [{ id: PRATI, name: 'Prati', is_default: true }, { id: AFRICANO, name: 'Africano' }],
  closed_locations: [{ id: OSTIA, name: 'Ostia' }],
};
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); globalThis.__session = null; });

/** La dashboard avviata: `ctx()` è il valore che leggono le sezioni. */
async function dashboard({ session = { user: { id: 1 } }, storage = {} } = {}) {
  installDom({ storage });
  document.visibilityState = 'hidden';      // niente stream né polling
  globalThis.__session = session;
  globalThis.__api = { get: (url) => Promise.resolve(url === '/api/core/salon' ? SALON : []) };
  const m = mount(DashboardProvider, { children: null });
  mounted.push(m);
  await tick();
  await tick();
  const ctx = () => m.render().props.value;
  return { ctx, storage };
}

test('la sede del pannello vale in agenda finché è aperto, e non si salva', async () => {
  const { ctx, storage } = await dashboard();
  assert.equal(ctx().locationId, PRATI);
  ctx().openModal('newappt', { prefill: {} }, { locationId: AFRICANO });
  assert.deepEqual([ctx().locationId, ctx().location.name, ctx().panelLocationId], [AFRICANO, 'Africano', AFRICANO]);
  // alla Cassa col cassetto ancora aperto: gli incassi sono della postazione
  ctx().setTab('pos');
  assert.deepEqual([ctx().locationId, ctx().panelLocationId], [PRATI, AFRICANO]);
  ctx().setTab('agenda');
  assert.equal(ctx().locationId, AFRICANO);
  ctx().closeModal();
  assert.deepEqual([ctx().locationId, ctx().panelLocationId], [PRATI, null]);
  assert.equal(storage['dk-location'], undefined, 'la postazione resta com\'era');
});

test('un pannello senza sede, o di una sede che non si vede, lascia quella della postazione', async () => {
  const { ctx } = await dashboard();
  ctx().openModal('newappt', { prefill: {} }, { locationId: AFRICANO });
  ctx().openModal('newappt', { prefill: {} });           // «Prenota» in alto, col primo ancora aperto
  assert.equal(ctx().locationId, PRATI);
  ctx().openModal('apptdetail', {}, { locationId: null });
  assert.equal(ctx().locationId, PRATI);
  ctx().openModal('apptdetail', {}, { locationId: OSTIA });   // chiusa
  assert.deepEqual([ctx().locationId, ctx().panelLocationId], [PRATI, null]);
  mounted.pop().unmount();
  // chi vede solo Prati non passa ad Africano
  const limited = await dashboard({ session: { user: { id: 2 }, location_ids: [PRATI] } });
  limited.ctx().openModal('apptdetail', {}, { locationId: AFRICANO });
  assert.equal(limited.ctx().locationId, PRATI);
});

test('scelta una sede a mano vale quella, anche con un pannello aperto altrove', async () => {
  const { ctx, storage } = await dashboard();
  ctx().openModal('apptdetail', { appointment: { id: 7 } }, { locationId: AFRICANO });
  const id = ctx().modal.id;
  ctx().setLocationId(PRATI);
  assert.equal(ctx().locationId, PRATI);
  assert.equal(ctx().modal.id, id, 'il pannello non si rimonta');
  // e scegliendo quella che si sta già guardando, resta anche a pannello chiuso
  ctx().openModal('apptdetail', { appointment: { id: 7 } }, { locationId: AFRICANO });
  globalThis.__dash = { ...ctx(), hasScope: () => true, fireToast: () => {}, salon: SALON };
  const side = mount(Sidebar, { collapsed: false, onToggleCollapse: () => {} });
  const switcher = find(side.tree, (el) => el.type?.name === 'LocationSwitcher');
  const sw = mount(switcher.type, {});
  find(sw.tree, (el) => el.props?.className === 'dk-salon').props.onClick();
  sw.render();
  find(sw.tree, (el) => el.props?.className === 'dk-row' && el.key === AFRICANO).props.onClick();
  sw.unmount();
  side.unmount();
  assert.equal(ctx().locationId, AFRICANO);
  ctx().closeModal();
  assert.equal(ctx().locationId, AFRICANO);
  assert.equal(storage['dk-location'], '2');
});
