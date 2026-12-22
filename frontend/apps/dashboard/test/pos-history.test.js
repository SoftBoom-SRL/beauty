// Storico vendite: i servizi si leggevano «Servizio #12» e la caparra
// «Servizio #» (caccia del 22/09/2026: 05-17, 14-11, contratto C14); con il
// buono ripartito sulle righe (`coupon_share`) l'importo di riga è al netto.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { dueLocationNames, lineGrossCents, paidLater, saleLineIcon, saleLineLabel, saleRefunds, voidedCards } from '../src/sections/pos/history.js';
import { appendPage } from '../src/ui/appendPage.js';
import { find, loadComponent, mount, textOf, tick } from './grid-harness.mjs';

const t = (it) => it;
const services = [{ id: 12, name_it: 'Piega', name_en: 'Blow-dry' }];
const checkout = { kind: 'checkout', appointment_id: 7 };

test('«Carica altre»: una vendita arrivata nel frattempo non ripete l\'ultima già in elenco', () => {
  // la seconda pagina si chiede dalla posizione 3: con la vendita 9 in cima
  // ricomincia dalla 6, già mostrata
  assert.deepEqual(appendPage([{ id: 8 }, { id: 7 }, { id: 6 }], [{ id: 6 }, { id: 5 }]).map((s) => s.id), [8, 7, 6, 5]);
  assert.deepEqual(appendPage([{ id: 8 }], undefined), [{ id: 8 }]);
});

test('riga servizio: il nome, non «Servizio #12»', () => {
  const line = { line_type: 'service', service_id: 12 };
  assert.equal(saleLineLabel(line, checkout, { services, lang: 'it', t }), 'Piega');
  assert.equal(saleLineLabel(line, checkout, { services, lang: 'en', t }), 'Blow-dry');
  // servizio non più nel listino: vale service_name della risposta (C14)
  assert.equal(saleLineLabel({ ...line, service_id: 99, service_name: 'Colore' }, checkout, { services, t }), 'Colore');
  assert.equal(saleLineLabel({ ...line, service_id: 99 }, checkout, { services, t }), 'Servizio #99');
});

test('riga senza servizio: caparra o addebito del no-show, non «Servizio #»', () => {
  const line = { line_type: 'service', service_id: null, service_name: '' };
  assert.equal(saleLineLabel(line, { kind: 'pos', appointment_id: null, deposit_appointment_id: 7 }, { t }), 'Caparra');
  assert.equal(saleLineLabel(line, { kind: 'pos', appointment_id: null }, { t }), 'Caparra');
  assert.equal(saleLineLabel(line, { kind: 'pos', appointment_id: 7, deposit_appointment_id: null }, { t }), 'Addebito mancata presentazione');
  assert.equal(saleLineLabel(line, checkout, { t }), 'Servizio');
});

test('prodotti e gift card come prima', () => {
  assert.equal(saleLineLabel({ line_type: 'product', product_id: 3, product_name: 'Shampoo' }, checkout, { t }), 'Shampoo');
  assert.equal(saleLineLabel({ line_type: 'gift_card', gift_card_code: 'GC-1' }, checkout, { t }), 'Gift card · GC-1');
});

test('quota Exclusive Card e spedizione di un ordine online: non sono caparre (10-05)', () => {
  // così le dà l'API: vendita «pos» senza visita
  const pos = { kind: 'pos', appointment_id: null, deposit_appointment_id: null };
  const card = { line_type: 'membership', service_id: null, service_name: '' };
  assert.equal(saleLineLabel(card, { ...pos, lines: [card] }, { t }), 'Exclusive Card');
  assert.equal(saleLineIcon('membership'), 'star');
  const shipping = { line_type: 'service', service_id: null, service_name: '' };
  const order = { ...pos, lines: [{ line_type: 'product', product_id: 3, product_name: 'Shampoo' }, shipping] };
  assert.equal(saleLineLabel(shipping, order, { t }), 'Spedizione');
  // la caparra è una vendita di una riga sola
  assert.equal(saleLineLabel(shipping, { ...pos, deposit_appointment_id: 7, lines: [shipping] }, { t }), 'Caparra');
});

test('annullo di un incasso: la conferma nomina le carte che smettono di valere (10-10)', async () => {
  const gift = { line_type: 'gift_card', gift_card_code: 'GC-1' };
  const pack = { line_type: 'package', package_name: 'Mani e piedi' };
  assert.deepEqual(voidedCards({ lines: [{ line_type: 'product' }, { line_type: 'service' }] }, t), []);
  assert.deepEqual(voidedCards({}, t), []);
  assert.match(voidedCards({ lines: [gift] }, t)[0], /^La gift card GC-1 non varrà più/);
  assert.match(voidedCards({ lines: [gift, { ...gift, gift_card_code: 'GC-2' }] }, t)[0], /^Le gift card GC-1, GC-2 non varranno più/);
  assert.match(voidedCards({ lines: [pack, pack] }, t)[0], /^Le sedute prepagate \(Mani e piedi\) non varranno più/);
  assert.match(voidedCards({ lines: [{ line_type: 'membership' }] }, t)[0], /^L’Exclusive Card torna com’era/);

  const { default: VoidSale } = await loadComponent('apps/dashboard/src/sections/pos/VoidSale.jsx');
  const calls = [];
  globalThis.__api = { post: (url) => { calls.push(url); return Promise.resolve({ ok: true }); } };
  const m = mount(VoidSale, { sale: { id: 9, total: '50.00', appointment_id: null, void_blocker: '', lines: [gift] }, onVoided: () => {}, fireToast: () => {}, t, lang: 'it' });
  const press = (label) => find(m.tree, (el) => el.type === 'button' && textOf(el).includes(label)).props.onClick();
  press('Annulla incasso');
  m.render();
  assert.match(textOf(m.tree), /sparisce da storico.*La gift card GC-1 non varrà più/);
  assert.deepEqual(calls, []);
  press('Sì, annulla');
  await tick();
  assert.deepEqual(calls, ['/api/sales/9/void']);
});

test('importo di riga prima del buono, con o senza coupon_share', () => {
  assert.equal(lineGrossCents({ amount: '36.00', coupon_share: '4.00' }), 4000);
  assert.equal(lineGrossCents({ amount: '40.00' }), 4000);   // risposta senza il campo: amount è già il lordo
});

test('riga pacchetto: «Pacchetto · nome»', () => {
  assert.equal(saleLineLabel({ line_type: 'package', package_id: 9, package_name: 'Mani e piedi' }, checkout, { t }), 'Pacchetto · Mani e piedi');
  assert.equal(saleLineLabel({ line_type: 'package', package_id: 9, package_name: '' }, checkout, { t }), 'Pacchetto');
});

test('un pagamento arrivato un altro giorno è un saldo (giorni del salone, non UTC)', () => {
  const sale = { created_at: '2026-10-14T18:00:00+02:00' };
  assert.equal(paidLater({ created_at: '2026-10-14T18:00:00+02:00' }, sale), false);
  assert.equal(paidLater({ created_at: '2026-10-15T09:30:00+02:00' }, sale), true);
  // le 23:30 di Roma sono già il giorno dopo in UTC, ma è lo stesso giorno di cassa
  assert.equal(paidLater({ created_at: '2026-10-14T21:30:00Z' }, sale), false);
  // pagamenti di prima, senza data: non si dice niente
  assert.equal(paidLater({}, sale), false);
});

test('i rimborsi di un altro giorno: quelli del dettaglio, [] senza', () => {
  const refund = { id: 3, sale_id: 12, amount: '37.00', method: 'card', reason: 'Ordine annullato', created_at: '2026-12-13T10:00:00+01:00' };
  assert.deepEqual(saleRefunds({ id: 12, refunds: [refund] }), [refund]);
  assert.deepEqual(saleRefunds({ id: 12, refunds: [] }), []);
  // un server di prima, senza il campo
  assert.deepEqual(saleRefunds({ id: 12 }), []);
  assert.deepEqual(saleRefunds(null), []);
});

test('conti da saldare in un\'altra sede: i nomi, una volta sola, anche di una sede chiusa (03-05)', () => {
  const salon = { locations: [{ id: 1, name: 'Prati' }, { id: 2, name: 'Africano' }], closed_locations: [{ id: 3, name: 'Mare' }] };
  const dues = [{ id: 10, location_id: 2 }, { id: 11, location_id: 1 }, { id: 12, location_id: 2 }, { id: 13, location_id: 3 }, { id: 14, location_id: null }];
  assert.deepEqual(dueLocationNames(dues, salon, 1), ['Africano', 'Mare']);
  assert.deepEqual(dueLocationNames(dues.slice(1, 2), salon, 1), []);
  // una sede sola: la vendita non ha sede, e non si dice niente
  assert.deepEqual(dueLocationNames([{ id: 14, location_id: null }], { locations: [{ id: 1, name: 'Prati' }] }, undefined), []);
  assert.deepEqual(dueLocationNames(undefined, null, undefined), []);
});
