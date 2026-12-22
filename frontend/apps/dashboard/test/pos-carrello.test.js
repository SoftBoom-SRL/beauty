// Il carrello del banco (Punto Vendita, «Prodotti»), montato davvero col banco di
// prova: che cosa succede al conto aperto quando si cambia la cliente (10-02), si
// passa a un'altra schermata (10-15) o a un'altra sede (10-06).
// Problemi della revisione del 22/12/2026.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { emptyPayments, paymentsLabel, paysWith } from '../src/sections/pos/lib.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: CartTab } = await loadComponent('apps/dashboard/src/sections/pos/CartTab.jsx');
const { default: PaymentsPanel } = await loadComponent('apps/dashboard/src/sections/pos/PaymentsPanel.jsx');
const { default: ConfirmPaymentModal } = await loadComponent('apps/dashboard/src/sections/pos/ConfirmPaymentModal.jsx', { stubs: ['DkModal.jsx'] });

const t = (it) => it;
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const ANNA = { id: 1, full_name: 'Anna Conti' }, BEA = { id: 2, full_name: 'Bea Lodi' };
const VIP = { id: 90, kind: 'prepaid', code: 'VIP-AAAA-1111', balance: '200.00', recipient_client_id: 1, gift_service_id: null };
const SHAMPOO = { id: 7, name: 'Shampoo', sale_price: '50.00', stock_qty: '5.00', stock_state: 'ok' };
const MANICURE = { id: 3, name_it: 'Manicure', name_en: 'Manicure', price: '30.00', location_prices: [{ location_id: 2, price: '45.00' }] };
const TWO_SITES = { locations: [{ id: 1, name: 'Prati' }, { id: 2, name: 'Africano' }] };

const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

function setup({ products = [SHAMPOO], cards = { 1: [VIP] }, members = [], stockSettings = [], packages = [], dash = {} } = {}) {
  installDom();
  const posted = [];
  globalThis.__api = {
    get: (url, opts) => {
      if (url === '/api/inventory/products') return Promise.resolve({ items: products, count: products.length });
      if (url === '/api/marketing/gift-cards') return Promise.resolve({ items: cards[opts.params.client_id] || [] });
      if (url === '/api/inventory/location-stock') return Promise.resolve(stockSettings);
      if (url === '/api/catalog/packages') return Promise.resolve(packages);
      const card = url.match(/^\/api\/marketing\/exclusive-cards\/client\/(\d+)$/);
      if (card) return Promise.resolve({ membership: members.includes(Number(card[1])) ? { active: true, client_id: Number(card[1]) } : null });
      return Promise.resolve([]);
    },
    post: (url, body) => { posted.push({ url, body }); return Promise.resolve({ id: 5, total: '50.00', lines: [], payments: [] }); },
  };
  globalThis.__dash = {
    t, lang: 'it', operators: [{ id: 4, first_name: 'Sara', last_name: 'Neri', initials: 'SN' }], services: [], serviceCategories: [], opColors: {},
    fireToast: spy(), hasScope: () => true, salon: { locations: [{ id: 1, name: 'Prati' }] }, settings: {}, locationId: 1,
    posDraft: { current: null }, ...dash,
  };
  const el = (name) => find(g.m.tree, (x) => x.type?.name === name);
  const g = {
    m: null, posted, el,
    open: async () => { g.m = mount(CartTab, { onGoHistory: spy() }); mounted.push(g.m); await g.settle(); },
    /** Si va su un'altra schermata: la sezione si smonta. */
    leave: () => mounted.pop().unmount(),
    settle: async () => { await flush(); g.m.render(); await flush(); g.m.render(); },
    client: async (c) => { el('ClientPicker').props.onChange(c); g.m.render(); await g.settle(); },
    /** Un gesto sul carrello, e il render che ne segue. */
    act: (fn) => { fn(); g.m.render(); g.m.render(); },
    lines: () => findAll(g.m.tree, (x) => x.type?.name === 'CartLine').map((x) => x.props),
    clear: () => find(g.m.tree, (x) => x.type === 'button' && textOf(x) === 'Svuota'),
    panel: () => el('PaymentsPanel').props,
    confirm: () => el('ConfirmPaymentModal').props,
    toast: () => globalThis.__dash.fireToast.calls.at(-1)?.[0].msg,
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
  await g.open();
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
  await g.open();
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
  await g.open();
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

test('il conto aperto resta aperto anche andando a guardare altro (10-15)', async () => {
  const g = setup();
  await g.open();
  g.act(() => g.el('ProductGrid').props.onAdd(SHAMPOO));
  g.act(() => g.el('ProductGrid').props.onAdd(SHAMPOO));
  await g.client(ANNA);
  g.act(() => g.el('SaleDiscount').props.onChange(10));
  useCredit(g);
  g.act(() => g.el('ReceiptToggle').props.onChange(false));
  // un'occhiata allo «Storico», o all'agenda perché squilla il telefono
  g.leave();
  await g.open();
  assert.deepEqual(g.lines().map(({ l, d }) => [l.name, l.qty, d]), [['Shampoo', 2, 10]]);
  assert.equal(g.el('ClientPicker').props.value.full_name, 'Anna Conti');
  assert.equal(g.confirm().method, 'Gift card VIP-AAAA-1111');
  assert.equal(g.el('ReceiptToggle').props.value, false);
  // incassato, non si ritrova
  g.confirm().onConfirm();
  await g.settle();
  assert.equal(g.posted.length, 1);
  g.leave();
  await g.open();
  assert.deepEqual([g.lines().length, g.el('ClientPicker').props.value], [0, null]);
});

test('una vendita andata a buon fine mentre si guarda altro non lascia il conto aperto', async () => {
  const g = setup();
  await g.open();
  g.act(() => g.el('ProductGrid').props.onAdd(SHAMPOO));
  g.confirm().onConfirm();
  g.leave();
  await flush();
  await g.open();
  assert.deepEqual([g.posted.length, g.lines().length], [1, 0]);
});

test('«Svuota» ricomincia da capo, e «Annulla» rimette il conto', async () => {
  const g = setup();
  await g.open();
  assert.equal(g.clear(), null, 'a carrello vuoto non serve');
  g.act(() => g.el('ProductGrid').props.onAdd(SHAMPOO));
  await g.client(ANNA);
  g.act(() => g.clear().props.onClick());
  assert.deepEqual([g.lines().length, g.el('ClientPicker').props.value], [0, null]);
  const toast = globalThis.__dash.fireToast.calls.at(-1)[0];
  assert.deepEqual([toast.msg, toast.undo], ['Carrello svuotato', 'Annulla']);
  // anche se intanto si è cambiata schermata
  g.leave();
  toast.undoFn();
  await g.open();
  assert.deepEqual([g.lines().map(({ l }) => l.name), g.el('ClientPicker').props.value.id], [['Shampoo'], 1]);
});

test('tornando sul conto aperto lo sconto dell’Exclusive Card tolto a mano non torna', async () => {
  const g = setup({ members: [1], products: [SHAMPOO, { ...SHAMPOO, id: 8, name: 'Balsamo' }], dash: { settings: { exclusive_card: { enabled: true, product_discount_pct: 10 } } } });
  await g.open();
  await g.client(ANNA);
  g.act(() => g.el('ProductGrid').props.onAdd(SHAMPOO));
  g.act(() => g.el('ProductGrid').props.onAdd({ ...SHAMPOO, id: 8, name: 'Balsamo' }));
  assert.deepEqual(g.lines().map(({ d }) => d), [10, 10]);
  const [shampoo] = g.lines();
  g.act(() => shampoo.onPatch(shampoo.l.key, { disc: 0, exclusive: false }));
  g.leave();
  // appena riaperto, prima che si sappia della carta, e dopo
  g.m = mount(CartTab, { onGoHistory: spy() }); mounted.push(g.m);
  assert.deepEqual(g.lines().map(({ d }) => d), [0, 10]);
  await g.settle();
  assert.deepEqual(g.lines().map(({ d }) => d), [0, 10]);
  // tolta la cliente, se ne va solo quello messo dalla carta
  await g.client(null);
  assert.deepEqual(g.lines().map(({ d }) => d), [0, 0]);
});

test('cambiata sede col conto aperto, i prezzi sono quelli della sede nuova (10-06)', async () => {
  const g = setup({ dash: { salon: TWO_SITES, services: [MANICURE, { ...MANICURE, id: 4, name_it: 'Pedicure' }] } });
  await g.open();
  const add = () => g.el('ServiceBuilder').props;
  g.act(() => add().onAdd(add().services[0]));
  g.act(() => add().onAdd(add().services[1]));
  const byHand = g.lines()[1];
  g.act(() => byHand.onPatch(byHand.l.key, { unit_price: 25 }));
  await g.client(ANNA);
  g.act(() => g.el('CreditBuilder').props.onAddPrepaid(MANICURE, 5, 150));
  g.act(() => g.el('ProductGrid').props.onAdd(SHAMPOO));
  assert.deepEqual(g.lines().map(({ val }) => val), [30, 25, 150, 50]);

  globalThis.__dash.locationId = 2;
  await g.settle();
  assert.deepEqual(g.lines().map(({ val }) => val), [45, 25, 225, 50], 'il prezzo scritto a mano resta');
  assert.equal(g.toast(), 'Sede cambiata: il conto aperto ora è di Africano, con i suoi prezzi');
  g.confirm().onConfirm();
  await g.settle();
  const { location_id: at, blocks } = g.posted[0].body;
  assert.equal(at, 2);
  assert.deepEqual(blocks[0].lines.map((l) => l.unit_price ?? l.value), ['45.00', '25.00', '225.00', '50.00']);
});

test('la sede cambiata da un’altra schermata si trova tornando sul conto; vuoto, non dice niente', async () => {
  const g = setup({ dash: { salon: TWO_SITES, services: [MANICURE] } });
  await g.open();
  g.act(() => g.el('ServiceBuilder').props.onAdd(MANICURE));
  g.leave();
  globalThis.__dash.locationId = 2;
  await g.open();
  assert.deepEqual(g.lines().map(({ val }) => val), [45]);
  assert.equal(globalThis.__dash.fireToast.calls.length, 1);
  g.act(() => g.clear().props.onClick());
  globalThis.__dash.fireToast.calls.length = 0;
  globalThis.__dash.locationId = 1;
  await g.settle();
  assert.equal(globalThis.__dash.fireToast.calls.length, 0);
});

test('con le giacenze per sede i pezzi che si possono aggiungere sono quelli della sede di adesso', async () => {
  const shampoo = { ...SHAMPOO, stock_levels: [{ location_id: 1, qty: '5.00' }, { location_id: 2, qty: '1.00' }] };
  const g = setup({ products: [shampoo], stockSettings: { enabled: true, default_location_id: 1 }, dash: { salon: TWO_SITES } });
  await g.open();
  g.act(() => g.el('ProductGrid').props.onAdd(shampoo));
  globalThis.__dash.locationId = 2;
  await g.settle();
  const [line] = g.lines();
  g.act(() => line.onStep(line.l, 1));
  assert.equal(g.lines()[0].l.qty, 1);
  assert.equal(g.toast(), 'Giacenza insufficiente');
});

test('fra i pacchetti da vendere non ci sono quelli spenti né quelli con un servizio in archivio (07-05)', async () => {
  const pkg = (id, name, extra = {}) => ({ id, name, price: '90.00', active: true, on_sale: true, items: [], ...extra });
  const g = setup({ packages: [
    pkg(1, 'Cinque manicure'), pkg(2, 'Spento', { active: false, on_sale: false }), pkg(3, 'Mani e piedi', { on_sale: false }),
  ] });
  await g.open();
  assert.deepEqual(g.el('CreditBuilder').props.packages.map((p) => p.name), ['Cinque manicure']);
});

test('«Già pagato»: il prezzo segue sedute e sede finché non lo si scrive', async () => {
  const { default: PrepaidForm } = await loadComponent('apps/dashboard/src/sections/pos/sell/PrepaidForm.jsx');
  const added = [];
  const m = mount(PrepaidForm, {
    services: [{ ...MANICURE, price: '30.00' }], form: { serviceId: '3', sessions: 1, amt: 0, edited: false },
    setForm: (fn) => { m.props.form = fn(m.props.form); m.render(); }, onAdd: (service, n, amt) => added.push(amt), t, lang: 'it',
  });
  const [sessions, price] = [0, 1].map((i) => () => findAll(m.tree, (el) => el.type?.name === 'NumInput')[i].props);
  assert.equal(price().value, 30);
  sessions().onChange(5);
  assert.equal(price().value, 150);
  // un'altra sede, col modulo aperto: vale il suo listino
  m.render({ ...m.props, services: [{ ...MANICURE, price: '45.00' }] });
  assert.equal(price().value, 225);
  find(m.tree, (el) => el.type === 'button').props.onClick();
  // scritto a mano, resta quello
  price().onChange(200);
  sessions().onChange(10);
  assert.equal(price().value, 200);
  find(m.tree, (el) => el.type === 'button').props.onClick();
  assert.deepEqual(added, [225, 200]);
});
