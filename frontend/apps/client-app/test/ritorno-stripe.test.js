// Il ritorno da Stripe Checkout (App.jsx): la cliente ha pagato, e il server lo sa solo
// quando Stripe lo avvisa, di solito un attimo dopo. Intanto l'app le diceva «Da pagare ·
// Paga ora», e lì restava (nota dell'area 12, revisione del 22/12/2026).
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

import { fakeCtx, loadScreen, pending, reply, text } from './fake-app.mjs';
import { findAll, mount, renderHook, settle } from './load.mjs';

const urls = [];
globalThis.window.location = { pathname: '/the-parlour', search: '' };
globalThis.window.history = { replaceState: (a, b, url) => urls.push(url) };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const { Root } = await loadScreen('src/App.jsx');
const { default: Home } = await loadScreen('src/screens/Home.jsx', ['DepositDue.jsx']);
const { DepositDue } = await loadScreen('src/components/DepositDue.jsx');
const { default: Ordini } = await loadScreen('src/screens/Ordini.jsx');

test('pagato: si apre quello che ha pagato, e la query sparisce; non pagato: si può riprovare', () => {
  for (const [search, view, msg] of [
    ['?deposit=paid&appointment=7', ['home', { paid: 7 }], /^Caparra ricevuta/],
    ['?deposit=cancelled&appointment=7', undefined, /^Pagamento non completato: puoi riprovare/],
    ['?shop=paid&order=12', ['ordini', { from: 'home', paid: 12 }], /^Ordine ricevuto/],
    ['?shop=cancelled&order=12', ['carrello', undefined], /^Pagamento non completato: il carrello/],
  ]) {
    const { views, toasts } = fakeCtx({ brand: null, view: 'home' });
    globalThis.window.location.search = search;
    urls.length = 0;
    const h = renderHook(Root);
    try {
      assert.deepEqual(views[0], view, search);
      assert.match(toasts[0].msg, msg);
      assert.deepEqual(urls, ['/the-parlour']);
    } finally { h.unmount(); }
  }
});

const ORDERS = '/api/shop/client/orders';
const order = (extra) => ({
  id: 12, code: '00012', status: 'pending_payment', checkout_url: 'https://checkout.example/x', fulfilment: 'pickup',
  created_at: '2026-11-03T10:00:00+01:00', total: '18.50', lines: [], ...extra,
});
/** Passano `s` secondi, poi si ridisegna. */
const wait = async (screen, s) => { mock.timers.tick(s * 1000); await settle(); screen.render(); };

test('«I miei ordini»: l\'ordine appena pagato non è «Da pagare», e si aggiorna da solo', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  fakeCtx({ viewParams: { from: 'home', paid: 12 } });
  const s = mount(Ordini);
  try {
    await reply(pending('get', ORDERS)[0], [order(), order({ id: 11, code: '00011' })]);
    s.render();
    assert.match(text(s), /#00012.*Pagamento in registrazione.*Ci vuole un attimo: non serve pagare di nuovo\..*#00011.*Da pagare.*Paga ora$/);
    assert.equal(text(s).match(/Paga ora/g).length, 1);   // solo l'altro ordine
    await wait(s, 2);
    await reply(pending('get', ORDERS)[1], [order()]);
    s.render();
    await wait(s, 2);
    assert.equal(pending('get', ORDERS).length, 2);       // ogni volta più di rado
    await wait(s, 2);
    await reply(pending('get', ORDERS)[2], [order({ status: 'paid', checkout_url: '' })]);
    s.render();
    assert.match(text(s), /Pagato · in preparazione/);
    await wait(s, 60);
    assert.equal(pending('get', ORDERS).length, 3);       // registrato: non si rilegge più
  } finally { s.unmount(); mock.timers.reset(); }
});

test('se Stripe non avvisa il server, dopo un minuto si smette di rileggere', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  fakeCtx({ viewParams: { paid: 12 } });
  const s = mount(Ordini);
  try {
    for (let i = 0; i < 8; i += 1) {
      const last = pending('get', ORDERS).at(-1);
      if (last) await reply(last, [order()]);
      s.render();
      await wait(s, 32);
    }
    assert.equal(pending('get', ORDERS).length, 6);
    assert.doesNotMatch(text(s), /Paga ora/);
  } finally { s.unmount(); mock.timers.reset(); }
});

test('Home: la caparra appena pagata si aggiorna da sola; quella di un\'altra visita si paga', async () => {
  const APPTS = '/api/agenda/client/appointments';
  const visit = (deposit_status) => ({
    upcoming: [{
      id: 7, start: '2030-01-10T10:00:00+01:00', end: '2030-01-10T11:00:00+01:00', status: 'confirmed', services: [],
      deposit_status, deposit_amount: '20.00', deposit_due_at: null,
    }], past: [],
  });
  for (const [paid, justPaid] of [[7, true], [8, false]]) {
    mock.timers.enable({ apis: ['setTimeout'] });
    fakeCtx({ session: {}, client: {}, viewParams: { paid } });
    const s = mount(renderHook(Home).result.type);
    const due = () => findAll(s.tree, (el) => el.type?.name === 'DepositDue')[0].props;
    try {
      await reply(pending('get', APPTS)[0], visit('required'));
      s.render();
      assert.equal(due().justPaid, justPaid);
      await wait(s, 2);
      assert.equal(pending('get', APPTS).length, justPaid ? 2 : 1);
      if (justPaid) await reply(pending('get', APPTS)[1], visit('paid'));
      s.render();
      assert.equal(due().justPaid, false);
      await wait(s, 60);
      assert.equal(pending('get', APPTS).length, justPaid ? 2 : 1);
    } finally { s.unmount(); mock.timers.reset(); }
  }
  const { upcoming: [appt] } = visit('required');
  const box = mount(DepositDue, { appt, t: (it) => it, lang: 'it', justPaid: true });
  assert.equal(text(box), 'Caparra di €20,00: pagamento in registrazioneCi vuole un attimo: non serve pagare di nuovo.');
  box.unmount();
});
