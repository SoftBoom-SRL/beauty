// Linguetta «Performance» della scheda operatrice: servizi svolti e sede
// (rilievi 6 e 10).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { servicesStats } from '../src/sections/staff/performance.js';

test('servizi svolti del mese in corso; un server di prima non li manda e il riquadro non c\'è', () => {
  const perf = [
    { month: '2026-11', sales_count: 10, services_count: 14 },
    { month: '2026-12', sales_count: 3, services_count: 7 },
  ];
  assert.deepEqual(servicesStats(perf), { known: true, last: 7 });
  assert.deepEqual(servicesStats([{ month: '2026-12', sales_count: 3 }]), { known: false, last: 0 });
  assert.deepEqual(servicesStats(null), { known: false, last: 0 });
});
