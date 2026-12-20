// Lista nera e «Nuove» nella sezione Clienti: i parametri dell'elenco ci sono
// solo quando il filtro è scelto (gli altri filtri chiedono quello di sempre),
// e la riga «in lista nera dal…» della scheda.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { blacklistSince, markParams } from '../src/sections/clienti/helpers.js';

const t = (it) => it;

test('i filtri «Nuove» e «Lista nera» aggiungono il loro parametro, gli altri niente', () => {
  assert.deepEqual(markParams('__new'), { is_new: true });
  assert.deepEqual(markParams('__blacklist'), { blacklisted: true });
  for (const seg of ['all', '__active', '__birthday', '__archived', 3]) assert.deepEqual(markParams(seg), {});
});

test('da quando è in lista nera', () => {
  const fmt = (d) => d.slice(0, 10);
  assert.equal(blacklistSince({ blacklisted_at: '2026-11-02T10:00:00Z' }, t, fmt), 'In lista nera dal 2026-11-02');
  assert.equal(blacklistSince({ blacklisted_at: null }, t, fmt), '');
  assert.equal(blacklistSince(null, t, fmt), '');
});
