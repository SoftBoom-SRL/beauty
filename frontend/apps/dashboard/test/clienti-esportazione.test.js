// Esportazione dei contatti: la logica pura di sections/clienti/exportCsv.js.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { clientsToCsv, fetchAllClients } from '../src/sections/clienti/exportCsv.js';
import { buildRows, detectDelimiter, guessMapping, parseCsvLines } from '../src/sections/clienti/importCsv.js';

/** Il file com'è, riletto dall'import: intestazione riconosciuta da sola. */
const reimport = (csv) => {
  const [head, ...rows] = parseCsvLines(csv, detectDelimiter(csv)).map((r) => r.cells);
  return buildRows(rows, guessMapping(head, rows), { today: '2026-12-22' });
};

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

test('il file esportato si reimporta com’è: il compleanno senza anno e i testi protetti tornano gli stessi (07-10, 11-14 della revisione del 22/12/2026)', () => {
  const csv = clientsToCsv([
    C({ birthday: '--03-15', origin: '@anna.nails' }),
    C({ first_name: 'Giada', phone: '+393331112223', birthday: '--02-29' }),
    C({ first_name: 'Sofia', phone: '+393331112224' }),
  ]);
  const cells = parseCsvLines(csv, ';').map((r) => r.cells);
  assert.deepEqual(cells.slice(1).map((r) => r[5]), ['15 marzo', '29 febbraio', '1990-05-04']);
  const rows = reimport(csv);
  assert.deepEqual(rows.map((r) => r.birthday), ['--03-15', '--02-29', '1990-05-04']);
  assert.equal(rows[0].origin, '@anna.nails');
  assert.deepEqual(rows.flatMap((r) => r._warn), []);
});

test('i file già scaricati, con il compleanno protetto dall’apostrofo, si leggono ancora', () => {
  const [r] = reimport("Nome;Cognome;Telefono;Data di nascita\r\nAnna;Neri;+393331112222;'--03-15\r\n");
  assert.equal(r.birthday, '--03-15');
  assert.deepEqual(r._warn, []);
});

test('fetchAllClients scorre tutte le pagine', async () => {
  const all = Array.from({ length: 230 }, (_, i) => ({ id: i }));
  const calls = [];
  const got = await fetchAllClients(async ({ limit, offset }) => { calls.push(offset); return { items: all.slice(offset, offset + limit), count: all.length }; });
  assert.equal(got.length, 230);
  assert.deepEqual(calls, [0, 100, 200]);
});
