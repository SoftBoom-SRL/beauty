// Note di vendita: la logica pura di sections/pos/notes.js.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { parseAmount, shiftMonth } from '../src/sections/pos/notes.js';

test('shiftMonth passa da dicembre a gennaio dell\'anno dopo e viceversa', () => {
  assert.equal(shiftMonth('2026-12', 1), '2027-01');
  assert.equal(shiftMonth('2027-01', -1), '2026-12');
  assert.equal(shiftMonth('2026-03', -3), '2025-12');
});

test('parseAmount accetta virgola, punto e migliaia, rifiuta zero e testo', () => {
  assert.equal(parseAmount('20'), '20.00');
  assert.equal(parseAmount('20,5'), '20.50');
  assert.equal(parseAmount('€ 1.250,00'), '1250.00');
  assert.equal(parseAmount('1.250'), '1250.00');
  assert.equal(parseAmount('12.50'), '12.50');
  assert.equal(parseAmount('0'), null);
  assert.equal(parseAmount('abc'), null);
  assert.equal(parseAmount(''), null);
});
