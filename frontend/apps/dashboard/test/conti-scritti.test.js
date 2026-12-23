// I conti a parole: «1 cliente» e non «1 clienti» (revisione del 22/12/2026,
// notato lavorando sulle schermate).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { versionNotice } from '../src/sections/impostazioni/consentDocs.js';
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
