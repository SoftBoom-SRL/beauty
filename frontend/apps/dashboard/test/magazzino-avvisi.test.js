// Magazzino: il riquadro «Sotto scorta» (quali prodotti, i più scoperti prima)
// e i destinatari dell'email degli avvisi (inventory.alerts sul server).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { lowStockList, lowStockNames, parseRecipients, recipientsError } from '../src/sections/magazzino/alerts.js';

const t = (it) => it;

test('sotto scorta: solo i prodotti attivi «low», i più scoperti prima', () => {
  const list = lowStockList([
    { name: 'Lacca', active: true, stock_state: 'low', stock_qty: '2', min_threshold: '3' },
    { name: 'Tinta', active: true, stock_state: 'low', stock_qty: '0', min_threshold: '5' },
    { name: 'Crema', active: true, stock_state: 'warning', stock_qty: '4', min_threshold: '3' },
    { name: 'Vecchio', active: false, stock_state: 'low', stock_qty: '0', min_threshold: '9' },
    { name: 'Balsamo', active: true, stock_state: 'low', stock_qty: '1', min_threshold: '2' },
  ]);
  assert.deepEqual(list.map((p) => p.name), ['Tinta', 'Balsamo', 'Lacca']);
  assert.deepEqual(lowStockList(null), []);
});

test('i nomi nel riquadro: i primi tre, poi quanti restano', () => {
  const p = (name) => ({ name });
  assert.equal(lowStockNames([p('A'), p('B')], t), 'A, B');
  assert.equal(lowStockNames([p('A'), p('B'), p('C'), p('D'), p('E')], t), 'A, B, C e altri 2');
  assert.equal(lowStockNames([], t), '');
});

test('destinatari: separati da virgole o a capo, minuscoli, senza doppioni', () => {
  assert.deepEqual(parseRecipients(' Ordini@Parlour.it, sole@parlour.it;\nordini@parlour.it '), ['ordini@parlour.it', 'sole@parlour.it']);
  assert.deepEqual(parseRecipients(''), []);
  assert.equal(recipientsError(['ordini@parlour.it'], t), '');
  assert.equal(recipientsError(['non-una-mail'], t), 'Indirizzo email non valido: non-una-mail');
  assert.equal(recipientsError(['a@b.it', 'c@b.it', 'd@b.it', 'e@b.it', 'f@b.it', 'g@b.it'], t), 'Al massimo 5 destinatari');
});
