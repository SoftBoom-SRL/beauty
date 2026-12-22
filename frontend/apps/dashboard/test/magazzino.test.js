// Carico merce: ogni riga va al prodotto scelto. Caccia ai bug del 22/09/2026:
// 15-04, 09-02, 17-16 (contratto C7). In fondo la sezione (index.jsx vero,
// montato con test/grid-harness.mjs, sottosezioni mute): i dati comuni.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { matchRestockKey, matchRestockRow, parseRestockCsv, restockRowsBody } from '../src/sections/magazzino/lib.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

const { default: MagazzinoSection } = await loadComponent('apps/dashboard/src/sections/magazzino/index.jsx', {
  stubs: ['ProdottiSub.jsx', 'OrdiniSub.jsx', 'FornitoriSub.jsx', 'StoricoSub.jsx'],
});

const davines = { id: 11, name: 'Shampoo idratante', sku: '', brand: 'Davines', active: true };
const kerastase = { id: 12, name: 'Shampoo idratante', sku: '', brand: 'Kerastase', active: true };
const lacca = { id: 13, name: 'Lacca forte', sku: 'LF-01', brand: 'OPI', active: true };
const nuovoSh = { id: 14, name: 'Shampoo SH', sku: 'SH-01', brand: 'Kerastase', active: true };

test('C7: la riga scelta dall’elenco porta product_id, nome e SKU', () => {
  const rows = restockRowsBody([
    { key: 'a', product: kerastase, name: kerastase.name, sku: '', qty: 12 },
    { key: 'b', product: lacca, name: lacca.name, sku: 'LF-01', qty: '3' },
  ]);
  assert.deepEqual(rows, [
    { product_id: 12, name: 'Shampoo idratante', sku: '', qty: 12 },
    { product_id: 13, name: 'Lacca forte', sku: 'LF-01', qty: 3 },
  ]);
});

test('17-16: il nome parte sempre, anche quando c’è lo SKU (e per le righe nuove)', () => {
  const rows = restockRowsBody([{ key: 'n', product: null, name: '  Maschera ristrutturante ', sku: '', qty: 5, isNew: true }]);
  assert.deepEqual(rows, [{ name: 'Maschera ristrutturante', sku: '', qty: 5 }]);
  assert.ok(!('product_id' in rows[0]));
});

test('15-04: una riga CSV per SKU trova il prodotto attivo, lo SKU vince sul nome', () => {
  const r = matchRestockKey('sh-01', [davines, nuovoSh, lacca]);
  assert.equal(r.product, nuovoSh);
});

test('09-02: due prodotti con lo stesso nome non si indovinano, si chiede quale', () => {
  const r = matchRestockKey('Shampoo idratante', [davines, kerastase, lacca]);
  assert.equal(r.product, null);
  assert.deepEqual(r.candidates.map((p) => p.id), [11, 12]);
});

test('una chiave sconosciuta è un prodotto nuovo', () => {
  const r = matchRestockKey('Balsamo', [davines, lacca]);
  assert.equal(r.product, null);
  assert.equal(r.candidates.length, 0);
});

/* ---- il testo incollato (08-04 della revisione del 22/12/2026) ---- */
const read = (text) => { const { rows, bad } = parseRestockCsv(text); return [rows.map((r) => [r.key, r.qty]), bad]; };

test('08-04: la virgola dei decimali non è un separatore', () => {
  assert.deepEqual(read('Prodotto;Quantità\nShampoo;2,5\nLacca;0,5\nTinta 6;1.000\nGel;2.75\nShampoo, 250 ml; 3\nCera;12 pz;'), [
    [['Shampoo', 2.5], ['Lacca', 0.5], ['Tinta 6', 1000], ['Gel', 2.75], ['Shampoo, 250 ml', 3], ['Cera', 12]], [],
  ]);
  assert.deepEqual(read('Shampoo\t2,5\r\nLacca\t3\r\n'), [[['Shampoo', 2.5], ['Lacca', 3]], []]);
  // il formato dell'esempio nel riquadro, e un nome con la virgola fra virgolette
  assert.deepEqual(read('Base coat, 50\nGEL-RD-001, 12\n"Shampoo, 250 ml", 3'), [[['Base coat', 50], ['GEL-RD-001', 12], ['Shampoo, 250 ml', 3]], []]);
});

test('08-04: le righe che non si leggono tornano com’erano, non spariscono', () => {
  // «2,5» separato con le virgole può essere due colonne: non si indovina
  assert.deepEqual(read('Shampoo, 2,5\nLacca, 3'), [[['Lacca', 3]], ['Shampoo, 2,5']]);
  assert.deepEqual(read('Shampoo; tre\nLacca; -2\nGel; 0\nSolo il nome\n; 4\nCera; 5,90 €\nTinta; 7'), [
    [['Tinta', 7]], ['Shampoo; tre', 'Lacca; -2', 'Gel; 0', 'Solo il nome', '; 4', 'Cera; 5,90 €'],
  ]);
});

test('una riga con nome, SKU e quantità trova il prodotto da una colonna o dall’altra', () => {
  const [byName, bySku, comma] = parseRestockCsv('Lacca forte; XX-99; 3\nShampoo idratante; SH-01; 2\nMai vista; ZZ; 1').rows;
  const prods = [davines, kerastase, lacca, nuovoSh];
  assert.equal(matchRestockRow(byName, prods).product, lacca);
  assert.equal(matchRestockRow(bySku, prods).product, nuovoSh, 'il nome è di due prodotti, lo SKU di uno');
  assert.deepEqual(matchRestockRow(comma, prods), { product: null, candidates: [] });
  const [withComma] = parseRestockCsv('Lacca forte, LF-01, 3').rows;
  assert.equal(matchRestockRow(withComma, prods).product, lacca);
});

test('08-04: «Carico merce» carica 2,5 e tiene nel riquadro la riga da correggere', async () => {
  const { default: RestockModal } = await loadComponent('apps/dashboard/src/sections/magazzino/RestockModal.jsx');
  const posts = [];
  globalThis.__dash = { t: (it) => it, lang: 'it', fireToast: () => {}, locations: [] };
  globalThis.__api = { post: (url, body) => { posts.push([url, body]); return Promise.resolve({ loaded: 1, created: 0, errors: 0, results: [] }); } };
  const m = mount(RestockModal, { allProds: [lacca], suppliers: [], onClose() {}, onDone() {} });
  const press = (label) => { findAll(m.tree, (el) => el.type === 'button').find((b) => textOf(b) === label).props.onClick(); m.render(); };
  press('CSV');
  find(m.tree, (el) => el.type === 'textarea').props.onChange({ target: { value: 'LF-01; 2,5\nLacca forte; poche' } });
  m.render();
  press('Aggiungi righe');
  assert.equal(find(m.tree, (el) => el.type === 'textarea').props.value, 'Lacca forte; poche');
  assert.match(textOf(find(m.tree, (el) => el.props?.['data-unread'] != null)), /Una riga non si legge/);
  const foot = m.tree.props.foot;
  assert.match(textOf(foot), /Totale in arrivo\+2,5/);
  findAll(foot, (el) => el.type === 'button').find((b) => textOf(b) === 'Conferma carico').props.onClick();
  await tick();
  assert.deepEqual(posts, [['/api/inventory/load-csv', { rows: [{ product_id: 13, name: 'Lacca forte', sku: 'LF-01', qty: 2.5 }], supplier_id: null }]]);
});

test('10-14: «Elimina» di un fornitore chiede conferma, poi cancella', async () => {
  const { default: FornitoriSub } = await loadComponent('apps/dashboard/src/sections/magazzino/FornitoriSub.jsx');
  const calls = [];
  globalThis.__dash = { t: (it) => it, lang: 'it', fireToast: () => {} };
  globalThis.__api = { del: (url) => { calls.push(url); return Promise.resolve({ ok: true }); } };
  const empty = { email: '', phone: '', order_method: 'email', address: '', vat_number: '', sdi_pec: '', notes: '' };
  const m = mount(FornitoriSub, {
    suppliers: [{ id: 4, name: 'Davines', ...empty }], allProds: [], canWrite: true, refreshShared: () => { calls.push('refresh'); },
  });
  const press = (label) => { findAll(m.tree, (el) => el.type === 'button').find((b) => textOf(b) === label).props.onClick(); m.render(); };
  const dialog = () => findAll(m.tree, (el) => el.props.confirmLabel === 'Elimina')[0];
  press('Modifica');
  press('Elimina');
  await tick();
  assert.deepEqual(calls, []);
  assert.deepEqual([dialog().props.open, /^Davines/.test(dialog().props.message)], [true, true]);
  dialog().props.onConfirm();
  await tick();
  m.render();
  assert.deepEqual(calls, ['/api/inventory/suppliers/4', 'refresh']);
  assert.equal(dialog().props.open, false);
});

test('dati comuni che non arrivano all\'apertura: un avviso; dal feed live si riprova in silenzio (voce 39)', async () => {
  installDom();
  const fireToast = spy();
  globalThis.__dash = { t: (it) => it, subTab: null, setSubTab: () => {}, fireToast, hasScope: () => true };
  const urls = [];
  let fail = true;
  globalThis.__api = {
    get: (url) => {
      urls.push(url);
      if (fail) return Promise.reject(new TypeError('Failed to fetch'));
      if (url === '/api/inventory/products') return Promise.resolve({ items: [{ id: 1, name: 'Shampoo', active: true, stock_state: 'low' }], count: 1 });
      return Promise.resolve([]);
    },
  };
  const m = mount(MagazzinoSection);
  try {
    await tick();
    m.render();
    // senza avviso categorie, fornitori e catalogo restavano vuoti senza spiegazione
    assert.deepEqual(fireToast.calls, [[{ msg: 'Errore di rete', icon: 'alert' }]]);
    // (e l'interruttore delle giacenze per sede, che senza risposta resta spento)
    assert.deepEqual([...new Set(urls)].sort(), [
      '/api/inventory/categories', '/api/inventory/location-stock', '/api/inventory/products', '/api/inventory/suppliers',
    ]);
    // la sezione si apre lo stesso, col catalogo vuoto
    assert.equal(findAll(m.tree, (el) => el.type?.name === 'ProdottiSub').length, 1);
    assert.equal(findAll(m.tree, (el) => el.type?.name === 'ProdottiSub')[0].props.byLocation, false);
    // le riletture dal feed live restano silenziose, anche quando falliscono
    urls.length = 0;
    globalThis.__useLive([{ type: 'product.updated' }]);
    await tick();
    m.render();
    assert.ok(urls.length > 0);
    assert.equal(fireToast.calls.length, 1);
    fail = false;
    globalThis.__useLive([{ type: 'stock.sold' }]);
    await tick();
    m.render();
    assert.equal(fireToast.calls.length, 1);
    assert.deepEqual(findAll(m.tree, (el) => el.type?.name === 'ProdottiSub')[0].props.allProds.map((p) => p.id), [1]);
  } finally { m.unmount(); }
});
