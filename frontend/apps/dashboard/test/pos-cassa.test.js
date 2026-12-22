// La cassa di un giorno (sections/pos/RegisterTab.jsx vera, montata con
// test/grid-harness.mjs): che cosa si vede quando non si carica, e il giorno
// scritto a tastiera.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { todayStr } from '@youty/shared';
import { find, installDom, loadComponent, mount, tick } from './grid-harness.mjs';

const { default: RegisterTab } = await loadComponent('apps/dashboard/src/sections/pos/RegisterTab.jsx');

test('una cassa che non si carica dice perché e si può riprovare, senza restare grigia', async () => {
  installDom();
  const asked = [];
  let down = true;
  globalThis.__dash = { t: (it) => it, lang: 'it', fireToast() {}, hasScope: () => true, session: {}, locations: [], allLocations: [], locationId: null };
  globalThis.__api = {
    get: async (path, { params }) => {
      asked.push([path, params.date]);
      if (down) throw new globalThis.__ApiError({ status: 503, message: 'Servizio non disponibile' });
      return { by_method: {}, payments: [], cash_in: '45.00', sold: '45.00', receipt: '45.00', no_receipt: '0.00', due_left: '0.00', refunded: '0.00' };
    },
  };
  const m = mount(RegisterTab);
  const retry = () => find(m.tree, (el) => el.props?.action === 'Riprova');
  const greys = () => find(m.tree, (el) => el.props?.className === 'skel');
  try {
    assert.ok(greys());
    assert.equal(retry(), null);
    await tick();
    m.render();
    assert.ok(retry());
    down = false;
    retry().props.onAction();
    m.render();
    await tick();
    m.render();
    assert.deepEqual([retry(), greys()], [null, null]);
    assert.deepEqual(asked, [['/api/sales/register', todayStr()], ['/api/sales/register', todayStr()]]);
    // il giorno si chiede solo quando è intero
    assert.equal(find(m.tree, (el) => el.type?.name === 'DateInput').props.max, todayStr());
  } finally { m.unmount(); delete globalThis.__api; }
});
