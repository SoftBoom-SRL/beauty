// Esportazione dei contatti: la logica pura di sections/clienti/exportCsv.js.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { clientsToCsv, fetchAllClients } from '../src/sections/clienti/exportCsv.js';
import { parseCsvLines, detectDelimiter } from '../src/sections/clienti/importCsv.js';

const C = (o) => ({ first_name: 'Anna', last_name: 'Neri', phone: '+393331112222', email: '', gender: 'female', birthday: '1990-05-04', origin: '', lang: 'it', categories: [], since: null, ...o });

test('il CSV ha intestazione, accenti e il telefono col + intatto', () => {
  const csv = clientsToCsv([C({ first_name: 'Zoë', categories: [{ name: 'VIP' }, { name: 'Sposa' }] })]);
  assert.ok(csv.startsWith('﻿Nome;Cognome;Telefono'));
  const rows = parseCsvLines(csv, detectDelimiter(csv));
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[1].cells.slice(0, 3), ['Zoë', 'Neri', '+393331112222']);
  assert.equal(rows[1].cells[8], 'VIP, Sposa');
});

test('virgolette e punti e virgola nei valori non rompono le colonne; le formule sono neutralizzate', () => {
  const csv = clientsToCsv([C({ first_name: 'Maria; "Mia"', origin: '=HYPERLINK("x")' })]);
  const row = parseCsvLines(csv, ';')[1].cells;
  assert.equal(row[0], 'Maria; "Mia"');
  assert.equal(row[6], `'=HYPERLINK("x")`);
  assert.equal(row.length, 10);
});

test('fetchAllClients scorre tutte le pagine', async () => {
  const all = Array.from({ length: 230 }, (_, i) => ({ id: i }));
  const calls = [];
  const got = await fetchAllClients(async ({ limit, offset }) => { calls.push(offset); return { items: all.slice(offset, offset + limit), count: all.length }; });
  assert.equal(got.length, 230);
  assert.deepEqual(calls, [0, 100, 200]);
});
