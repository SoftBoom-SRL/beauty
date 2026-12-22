// Negozio online (sections/negozio/lib.js): azioni per stato dell'ordine, prodotti
// che si possono mettere in vetrina, il segno del Magazzino, importi in centesimi.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  cancelReasonLabel, linesSummary, listingCandidates, listingProblem, onlinePriceBody, orderActions, orderBadge,
  orderFilters, orderStatusMeta, partlyRefunded, refundDetail, refundLeft, settingsBody, showcaseBadge,
} from '../src/sections/negozio/lib.js';
import { needsShopState, shopNavVisible } from '../src/app/shopNav.js';

const t = (it) => it;
const keys = (order) => orderActions(order, t).map((a) => a.key);

test('azioni: un ritiro pagato diventa pronto e poi ritirato, mai spedito', () => {
  assert.deepEqual(keys({ status: 'paid', fulfilment: 'pickup' }), ['ready', 'completed', 'refund']);
  assert.deepEqual(keys({ status: 'ready', fulfilment: 'pickup' }), ['completed', 'refund']);
  const [, done] = orderActions({ status: 'paid', fulfilment: 'pickup' }, t);
  assert.equal(done.label, 'Ritirato');
});

test('azioni: una spedizione si spedisce col tracciamento, poi si consegna', () => {
  assert.deepEqual(keys({ status: 'paid', fulfilment: 'shipping' }), ['ready', 'shipped', 'completed', 'refund']);
  assert.deepEqual(keys({ status: 'shipped', fulfilment: 'shipping' }), ['completed', 'refund']);
  const shipped = orderActions({ status: 'ready', fulfilment: 'shipping' }, t).find((a) => a.key === 'shipped');
  assert.equal(shipped.tracking, true);
  assert.equal(shipped.status, 'shipped');
});

test('azioni: il non pagato si annulla, il pagato si rimborsa e solo il titolare', () => {
  assert.deepEqual(keys({ status: 'pending_payment', fulfilment: 'pickup' }), ['cancel']);
  const refund = orderActions({ status: 'completed', fulfilment: 'pickup' }, t).find((a) => a.key === 'refund');
  assert.equal(refund.ownerOnly, true);
  assert.equal(refund.label, 'Annulla e rimborsa');
  assert.deepEqual(keys({ status: 'refunded' }), []);
  assert.deepEqual(keys({ status: 'cancelled' }), []);
  // pagato su un ordine annullato o esaurito e non ancora restituito
  assert.deepEqual(orderActions({ status: 'cancelled', refund_due: true }, t).map((a) => a.label), ['Rimborsa']);
  assert.deepEqual(orderActions(null, t), []);
});

test('stati, motivi e filtri hanno sempre un testo', () => {
  for (const s of ['pending_payment', 'paid', 'ready', 'shipped', 'completed', 'cancelled', 'refunded', 'boh']) {
    const meta = orderStatusMeta(s, t);
    assert.ok(meta.label && meta.color.startsWith('var(') && meta.tint.startsWith('var('), s);
  }
  // «rimborsato» lo dice lo stato: il rimborso può anche non essere riuscito
  assert.equal(cancelReasonLabel('out_of_stock', t), 'Prodotto esaurito al momento del pagamento');
  assert.equal(cancelReasonLabel('stripe', t), 'Rimborso fatto dalla dashboard di Stripe');
  assert.equal(cancelReasonLabel('replaced', t), 'Sostituito da un nuovo ordine della cliente');
  assert.equal(cancelReasonLabel('stripe_disconnected', t), 'Stripe scollegato prima del pagamento');
  assert.equal(cancelReasonLabel('', t), '');
  assert.deepEqual(orderFilters(t).map(([k]) => k), ['open', 'pending', 'done', 'closed', '']);
});

test('conferma del rimborso: dice che cosa cambia in cassa, che dipende dal giorno del pagamento', () => {
  // 02-16 della revisione del 22/12/2026: annunciava sempre l'annullo della vendita.
  const order = { status: 'paid', sale_id: 7, refund_due: false };
  assert.match(refundDetail(order, true, t), /la vendita si annulla in cassa/);
  assert.match(refundDetail(order, false, t), /esce dalla cassa di oggi/);
  assert.doesNotMatch(refundDetail(order, false, t), /annulla/);
  // già annullato, o senza una vendita registrata: tornano solo i soldi
  for (const only of [{ ...order, status: 'cancelled', refund_due: true }, { ...order, sale_id: null }]) {
    for (const today of [true, false]) assert.match(refundDetail(only, today, t), /non cambia niente/);
  }
});

test('rimborso parziale fatto da Stripe: si rimborsa solo quello che resta', () => {
  const order = { status: 'paid', total: '37.00', refunded_amount: '10.10' };
  assert.equal(refundLeft(order), '26.90');
  assert.equal(partlyRefunded(order), true);
  // niente di restituito, tutto restituito, o un server di prima che non manda il campo
  assert.equal(refundLeft({ total: '37.00' }), '37.00');
  assert.equal(partlyRefunded({ total: '37.00' }), false);
  assert.equal(partlyRefunded({ total: '37.00', refunded_amount: '0.00' }), false);
  assert.equal(partlyRefunded({ total: '37.00', refunded_amount: '37.00' }), false);
});

test('in attesa col link già scaduto: si legge «non pagato»', () => {
  assert.equal(orderBadge({ status: 'pending_payment', checkout_url: 'https://x' }, t).label, 'In attesa di pagamento');
  assert.equal(orderBadge({ status: 'pending_payment', checkout_url: '' }, t).label, 'Non pagato · link scaduto');
  assert.equal(orderBadge({ status: 'paid' }, t).label, 'Pagato · da preparare');
});

test('riepilogo delle righe', () => {
  assert.equal(linesSummary([{ name: 'Shampoo', qty: 2 }, { name: 'Maschera', qty: 1 }]), 'Shampoo ×2, Maschera');
  assert.equal(linesSummary(null), '');
});

test('vetrina: solo prodotti attivi, non a uso interno, non già in vetrina, per nome', () => {
  const products = [
    { id: 1, name: 'Shampoo', brand: 'Davines', usage: 'retail', active: true },
    { id: 2, name: 'Tinta', usage: 'internal', active: true },
    { id: 3, name: 'Balsamo', usage: 'mixed', active: true, sku: 'BX-1' },
    { id: 4, name: 'Vecchio', usage: 'retail', active: false },
    { id: 5, name: 'Maschera', usage: 'retail', active: true },
  ];
  const listings = [{ product_id: 5 }];
  assert.deepEqual(listingCandidates(products, listings).map((p) => p.id), [3, 1]);
  assert.deepEqual(listingCandidates(products, listings, 'davi').map((p) => p.id), [1]);
  assert.deepEqual(listingCandidates(products, listings, 'bx-').map((p) => p.id), [3]);
  assert.deepEqual(listingCandidates(null, null), []);
});

test('Magazzino: il segno «in vetrina» solo sui prodotti in vetrina, spento col negozio spento', () => {
  assert.equal(showcaseBadge(1, null, t), null);
  assert.equal(showcaseBadge(1, { enabled: true, product_ids: [2] }, t), null);
  assert.deepEqual(showcaseBadge(2, { enabled: true, product_ids: [2] }, t), { label: 'In vetrina online', muted: false, title: '' });
  assert.equal(showcaseBadge(2, { enabled: false, product_ids: [2] }, t).muted, true);
});

test('impostazioni: importi in centesimi con due decimali, soglia vuota = mai gratuita', () => {
  const body = settingsBody({
    pickup_enabled: true, shipping_enabled: true, shipping_cost: '6,9', free_shipping_over: '',
    terms_it: '  Resi 14 giorni ', terms_en: '', notify_email: ' a@b.it ',
  });
  assert.deepEqual(body, {
    pickup_enabled: true, shipping_enabled: true, shipping_cost: '6.90', free_shipping_over: null,
    terms_it: 'Resi 14 giorni', terms_en: '', notify_email: 'a@b.it',
  });
  assert.equal(settingsBody({ shipping_cost: 0.1 + 0.2, free_shipping_over: '' }).shipping_cost, '0.30');
  assert.equal(settingsBody({ shipping_cost: '', free_shipping_over: '49,9' }).free_shipping_over, '49.90');
  // col punto delle migliaia: mille euro, non uno (10-11 della revisione del 22/12/2026)
  assert.equal(settingsBody({ shipping_cost: '', free_shipping_over: '1.000' }).free_shipping_over, '1000.00');
  // nessun campo «enabled»: l'interruttore ha la sua chiamata
  assert.ok(!('enabled' in body));
});

test('vetrina: un prodotto che le clienti non vedono dice perché', () => {
  // 02-14 della revisione del 22/12/2026: senza prezzo compariva a € 0,00 e non si poteva ordinare.
  const listing = { product_active: true, usage: 'retail', price: '18.50' };
  assert.equal(listingProblem(listing, t), '');
  assert.equal(listingProblem({ ...listing, price: '0.00' }, t), 'senza prezzo: le clienti non lo vedono');
  assert.equal(listingProblem({ ...listing, usage: 'internal' }, t), 'non vendibile in magazzino');
  assert.equal(listingProblem({ ...listing, product_active: false, price: '0.00' }, t), 'non vendibile in magazzino');
});

test('prezzo online: vuoto = prezzo del magazzino, zero o testo = non valido', () => {
  assert.equal(onlinePriceBody(''), null);
  assert.equal(onlinePriceBody('  '), null);
  assert.equal(onlinePriceBody('16,9'), '16.90');
  assert.equal(onlinePriceBody('1.250,00'), '1250.00');
  assert.equal(onlinePriceBody('0'), undefined);
  assert.equal(onlinePriceBody('abc'), undefined);
});

test('la voce «Negozio online»: al titolare sempre, alla cassa solo a negozio acceso', () => {
  // Compariva a ogni receptionist dal giorno dell'aggiornamento, anche con il
  // negozio mai acceso: «Il negozio online è spento».
  assert.equal(shopNavVisible({ isOwner: true, canSell: true, shopEnabled: null }), true);
  assert.equal(shopNavVisible({ isOwner: false, canSell: true, shopEnabled: null }), false);  // non si sa ancora
  assert.equal(shopNavVisible({ isOwner: false, canSell: true, shopEnabled: false }), false);
  assert.equal(shopNavVisible({ isOwner: false, canSell: true, shopEnabled: true }), true);
  assert.equal(shopNavVisible({ isOwner: false, canSell: false, shopEnabled: true }), false);
  // si chiede al server solo per chi ha la cassa e non è il titolare
  assert.equal(needsShopState({ isOwner: true, canSell: true }), false);
  assert.equal(needsShopState({ isOwner: false, canSell: false }), false);
  assert.equal(needsShopState({ isOwner: false, canSell: true }), true);
});
