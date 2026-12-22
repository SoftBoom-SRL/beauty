// «Salda adesso» (DuesBanner): il saldo di più conti va un conto alla volta, e può
// fermarsi a metà (10-07 della revisione del 22/12/2026).
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { emptyPayments, paymentLeft } from '../src/sections/pos/lib.js';
import { find, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: DuesBanner } = await loadComponent('apps/dashboard/src/sections/pos/DuesBanner.jsx');

const t = (it) => it;
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

/* Bea deve 40 e 60 €. `answers`: che cosa fa il server a ogni saldo, in ordine: OK,
 * LOST (registra, ma la risposta si perde) o una funzione che cambia i dovuti e dà
 * l'errore con cui rifiuta. */
const OK = 'ok', LOST = 'lost';
const refused = () => new globalThis.__ApiError(422, 'Gift card senza saldo');
function setup(answers) {
  installDom();
  const due = { 1: 40, 2: 60 };
  const posted = [];
  globalThis.__api = {
    get: () => {
      const sales = Object.entries(due).filter(([, amt]) => amt > 0).map(([id, amt]) => ({ id: Number(id), amount_due: amt.toFixed(2), created_at: '2026-12-01T10:00:00+01:00' }));
      return Promise.resolve({ client_id: 7, amount_due: sales.reduce((s, x) => s + Number(x.amount_due), 0).toFixed(2), sales });
    },
    post: (url, body) => {
      const id = Number(url.match(/sales\/(\d+)\/settle/)[1]);
      const amt = body.payments.reduce((s, p) => s + Number(p.amount), 0);
      posted.push([id, amt]);
      const answer = answers.shift() ?? OK;
      if (typeof answer === 'function') return Promise.reject(answer(due));
      due[id] -= amt;
      return answer === LOST ? Promise.reject(new TypeError('Failed to fetch')) : Promise.resolve({ id });
    },
  };
  const fireToast = spy();
  const onSettled = spy();
  const m = mount(DuesBanner, { clientId: 7, cashLocation: {}, onSettled, t, lang: 'it', fireToast });
  mounted.push(m);
  const button = (label) => find(m.tree, (x) => x.type === 'button' && textOf(x).startsWith(label));
  const g = {
    posted, onSettled, m,
    toasts: () => fireToast.calls.map(([x]) => x.msg),
    settle: async () => { await flush(); m.render(); await flush(); m.render(); },
    pay: (patch) => { const p = find(m.tree, (x) => x.type?.name === 'PaymentsPanel').props; p.onChange({ ...p.value, ...patch }); m.render(); },
    collect: () => button('Incassa saldo'),
    open: async () => { await g.settle(); button('Salda adesso').props.onClick(); m.render(); },
    press: async () => { button('Incassa saldo').props.onClick(); await g.settle(); await g.settle(); },
  };
  return g;
}

test('fermato al secondo conto, resta da incassare solo quello che manca', async () => {
  const g = setup([OK, refused]);
  await g.open();
  g.pay({ leaveDue: true, payNow: '50' });
  await g.press();
  assert.deepEqual(g.toasts(), ['Registrati €40,00, restano da registrare €10,00: Gift card senza saldo']);
  assert.equal(textOf(g.collect()), 'Incassa saldo €10,00');
  assert.equal(g.onSettled.calls.length, 0);
  await g.press();
  assert.deepEqual(g.posted, [[1, 40], [2, 10], [2, 10]]);
  assert.deepEqual(g.toasts().at(-1), 'Saldo registrato · €10,00');
  assert.equal(g.onSettled.calls.length, 1);
});

test('se si è persa solo la risposta, il saldo è registrato e lo si dice', async () => {
  const g = setup([OK, LOST]);
  await g.open();
  g.pay({ leaveDue: true, payNow: '50' });
  await g.press();
  assert.deepEqual(g.toasts(), ['Saldo registrato · €50,00']);
  assert.equal(g.collect(), null, 'il pannello si chiude');
});

test('rifiutato il primo conto non è entrato niente, nemmeno se intanto l’ha pagato un’altra cassa', async () => {
  const g = setup([(due) => { due[1] = 0; return new globalThis.__ApiError(422, 'Questo conto è già saldato'); }]);
  await g.open();
  g.pay({ leaveDue: true, payNow: '50' });
  await g.press();
  assert.deepEqual(g.toasts(), ['Questo conto è già saldato']);
  assert.equal(textOf(g.collect()), 'Incassa saldo €50,00');
});

test('pagamento diviso: se ne va quello già preso, e una riga sola torna un pagamento unico', () => {
  const rows = [{ method: 'cash', amt: 30, code: '' }, { method: 'card', amt: 20, code: '' }];
  const v = { ...emptyPayments(), split: true, leaveDue: true, rows };
  assert.deepEqual(paymentLeft(v, 1000).rows.map((r) => r.amt), [20, 20]);
  const { split, method, payNow } = paymentLeft(v, 4000);
  assert.deepEqual([split, method, payNow], [false, 'card', 10]);
  // pagando tutto, il dovuto si ricalcola da sé
  assert.deepEqual(paymentLeft(emptyPayments(), 4000), emptyPayments());
});
