// Banco: la giacenza mostrata e controllata. Con le giacenze per sede accese la
// vendita scarica dalla sua sede, e il banco mostrava il totale del salone: si
// incassava e la vendita si fermava solo alla conferma (422 «Giacenza
// insufficiente a Mare»). Spente, è il banco di sempre.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  overStock, qtyInLines, saleStock, saleStockLocation, visitStock, visitStockLocation,
} from '../src/sections/pos/stock.js';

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

// Check-out di una visita: la vendita ha la sede della visita e scarica da lì.
// Il check-out non mostrava né controllava la giacenza: il terzo shampoo con due
// soli pezzi a Mare passava e il 422 arrivava solo alla conferma.
const SIERO = {
  id: 9, stock_qty: '6.00', stock_state: 'ok', min_threshold: '1.00',
  stock_levels: [
    { location_id: 1, location_name: 'Centro', qty: '4.00', min_threshold: null, stock_state: 'ok' },
    { location_id: 2, location_name: 'Mare', qty: '2.00', min_threshold: null, stock_state: 'warning' },
  ],
};
const productLine = (id, extra = {}) => ({ key: 'pl' + Math.random(), line_type: 'product', product_id: id, qty: 1, is_gift: false, ...extra });

test('check-out, giacenze per sede spente: nessuna sede, nessuna cifra, nessun controllo', () => {
  assert.equal(visitStockLocation(null, { location_id: 2 }, [CENTRO, MARE]), null);
  assert.equal(visitStockLocation({ enabled: false, default_location_id: 1 }, { location_id: 2 }, [CENTRO, MARE]), null);
  assert.equal(visitStock(SIERO, null), null);
  // anche con dieci sieri nel conto: il check-out resta quello di sempre
  const many = Array.from({ length: 10 }, () => productLine(9));
  assert.equal(overStock(many, SIERO, visitStock(SIERO, null)), false);
});

test('check-out, accese: la sede della visita, o la predefinita se la visita non ne ha', () => {
  assert.equal(visitStockLocation(ON, { location_id: 2 }, [CENTRO, MARE]), 2);
  assert.equal(visitStockLocation(ON, { location_id: null }, [CENTRO, MARE]), 1);
  assert.deepEqual(visitStock(SIERO, 2), { qty: 2, state: 'warning' });
  assert.deepEqual(visitStock(SHAMPOO, 2), { qty: 0, state: 'low' });
});

test('check-out: una sede che chi incassa non vede non dà cifre inventate', () => {
  // limitata a Mare, visita senza sede: scarica dal Centro, di cui non arrivano le righe
  assert.equal(visitStockLocation(ON, { location_id: null }, [MARE]), null);
  assert.equal(visitStockLocation(ON, { location_id: 2 }, [MARE]), 2);
});

test('check-out a Mare: il terzo siero non entra, il secondo sì; contano tutti i blocchi e gli omaggi', () => {
  const stock = visitStock(SIERO, 2);
  assert.equal(overStock([], SIERO, stock), false);
  const one = [productLine(9, { operator_id: 4 })];
  assert.equal(overStock(one, SIERO, stock), false);
  // due pezzi già nel conto, uno nel blocco di un'altra operatrice e in omaggio
  const two = [...one, productLine(9, { operator_id: 5, is_gift: true })];
  assert.equal(qtyInLines(two, 9), 2);
  assert.equal(overStock(two, SIERO, stock), true);
  // le altre righe non contano
  assert.equal(qtyInLines([...two, productLine(7), { line_type: 'service', service_id: 9, qty: 1 }], 9), 2);
  // al Centro ce ne sono quattro
  assert.equal(overStock(two, SIERO, visitStock(SIERO, 1)), false);
  // a Mare lo shampoo non c'è proprio
  assert.equal(overStock([], SHAMPOO, visitStock(SHAMPOO, 2)), true);
});
