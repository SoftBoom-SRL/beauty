// Banco: la giacenza mostrata e controllata. Con le giacenze per sede accese la
// vendita scarica dalla sua sede, e il banco mostrava il totale del salone: si
// incassava e la vendita si fermava solo alla conferma (422 «Giacenza
// insufficiente a Mare»). Spente, è il banco di sempre.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { saleStock, saleStockLocation } from '../src/sections/pos/stock.js';

const CENTRO = { id: 1, name: 'Centro', is_default: true };
const MARE = { id: 2, name: 'Mare' };
const TWO = { locations: [CENTRO, MARE] };
const ONE = { locations: [CENTRO] };
const ON = { enabled: true, default_location_id: 1 };

const SHAMPOO = {
  id: 7, stock_qty: '5.00', stock_state: 'ok', min_threshold: '1.00',
  stock_levels: [{ location_id: 1, location_name: 'Centro', qty: '5.00', min_threshold: null, stock_state: 'ok' }],
};

test('spente le giacenze per sede: nessuna sede, il totale di sempre', () => {
  assert.equal(saleStockLocation(null, TWO, 2), null);
  assert.equal(saleStockLocation({ enabled: false, default_location_id: 1 }, TWO, 2), null);
  assert.deepEqual(saleStock(SHAMPOO, null), { qty: 5, state: 'ok' });
  assert.deepEqual(saleStock({ id: 8, stock_qty: null }, null), { qty: null, state: undefined });
});

test('accese: la sede della vendita, o la predefinita come sul server', () => {
  assert.equal(saleStockLocation(ON, TWO, 2), 2);
  assert.equal(saleStockLocation(ON, TWO, null), 1);
  // con una sede sola la vendita è senza sede: scarica dalla predefinita
  assert.equal(saleStockLocation(ON, ONE, 1), 1);
});

test('a Mare, con tutta la merce al Centro, lo shampoo non c’è', () => {
  assert.deepEqual(saleStock(SHAMPOO, 2), { qty: 0, state: 'low' });
  assert.deepEqual(saleStock(SHAMPOO, 1), { qty: 5, state: 'ok' });
});
