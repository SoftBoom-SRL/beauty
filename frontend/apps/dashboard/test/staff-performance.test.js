// Linguetta «Performance» della scheda operatrice: servizi svolti e sede
// (rilievi 6, 10 e 38).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { monthCount, performanceParams } from '../src/sections/staff/performance.js';
import { findAll, loadComponent, mount, textOf } from './grid-harness.mjs';

const { default: PerformancePanel } = await loadComponent('apps/dashboard/src/sections/staff/PerformancePanel.jsx', { expand: ['PerformanceBody'] });

test('servizi svolti del mese in corso; un server di prima non li manda e il riquadro non c\'è', () => {
  const perf = [
    { month: '2026-11', sales_count: 10, services_count: 14 },
    { month: '2026-12', sales_count: 3, services_count: 7 },
  ];
  assert.deepEqual(monthCount(perf, 'services_count'), { known: true, last: 7 });
  assert.deepEqual(monthCount([{ month: '2026-12', sales_count: 3 }], 'services_count'), { known: false, last: 0 });
  assert.deepEqual(monthCount(null, 'services_count'), { known: false, last: 0 });
});

test('«Clienti serviti» è il conto del mese che manda il server, non la lunghezza dell’elenco accanto (11-15)', () => {
  const month = (m, extra) => ({ month: m, revenue: '0', sales_count: 0, services_revenue: '0', products_revenue: '0', services_count: 0, ...extra });
  const tiles = (perf) => {
    globalThis.__dash = { t: (it) => it, lang: 'it', allLocations: [], fireToast: () => {} };
    const m = mount(PerformancePanel, { perf, operatorId: 8, color: '#1A237E', hourlyCost: null, rev: String, t: (it) => it, lang: 'it' });
    const cards = findAll(m.tree, (el) => el.props?.className === 'dk-card').map(textOf);
    m.unmount();
    return cards.filter((text) => text.startsWith('Clienti serviti'));
  };
  assert.deepEqual(tiles([month('2026-11', { clients_count: 31 }), month('2026-12', { clients_count: 12 })]), ['Clienti serviti (mese)12']);
  assert.deepEqual(tiles([month('2026-12')]), [], 'un server di prima non lo manda');
});

test('rilievo 38: la sede si chiede solo con più sedi e una sede scelta', () => {
  const two = [{ id: 1 }, { id: 2 }];
  assert.deepEqual(performanceParams(two, 2), { months: 6, location_id: 2 });
  assert.deepEqual(performanceParams(two, null), { months: 6 });
  assert.deepEqual(performanceParams([{ id: 1 }], 1), { months: 6 });
  assert.deepEqual(performanceParams(undefined, 1), { months: 6 });
});
