// Riepilogo di cassa a destra dell'agenda (GET /api/sales/today-summary, C23).
// Caccia ai bug del 22/09/2026: 05-16 («Incassato oggi» solo con gift card).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { cashUpLines } from '../src/sections/agenda/modals/rules.js';

const summary = (extra = {}) => ({
  total: '150.00', count: 3, checkout_total: '120.00', pos_total: '30.00',
  gift_card_sold: '0.00', gift_card_redeemed: '0.00', deposit_used: '0.00',
  deposit_cashed: '0.00', deposit_refunded: '0.00', cash_in: '150.00',
  ...extra,
});

test('senza differenze fra venduto e incassato non si aggiunge niente', () => {
  assert.equal(cashUpLines(summary()).show, false);
});

test('una caparra detratta oggi (versata prima) fa comparire «Incassato oggi»', () => {
  const r = cashUpLines(summary({ deposit_used: '30.00', cash_in: '120.00' }));
  assert.equal(r.show, true);
  assert.equal(r.cashIn, 120);
  assert.deepEqual(r.parts, [{ key: 'deposit_used', amount: 30 }]);
});

test('con il solo incasso di una caparra (venduto zero) si vede lo stesso', () => {
  const r = cashUpLines(summary({ total: '0.00', checkout_total: '0.00', pos_total: '0.00', count: 0, deposit_cashed: '30.00', cash_in: '30.00' }));
  assert.equal(r.show, true);
  assert.deepEqual(r.parts, [{ key: 'deposit_cashed', amount: 30 }]);
});

test('cash_in è già al netto delle caparre restituite: non si sottrae di nuovo', () => {
  const r = cashUpLines(summary({ deposit_refunded: '20.00', cash_in: '130.00', gift_card_redeemed: '0' }));
  assert.equal(r.cashIn, 130);
  assert.deepEqual(r.parts.map((p) => p.key), ['deposit_refunded']);
});

test('gift card usate come prima, e server senza deposit_refunded', () => {
  const s = summary({ gift_card_redeemed: '45.00', cash_in: '105.00' });
  delete s.deposit_refunded;
  const r = cashUpLines(s);
  assert.equal(r.show, true);
  assert.deepEqual(r.parts, [{ key: 'gift_card_redeemed', amount: 45 }]);
  assert.equal(cashUpLines(null), null);
});

test('confronto in centesimi: stringhe decimali diverse ma uguali non contano', () => {
  assert.equal(cashUpLines(summary({ total: '0.30', cash_in: '0.3' })).show, false);
});

test('conti da saldare: la parte lasciata aperta e i saldi di altri giorni fanno la differenza', () => {
  // venduto 150, 60 lasciati da saldare, 25 saldati oggi di un conto di ieri
  const r = cashUpLines(summary({ due_left: '60.00', settled: '25.00', cash_in: '115.00' }));
  assert.equal(r.show, true);
  assert.equal(r.cashIn, 115);
  assert.deepEqual(r.parts, [{ key: 'due_left', amount: 60 }, { key: 'settled', amount: 25 }]);
  // un server senza le due voci: niente di nuovo
  assert.deepEqual(cashUpLines(summary({ deposit_used: '30.00', cash_in: '120.00' })).parts.map((p) => p.key), ['deposit_used']);
});

test('un abbuono di oggi (52,50 pagati 50) compare fra le voci dell’incassato', () => {
  const r = cashUpLines(summary({ written_off: '2.50', cash_in: '147.50' }));
  assert.equal(r.show, true);
  assert.deepEqual(r.parts, [{ key: 'written_off', amount: 2.5 }]);
});

test('i movimenti di cassa del titolare spiegano la differenza, anche quando sono uscite', () => {
  const entrata = cashUpLines(summary({ adjustments: '20.00', cash_in: '170.00' }));
  assert.equal(entrata.show, true);
  assert.deepEqual(entrata.parts, [{ key: 'adjustments', amount: 20 }]);
  const uscita = cashUpLines(summary({ adjustments: '-15.50', cash_in: '134.50' }));
  assert.deepEqual(uscita.parts, [{ key: 'adjustments', amount: -15.5 }]);
  // senza movimenti (o con un server di prima, che non manda il campo) niente voce
  assert.deepEqual(cashUpLines(summary({ adjustments: '0.00' })).parts, []);
  assert.deepEqual(cashUpLines(summary()).parts, []);
});

test('rimborso di un ordine online di un altro giorno: «rimborsi» spiega la differenza (rilievo 28)', () => {
  const r = cashUpLines(summary({ total: '0.00', checkout_total: '0.00', pos_total: '0.00', count: 0, sale_refunded: '37.00', cash_in: '-37.00' }));
  assert.equal(r.show, true);
  assert.equal(r.cashIn, -37);
  assert.deepEqual(r.parts, [{ key: 'sale_refunded', amount: 37 }]);
});
