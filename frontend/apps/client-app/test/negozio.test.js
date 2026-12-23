// Negozio online nella web app: il carrello e i totali in centesimi interi come
// li calcola il server (lib/shop.js), e la voce «Negozio» della Home che c'è
// SOLO col negozio aperto — con il negozio chiuso (404) l'app è quella di prima.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  EMPTY_CART, addToCart, cartCount, cartLines, cartTotals, cents, checkoutBody, defaultFulfilment,
  fitCart, orderStatusLabel, parseCart, productText, qtyInCart, setLineQty, shippingCentsFor, shippingMissing,
} from '../src/lib/shop.js';
import { fail, fakeCtx, loadScreen, pending, reply, tap, text } from './fake-app.mjs';
import { button, findAll, mount } from './load.mjs';

const t = (it) => it;
const SHAMPOO = { id: 1, title_it: 'Shampoo', title_en: '', price: '18.50', max_qty: 3, in_stock: true };
const MASK = { id: 2, title_it: 'Maschera', title_en: 'Mask', price: '22.45', max_qty: 1, in_stock: true };
const SHOP = { pickup_enabled: true, shipping_enabled: true, shipping_cost: '6.90', free_shipping_over: '50.00' };

test('carrello: aggiunge fino alla disponibilità, la riga resta al suo posto, a zero sparisce', () => {
  let cart = EMPTY_CART;
  cart = addToCart(cart, 1, 1, 3);
  cart = addToCart(cart, 2, 1, 1);
  cart = addToCart(cart, 1, 5, 3);   // oltre la disponibilità: si ferma a 3
  assert.deepEqual(cart, { lines: [{ listing_id: 1, qty: 3 }, { listing_id: 2, qty: 1 }] });
  assert.equal(cartCount(cart), 4);
  assert.equal(qtyInCart(cart, 2), 1);
  assert.deepEqual(setLineQty(cart, 1, 2).lines.map((l) => l.listing_id), [1, 2]);
  assert.deepEqual(setLineQty(cart, 1, 0), { lines: [{ listing_id: 2, qty: 1 }] });
  assert.equal(cartCount(EMPTY_CART), 0);
});

test('carrello salvato: si rilegge solo quello che ha senso', () => {
  assert.deepEqual(parseCart(null), { lines: [] });
  assert.deepEqual(parseCart({ lines: [{ listing_id: 1, qty: 2 }, { listing_id: 1, qty: 1 }, { listing_id: 'x', qty: 1 }, { listing_id: 3, qty: 0 }] }),
    { lines: [{ listing_id: 1, qty: 3 }] });
});

test('totali in centesimi: niente virgola mobile, spedizione come il server', () => {
  const cart = { lines: [{ listing_id: 1, qty: 2 }, { listing_id: 2, qty: 1 }] };
  assert.equal(cents('22.45'), 2245);
  // 2 × 18,50 + 22,45 = 59,45: sopra la soglia dei 50 → spedizione gratuita
  assert.deepEqual(cartTotals(cart, [SHAMPOO, MASK], SHOP, 'shipping'),
    { subtotalCents: 5945, shippingCents: 0, totalCents: 5945, count: 3 });
  const small = { lines: [{ listing_id: 1, qty: 1 }] };
  assert.deepEqual(cartTotals(small, [SHAMPOO], SHOP, 'shipping'),
    { subtotalCents: 1850, shippingCents: 690, totalCents: 2540, count: 1 });
  assert.equal(cartTotals(small, [SHAMPOO], SHOP, 'pickup').shippingCents, 0);
  // soglia vuota = mai gratuita
  assert.equal(shippingCentsFor({ ...SHOP, free_shipping_over: null }, 'shipping', 99999), 690);
  // 0,10 + 0,20 in euro farebbe 0,30000000000000004: in centesimi fa 30
  assert.equal(cartTotals({ lines: [{ listing_id: 9, qty: 1 }, { listing_id: 8, qty: 1 }] },
    [{ id: 9, price: '0.10', max_qty: 5 }, { id: 8, price: '0.20', max_qty: 5 }], null, 'pickup').totalCents, 30);
});

test('righe sparite o esaurite: si segnalano e si sistemano', () => {
  const cart = { lines: [{ listing_id: 1, qty: 5 }, { listing_id: 7, qty: 1 }, { listing_id: 2, qty: 1 }] };
  const soldOut = { ...MASK, max_qty: 0, in_stock: false };
  const lines = cartLines(cart, [SHAMPOO, soldOut]);
  assert.deepEqual(lines.map((l) => [l.listingId, l.missing, l.short]), [[1, false, true], [7, true, false], [2, false, true]]);
  assert.deepEqual(fitCart(cart, [SHAMPOO, soldOut]), { lines: [{ listing_id: 1, qty: 3 }] });
  // il prodotto sparito non entra nei totali
  assert.equal(cartTotals(cart, [SHAMPOO], null, 'pickup').count, 5);
});

test('checkout: l\'indirizzo solo per la spedizione, e deve esserci tutto', () => {
  const cart = { lines: [{ listing_id: 1, qty: 2 }] };
  assert.deepEqual(checkoutBody(cart, { fulfilment: 'pickup', notes: ' passo sabato ', shipping: { name: 'x' } }),
    { lines: [{ listing_id: 1, qty: 2 }], fulfilment: 'pickup', notes: 'passo sabato' });
  const body = checkoutBody(cart, { fulfilment: 'shipping', shipping: { name: ' Sofia ', address: 'Via Po 3', zip: '10100', city: 'Torino' } });
  assert.deepEqual(body.shipping, { name: 'Sofia', address: 'Via Po 3', zip: '10100', city: 'Torino', province: '', phone: '' });
  assert.deepEqual(shippingMissing('shipping', { name: 'Sofia', address: '', zip: '1', city: '' }), ['address', 'city']);
  assert.deepEqual(shippingMissing('pickup', {}), []);
  assert.equal(defaultFulfilment({ pickup_enabled: false, shipping_enabled: true }), 'shipping');
  assert.equal(defaultFulfilment(SHOP), 'pickup');
  assert.equal(defaultFulfilment(null), 'pickup');
});

test('stati degli ordini come li legge la cliente', () => {
  assert.equal(orderStatusLabel({ status: 'ready', fulfilment: 'pickup' }, t), 'Pronto da ritirare in salone');
  assert.equal(orderStatusLabel({ status: 'completed', fulfilment: 'shipping' }, t), 'Consegnato');
  assert.equal(orderStatusLabel({ status: 'pending_payment', checkout_url: 'https://x' }, t), 'Da pagare');
  assert.equal(orderStatusLabel({ status: 'pending_payment', checkout_url: '' }, t), 'Pagamento non completato');
  assert.equal(orderStatusLabel({ status: 'refunded', cancel_reason: 'out_of_stock' }, t), 'Rimborsato: prodotto esaurito');
  assert.deepEqual(productText(MASK, 'en'), { title: 'Mask', description: undefined });
  assert.equal(productText(SHAMPOO, 'en').title, 'Shampoo');   // senza inglese, l'italiano
});

test('Home: negozio chiuso (404) = nessuna voce «Negozio»', async () => {
  const { default: Home } = await loadScreen('src/screens/Home.jsx');
  fakeCtx({});
  const s = mount(Home);
  try {
    const [shop] = pending('get', '/api/shop/public/shop');
    assert.deepEqual(shop.args, [{ params: { salon: 'the-parlour' }, auth: false }]);
    await fail(shop, 404, 'Negozio online non disponibile');
    s.render();
    assert.doesNotMatch(text(s), /Negozio/);
    assert.match(text(s), /Prenota ora/);
  } finally { s.unmount(); }
});

test('Home: negozio aperto = la voce «Negozio» porta alla vetrina', async () => {
  // un altro bundle (stub diverso): la sua copia di useShop non ha ancora letto il negozio
  const { default: Home } = await loadScreen('src/screens/Home.jsx', ['DepositDue.jsx']);
  const { views } = fakeCtx({});
  const s = mount(Home);
  try {
    await reply(pending('get', '/api/shop/public/shop')[0], { pickup_enabled: true, shipping_enabled: false });
    s.render();
    assert.match(text(s), /NegozioI prodotti del salone, da ritirare in salone/);
    button(s.tree, /^Negozio/).props.onClick();
    assert.deepEqual(views, [['negozio', undefined]]);
  } finally { s.unmount(); }
});

/** Il carrello con una maschera, aperto da una cliente con la sessione; `load`
 *  risponde all'ultima lettura della vetrina. */
async function openCart(max_qty, client = { first_name: 'Sofia', last_name: 'Ricci' }) {
  globalThis.localStorage = { getItem: () => JSON.stringify({ lines: [{ listing_id: MASK.id, qty: 1 }] }), setItem() {} };
  const { default: Carrello } = await loadScreen('src/screens/Carrello.jsx');
  const ctx = fakeCtx({ session: { access: 'x' }, client });
  const s = mount(Carrello);
  const [shop] = pending('get', '/api/shop/public/shop');
  if (shop) await reply(shop, SHOP);   // useShop lo chiede una volta sola per visita
  const load = async () => {
    await reply(pending('get', '/api/shop/client/products').at(-1), [{ ...MASK, max_qty, in_stock: max_qty > 0 }]);
    s.render();
  };
  await load();
  return { s, load, ...ctx };
}

test('Carrello: con la sessione la disponibilità è quella della cliente, non quella pubblica', async () => {
  // Tornata dalla pagina di Stripe senza pagare, l'ultimo pezzo lo teneva il suo stesso
  // ordine: la vetrina pubblica lo dava esaurito e «Paga» non chiamava nemmeno il server.
  const { s, toasts } = await openCart(1);
  try {
    assert.equal(pending('get', '/api/shop/public/products').length, 0);
    assert.doesNotMatch(text(s), /Esaurito/);
    await tap(s, /^Paga/);
    assert.deepEqual(toasts, []);
    assert.deepEqual(pending('post', '/api/shop/client/checkout')[0].args[0].lines, [{ listing_id: MASK.id, qty: 1 }]);
  } finally { s.unmount(); }
});

test('Carrello: «Paga» si riaccende quando il browser ridà la pagina com\'era', async () => {
  // «Indietro» dalla pagina di Stripe: il pulsante restava spento fino a un ricaricamento.
  const before = globalThis.window;
  let onShow = null;
  globalThis.window = {
    location: { href: '' },
    addEventListener: (type, fn) => { if (type === 'pageshow') onShow = fn; },
    removeEventListener() {},
  };
  const { s, load } = await openCart(1);
  const off = () => button(s.tree, /^Paga/).props['aria-disabled'];
  try {
    await tap(s, /^Paga/);
    await reply(pending('post', '/api/shop/client/checkout')[0], { checkout_url: 'https://checkout.stripe.test/c/pay/cs_1' });
    s.render();
    assert.equal(window.location.href, 'https://checkout.stripe.test/c/pay/cs_1');
    assert.equal(off(), true);           // si sta uscendo: un secondo tocco farebbe un altro ordine
    onShow({ persisted: false });        // l'apertura normale della pagina
    s.render();
    assert.equal(off(), true);
    onShow({ persisted: true });
    s.render();
    assert.equal(off(), false);
    await load();                        // e la disponibilità si rilegge
    await tap(s, /^Paga/);
    assert.equal(pending('post', '/api/shop/client/checkout').length, 2);
  } finally { s.unmount(); globalThis.window = before; }
});

test('Carrello: a chi spedire si propone col cognome; se la sessione non lo ha, il nome si scrive', async () => {
  // Il pacco partiva a nome «Sofia»: la sessione aveva solo il nome (12-06).
  const recipient = async (client) => {
    const { s } = await openCart(1, client);
    try {
      button(s.tree, /^Spedizione/).props.onClick();
      s.render();
      return findAll(s.tree, (el) => el.type === 'input' && el.props.autoComplete === 'name')[0].props.value;
    } finally { s.unmount(); }
  };
  assert.equal(await recipient({ first_name: 'Sofia', last_name: 'Ricci' }), 'Sofia Ricci');
  assert.equal(await recipient({ first_name: 'Sofia' }), '');
});

test('Negozio: con la sessione scaduta la vetrina si rilegge da sola, senza errori a video', async () => {
  const { default: Negozio } = await loadScreen('src/screens/Negozio.jsx');
  const { toasts } = fakeCtx({ session: { access: 'scaduto' } });
  const s = mount(Negozio);
  try {
    await fail(pending('get', '/api/shop/client/products')[0], 401, 'Unauthorized');
    s.render();
    assert.doesNotMatch(text(s), /Nessun prodotto/);
    globalThis.__ctx.session = null;   // api.js ha chiuso la sessione
    s.render();
    await reply(pending('get', '/api/shop/public/products')[0], [MASK]);
    s.render();
    assert.match(text(s), /Maschera/);
    assert.deepEqual(toasts, []);
  } finally { s.unmount(); }
});

test('«I miei ordini» scrive la data nella lingua della cliente', async () => {
  // Era sempre in italiano (fmtDateIt): in inglese «Order #12 · 3 novembre».
  const { default: Ordini } = await loadScreen('src/screens/Ordini.jsx');
  fakeCtx({ lang: 'en', t: (it, en) => en });
  const s = mount(Ordini);
  try {
    await reply(pending('get', '/api/shop/client/orders')[0], [{
      id: 12, code: '00012', status: 'paid', fulfilment: 'pickup', created_at: '2026-11-03T10:00:00+01:00',
      total: '18.50', lines: [{ name: 'Shampoo', qty: 1, amount: '18.50' }],
    }]);
    s.render();
    assert.match(text(s), /Order #00012.*Nov/);
    assert.doesNotMatch(text(s), /novembre/);
  } finally { s.unmount(); }
});
