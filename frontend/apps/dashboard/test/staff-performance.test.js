// Linguetta «Performance» della scheda operatrice: servizi svolti e sede
// (rilievi 6, 10 e 38).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { performanceParams, servicesStats } from '../src/sections/staff/performance.js';

test('servizi svolti del mese in corso; un server di prima non li manda e il riquadro non c\'è', () => {
  const perf = [
    { month: '2026-11', sales_count: 10, services_count: 14 },
    { month: '2026-12', sales_count: 3, services_count: 7 },
  ];
  assert.deepEqual(servicesStats(perf), { known: true, last: 7 });
  assert.deepEqual(servicesStats([{ month: '2026-12', sales_count: 3 }]), { known: false, last: 0 });
  assert.deepEqual(servicesStats(null), { known: false, last: 0 });
});

test('rilievo 38: la sede si chiede solo con più sedi e una sede scelta', () => {
  const two = [{ id: 1 }, { id: 2 }];
  assert.deepEqual(performanceParams(two, 2), { months: 6, location_id: 2 });
  assert.deepEqual(performanceParams(two, null), { months: 6 });
  assert.deepEqual(performanceParams([{ id: 1 }], 1), { months: 6 });
  assert.deepEqual(performanceParams(undefined, 1), { months: 6 });
});
