// La gift card di carta e il suo QR (nota dell'area 11, revisione del
// 22/12/2026): «Stampa QR» mostrava un avviso e non stampava, e il disegno
// accanto al codice somigliava a un QR ma non si leggeva.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { setSalonTz } from '@youty/shared';
import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';
import { qrPath, qrRows } from '../src/ui/qr.js';
import { canPrintCard, printCard } from '../src/sections/fedelta/printCard.js';
import { openOrderPrint } from '../src/sections/magazzino/lib.js';

setSalonTz('Europe/Rome');
const t = (it) => it;

/* Le stesse righe calcolate da un'altra libreria (qrcode per Python, versione 1,
 * correzione M, maschera 0), una riga per numero in base 16. */
const KNOWN = {
  A: '1fc67f 105141 17465d 17475d 17515d 104541 1fd57f b00 154212 3ac46 2ed11 90c46 18f157 1aa8 1fceec 104bba 175aed 174446 175511 104447 1fd955',
  PACC1234ABCD: '1fc87f 105c41 17485d 174d5d 17595d 104141 1fd57f 300 154e12 5bc21 779f6 a483 6612f 12aa 1fca67 10438b 175247 17444e 175539 104867 1fdd75',
  'BUONO-2027 $%*+./:9Z': '1fca7f 105341 174e5d 174a5d 17515d 104641 1fd57f 600 154d12 17a16c 1c5ba6 1b2d8e 56d9d 15f7 1fc8b9 10492b 1754dc 17450e 1757a5 1048f3 1fd8d5',
};

test('il QR di un codice è quello dello standard, quadratino per quadratino', () => {
  for (const [code, rows] of Object.entries(KNOWN)) {
    assert.deepEqual(qrRows(code).map((r) => parseInt(r.map((d) => (d ? 1 : 0)).join(''), 2).toString(16)), rows.split(' '), code);
  }
  // un codice che non ci sta non disegna niente: resta il testo
  for (const code of ['', null, 'abc', 'A'.repeat(21), '••••ABCD']) assert.equal(qrPath(code), null, String(code));
});

const card = {
  id: 9, code: 'GIFT2345ABCD', kind: 'gift', initial_value: '50.00', balance: '50.00', gift_service_id: null, gift_service_name: null,
  buyer_name: 'Carla <Ricci>', recipient_name: 'Maria Rossi', payment_status: 'paid', status: 'active', expires_at: '2099-12-22T22:59:00Z', sessions_total: 1, sessions_left: 1,
};

/** Stampa con una finestra finta e ritorna l'HTML che ci finisce (null se bloccata). */
function printed(run, blocked = false) {
  installDom();
  let html = null;
  globalThis.window.open = () => (blocked ? null : { document: { write: (h) => { html = h; }, close: () => {} } });
  run();
  return html;
}

test('la carta stampata: salone, valore, per chi e da chi, scadenza, codice e QR', () => {
  const fireToast = spy();
  const html = printed(() => printCard({ card, salonName: 'Prova & Co', t, lang: 'it', fireToast }));
  const words = html.replace(/<style>.*<\/style>|<script>.*<\/script>/gs, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
  assert.match(words, /Prova &amp; Co Gift card €50,00 Per Maria Rossi Da Carla &lt;Ricci&gt; GIFT2345ABCD Valida fino al 22 dicembre 2099 In salone/);
  assert.ok(html.includes(qrPath(card.code)));
  assert.match(html, /window\.print\(\)/);
  assert.equal(fireToast.calls.length, 0);
  // un trattamento a sedute dice quale e quante; una carta già usata, quanto resta
  const manicure = { ...card, gift_service_id: 3, gift_service_name: 'Manicure', sessions_total: 5, sessions_left: 5 };
  const five = printed(() => printCard({ card: manicure, salonName: 'P', t, lang: 'it', fireToast }));
  assert.match(five, /Manicure<[\s\S]* 5 sedute</);
  assert.match(printed(() => printCard({ card: { ...manicure, sessions_left: 3 }, salonName: 'P', t, lang: 'it', fireToast })), / 3 sedute rimaste su 5</);
  assert.ok(!five.includes('€'), 'di un trattamento regalato non si dice il prezzo');
  assert.match(printed(() => printCard({ card: { ...card, balance: '20.00' }, salonName: 'P', t, lang: 'it', fireToast })), /€20,00[\s\S]*residuo al/);
  // il browser ha bloccato la finestra: lo si dice
  assert.equal(printed(() => printCard({ card, salonName: 'P', t, lang: 'it', fireToast }), true), null);
  assert.match(fireToast.calls[0][0].msg, /Consenti i popup/);
});

test('si stampa solo una carta che in cassa funziona', () => {
  assert.equal(canPrintCard(card), true);
  for (const no of [{ payment_status: 'unpaid' }, { status: 'redeemed' }, { status: 'cancelled' }, { expires_at: '2020-01-01T00:00:00Z' }, { code: '••••ABCD' }]) {
    assert.equal(canPrintCard({ ...card, ...no }), false, JSON.stringify(no));
  }
});

test('Promozioni: «Stampa» c’è sulla carta pagata, non su quella da pagare', async () => {
  const { default: GiftSub } = await loadComponent('apps/dashboard/src/sections/fedelta/GiftSub.jsx', { stubs: ['GiftCardModal.jsx'] });
  installDom();
  globalThis.__dash = { t, lang: 'it', salon: { name: 'Prova', locations: [{ id: 1 }] }, locationId: 1, services: [], hasScope: () => true, fireToast: spy() };
  const items = [{ ...card, created_at: '2026-12-20T10:00:00Z' }, { ...card, id: 10, code: 'DUE23456ABCD', payment_status: 'unpaid', created_at: '2026-12-20T10:00:00Z' }];
  globalThis.__api = { get: () => Promise.resolve({ items, total: 2, kpi: null }) };
  const m = mount(GiftSub);
  await tick();
  m.render();
  const press = findAll(m.tree, (el) => el.type === 'button' && textOf(el) === 'Stampa');
  assert.equal(press.length, 1);
  let html = '';
  globalThis.window.open = () => ({ document: { write: (h) => { html = h; }, close: () => {} } });
  press[0].props.onClick();
  assert.match(html, /<h1>Prova<\/h1>[\s\S]*GIFT2345ABCD/);
  m.unmount();
});

test('il QR di un codice nascosto non c’è: solo il lucchetto', async () => {
  const { default: CardQr } = await loadComponent('apps/dashboard/src/sections/fedelta/CardQr.jsx');
  let m = mount(CardQr, { code: card.code, t });
  assert.equal(find(m.tree, (el) => el.type === 'path').props.d, qrPath(card.code));
  m.unmount();
  m = mount(CardQr, { code: '••••ABCD', t });
  assert.equal(find(m.tree, (el) => el.type === 'path'), null);
  assert.match(m.tree.props.title, /permessi marketing o vendite/);
  m.unmount();
});

test('l’ordine al fornitore si stampa dalla stessa finestra, con i nomi scritti giusti', () => {
  const html = printed(() => assert.equal(openOrderPrint({
    salonName: 'Prova', lang: 'it', supplier: null, order: { id: 4, supplier_name: 'Rossi & Figli' },
    lines: [{ product_name: 'Olio <argan>', qty: 2, unit: 'pz', cost: '5.00', vat: '22' }, { product_name: 'Senza prezzo', qty: 1, cost: null }],
  }), true));
  assert.match(html, /<title>Ordine — Rossi &amp; Figli<\/title>/);
  assert.match(html, /Olio &lt;argan&gt;/);
  assert.match(html, /1 riga senza prezzo a catalogo: .* non inclusa nei totali/);
  assert.match(html, /window\.print\(\)/);
});
