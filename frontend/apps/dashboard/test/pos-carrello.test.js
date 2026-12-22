// Il carrello del banco (Punto Vendita, «Prodotti»), montato davvero col banco di
// prova: che cosa succede al conto aperto quando si cambia la cliente.
// Problema 10-02 della revisione del 22/12/2026.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { emptyPayments, paymentsLabel, paysWith } from '../src/sections/pos/lib.js';
import { find, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: CartTab } = await loadComponent('apps/dashboard/src/sections/pos/CartTab.jsx');
const { default: PaymentsPanel } = await loadComponent('apps/dashboard/src/sections/pos/PaymentsPanel.jsx');
const { default: ConfirmPaymentModal } = await loadComponent('apps/dashboard/src/sections/pos/ConfirmPaymentModal.jsx', { stubs: ['DkModal.jsx'] });

const t = (it) => it;
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const ANNA = { id: 1, full_name: 'Anna Conti' }, BEA = { id: 2, full_name: 'Bea Lodi' };
const VIP = { id: 90, kind: 'prepaid', code: 'VIP-AAAA-1111', balance: '200.00', recipient_client_id: 1, gift_service_id: null };
const SHAMPOO = { id: 7, name: 'Shampoo', sale_price: '50.00', stock_qty: '5.00', stock_state: 'ok' };

const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

function setup({ products = [SHAMPOO], cards = { 1: [VIP] } } = {}) {
  installDom();
  const posted = [];
  globalThis.__api = {
    get: (url, opts) => {
      if (url === '/api/inventory/products') return Promise.resolve({ items: products, count: products.length });
      if (url === '/api/marketing/gift-cards') return Promise.resolve({ items: cards[opts.params.client_id] || [] });
      return Promise.resolve([]);
    },
    post: (url, body) => { posted.push({ url, body }); return Promise.resolve({ id: 5, total: '50.00', lines: [], payments: [] }); },
  };
  globalThis.__dash = {
    t, lang: 'it', operators: [{ id: 4, first_name: 'Sara', last_name: 'Neri', initials: 'SN' }], services: [], serviceCategories: [], opColors: {},
    fireToast: spy(), hasScope: () => true, salon: { locations: [{ id: 1, name: 'Prati' }] }, settings: {}, locationId: 1,
  };
  const m = mount(CartTab, { onGoHistory: spy() });
  mounted.push(m);
  const el = (name) => find(m.tree, (x) => x.type?.name === name);
  const g = {
    m, posted, el,
    settle: async () => { await flush(); m.render(); await flush(); m.render(); },
    client: async (c) => { el('ClientPicker').props.onChange(c); m.render(); await g.settle(); },
    panel: () => el('PaymentsPanel').props,
    confirm: () => el('ConfirmPaymentModal').props,
    toast: () => globalThis.__dash.fireToast.calls.at(-1)?.[0].msg,
    sellButton: () => find(m.tree, (x) => x.type === 'button' && textOf(x).startsWith('Completa vendita')),
  };
  return g;
}
/** Tocca il chip «Usa il credito» del pagamento. */
const useCredit = (g) => {
  const p = mount(PaymentsPanel, g.panel());
  find(p.tree, (x) => x.type === 'button' && textOf(x).startsWith('Usa il credito')).props.onClick();
  g.m.render();
};

test('la carta VIP della cliente scelta per prima non paga il conto di quella scelta dopo (10-02)', async () => {
  const g = setup();
  await g.settle();
  g.el('ProductGrid').props.onAdd(SHAMPOO);
  await g.client(ANNA);
  useCredit(g);
  assert.equal(g.panel().value.giftCode, 'VIP-AAAA-1111');
  // la cliente era Bea: il pagamento torna quello di partenza, e lo si dice
  await g.client(BEA);
  assert.deepEqual(g.panel().value, emptyPayments());
  assert.equal(g.toast(), 'Pagamento tolto dalla carta di Anna Conti: scegli di nuovo come si paga');
  assert.equal(g.confirm().method, 'Contanti');
  g.confirm().onConfirm();
  await g.settle();
  assert.deepEqual(g.posted.map((p) => [p.url, p.body.client_id, p.body.payments]), [['/api/sales/pos', 2, [{ method: 'cash', amount: '50.00' }]]]);
});

test('una carta scritta a mano, che non è di nessuna delle due, resta', async () => {
  const g = setup();
  await g.settle();
  g.el('ProductGrid').props.onAdd(SHAMPOO);
  await g.client(ANNA);
  g.panel().onChange({ ...g.panel().value, method: 'gift_card', giftCode: 'REGALO-1' });
  g.m.render();
  await g.client(BEA);
  assert.equal(g.panel().value.giftCode, 'REGALO-1', 'le carte sono al portatore');
  assert.equal(globalThis.__dash.fireToast.calls.length, 0);
});

test('la conferma dice con che cosa si paga, con più metodi anche quanto', async () => {
  const g = setup();
  await g.settle();
  g.el('ProductGrid').props.onAdd(SHAMPOO);
  await g.client(ANNA);
  useCredit(g);
  assert.equal(g.confirm().method, 'Gift card VIP-AAAA-1111');
  assert.match(textOf(g.confirm().summary), /€50,00 · Anna Conti · Sara Neri/);
  const modal = mount(ConfirmPaymentModal, { open: true, summary: 'x', method: 'Gift card VIP-AAAA-1111', onBack: spy(), onConfirm: spy(), t });
  assert.match(textOf(modal.tree.props.children), /Gift card VIP-AAAA-1111/);

  const split = { ...emptyPayments(), split: true, rows: [{ method: 'gift_card', amt: 20, code: 'VIP-AAAA-1111' }, { method: 'cash', amt: 30, code: '' }] };
  assert.equal(paymentsLabel(split, 5000, t, 'it'), 'Gift card VIP-AAAA-1111 €20,00 + Contanti €30,00');
  assert.equal(paymentsLabel(emptyPayments(), 0, t, 'it'), '');
  assert.equal(paysWith(split, [VIP]), true);
  assert.equal(paysWith({ ...split, rows: [split.rows[1]] }, [VIP]), false);
});
