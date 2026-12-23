// I conti a parole: «1 cliente» e non «1 clienti» (revisione del 22/12/2026,
// notato lavorando sulle schermate). E i decimali con il segno di chi legge:
// «47,6%» in italiano, «47.6%» in inglese.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { versionNotice } from '../src/sections/impostazioni/consentDocs.js';
import { buildAllKpis } from '../src/sections/insight/kpiDefs.js';
import { counted } from '../src/ui/counted.js';
import { loadComponent, mount, textOf } from './grid-harness.mjs';

const it = (a) => a;
const en = (a, b) => b;

test('uno è al singolare, zero e tutti gli altri al plurale', () => {
  const say = (n, t) => counted(n, t, ['cliente', 'client'], ['clienti', 'clients']);
  assert.deepEqual([0, 1, 2, 21].map((n) => say(n, it)), ['0 clienti', '1 cliente', '2 clienti', '21 clienti']);
  assert.deepEqual([0, 1, 2].map((n) => say(n, en)), ['0 clients', '1 client', '2 clients']);
  assert.equal(say('…', it), '… clienti'); // il conto non è ancora arrivato
});

test('un modulo firmato una volta, un prodotto sotto scorta', async () => {
  assert.match(versionNotice({ version: 2, signatures_count: 1 }, it), /^Già firmato 1 volta: .*versione 3/);
  assert.match(versionNotice({ version: 2, signatures_count: 4 }, en), /^Already signed 4 times: .*version 3/);

  const { default: LowStockBanner } = await loadComponent('apps/dashboard/src/sections/magazzino/LowStockBanner.jsx');
  const read = (names) => {
    const m = mount(LowStockBanner, { low: names.map((name, id) => ({ id, name })), onShow: () => {}, onReorder: () => {}, t: it });
    try { return textOf(m.tree); } finally { m.unmount(); }
  };
  assert.match(read(['Base coat']), /^1 prodotto sotto la scorta minima/);
  assert.match(read(['Base coat', 'Olio']), /^2 prodotti sotto la scorta minima/);
});

test('i decimali di Performance, Analisi e allegati con la virgola in italiano, col punto in inglese', async () => {
  const perf = [{ month: '2026-11', revenue: '0', occupancy_pct: 40 }, { month: '2026-12', revenue: '0', occupancy_pct: 47.6 }];
  const { default: PerformancePanel } = await loadComponent('apps/dashboard/src/sections/staff/PerformancePanel.jsx', { expand: ['PerformanceBody'] });
  const { NewVsReturning } = await loadComponent('apps/dashboard/src/sections/insight/Charts.jsx');
  const { AttachmentGrid } = await loadComponent('apps/dashboard/src/sections/clienti/NoteBits.jsx');
  const read = (Comp, props, lang) => {
    const t = lang === 'en' ? en : it;
    globalThis.__dash = { t, lang, allLocations: [], fireToast: () => {} };
    const m = mount(Comp, { ...props, t, lang });
    try { return textOf(m.tree); } finally { m.unmount(); }
  };
  const panel = { perf, operatorId: 8, color: '#1A237E', hourlyCost: null, rev: String };
  assert.match(read(PerformancePanel, panel, 'it'), /Occupazione mese47,6%.*40%.*47,6%/);
  assert.match(read(PerformancePanel, panel, 'en'), /Month occupancy47\.6%/);

  const kpis = { new_clients: 3, returning_clients: 7, avg_frequency: 1.14 };
  assert.match(read(NewVsReturning, { cur: kpis }, 'it'), /1,1 visite/);
  assert.match(read(NewVsReturning, { cur: { ...kpis, avg_frequency: 2 } }, 'en'), /2\.0 visits/);
  assert.equal(buildAllKpis(kpis, null, it, 'it', String).avg_frequency.value, '1,1 visite/cliente');

  const photo = [{ id: 1, name: 'scheda.pdf', content_type: 'application/pdf', url: '/a', size: 1.5 * 1024 * 1024 }];
  assert.match(read(AttachmentGrid, { attachments: photo }, 'it'), /scheda\.pdf1,5 MB/);
  assert.match(read(AttachmentGrid, { attachments: photo }, 'en'), /scheda\.pdf1\.5 MB/);
});
