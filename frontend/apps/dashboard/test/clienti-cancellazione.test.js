// «Cancella i dati personali» nella scheda cliente (07-03 della revisione del
// 22/12/2026): il titolare vede prima che cosa va e che cosa resta, con
// qualcosa in sospeso non può confermare, e la scheda cancellata non offre più
// contatti né modifiche. Componenti veri (ErasureBox, ClientProfile), montati con
// test/grid-harness.mjs.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { erasureBlocks, erasureKeeps, erasureToast } from '../src/sections/clienti/helpers.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const t = (it) => it;
const flush = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
const box = await loadComponent('apps/dashboard/src/sections/clienti/ErasureBox.jsx', { stubs: ['DkConfirm.jsx'] });
const { default: ClientProfile } = await loadComponent('apps/dashboard/src/sections/clienti/ClientProfile.jsx', { expand: ['ProfileHeader'] });

let mounted = [];
afterEach(() => { mounted.forEach((m) => m.unmount()); mounted = []; });

const PREVIEW = { erased_at: null, blockers: [], visits: 12, sales: 1, credit: '50.00', card_saved: true, on_yourang: true };
const SOFIA = { id: 7, full_name: 'Sofia Ricci', phone: '+393331112222', email: 'sofia@example.com', wa: true, is_active: true, categories: [] };
const ERASED = { ...SOFIA, full_name: 'Dati cancellati', phone: '', email: '', wa: false, is_active: false, erased_at: '2026-12-22T10:00:00+01:00', stripe_customer_id: '' };

test('che cosa è in sospeso, che cosa resta e l’avviso finale', () => {
  const eur = (n) => `€${n}`;
  assert.deepEqual(erasureBlocks([
    { code: 'visits', count: 2, amount: null }, { code: 'due', count: 1, amount: '15.50' },
    { code: 'refunds', count: 1, amount: null }, { code: 'orders', count: 1, amount: null },
  ], t, eur), ['2 appuntamenti in agenda, da disdire o chiudere', '€15.5 da saldare in cassa', 'una caparra da rimborsare', 'un ordine online da concludere']);
  assert.equal(erasureKeeps({ visits: 1, sales: 0 }, t), 'una visita, per i conti del salone.');
  assert.equal(erasureKeeps({ visits: 0, sales: 0 }, t), 'niente, non è mai venuta.');
  assert.deepEqual(erasureToast({ unlinked_dependents: [], card_left: false }, t), { msg: 'Dati personali cancellati', icon: 'check' });
  const both = erasureToast({ unlinked_dependents: [{ full_name: 'Anna Ricci' }], card_left: true }, t);
  assert.equal(both.icon, 'alert');
  assert.match(both.msg, /senza più un numero di contatto: Anna Ricci · la carta salvata è ancora su Stripe/);
});

const openModal = async (info, erased = {}) => {
  installDom();
  const get = spy(Promise.resolve(info)), post = spy(Promise.resolve({ client: ERASED, unlinked_dependents: [], card_left: false, ...erased }));
  globalThis.__api = { get, post };
  const props = { c: SOFIA, open: true, onClose: spy(), onErased: spy(), t, lang: 'it', fireToast: spy(), toastErr: spy() };
  const m = mount(box.ErasureModal, props);
  mounted.push(m);
  return { m, props, get, post };
};

test('prima della conferma arriva il conto di che cosa resta, poi si cancella', async () => {
  const { m, props, get, post } = await openModal(PREVIEW);
  assert.equal(m.tree.props.confirmDisabled, true, 'finché non si sa che cosa succede non si conferma');
  await flush(); m.render();
  assert.deepEqual(get.calls, [['/api/clients/7/erasure']]);
  const said = textOf(m.tree.props.detail);
  assert.match(said, /Restano, senza nome: 12 visite e una vendita/);
  assert.match(said, /Ha ancora €50,00 sulle sue carte/);
  assert.match(said, /contatto su Yourang/);
  assert.match(said, /Non si può annullare/);
  assert.equal(m.tree.props.confirmDisabled, false);

  await m.tree.props.onConfirm();
  assert.deepEqual(post.calls, [['/api/clients/7/erasure']]);
  assert.deepEqual(props.onErased.calls, [[ERASED]]);
  assert.equal(props.fireToast.calls[0][0].msg, 'Dati personali cancellati');
  assert.equal(props.onClose.calls.length, 1);
});

test('con un appuntamento in agenda si dice che cosa chiudere, e non si conferma', async () => {
  const { m } = await openModal({ ...PREVIEW, blockers: [{ code: 'visits', count: 1, amount: null }] });
  await flush(); m.render();
  assert.match(textOf(m.tree.props.detail), /Prima va chiuso.*un appuntamento in agenda, da disdire o chiudere/);
  assert.equal(m.tree.props.confirmDisabled, true);
});

test('se il server rifiuta, la finestra resta aperta e la scheda com’era', async () => {
  const { m, props } = await openModal(PREVIEW);
  await flush(); m.render();
  globalThis.__api.post = spy(() => Promise.reject(new Error('409')));
  await m.tree.props.onConfirm();
  assert.equal(props.toastErr.calls.length, 1);
  assert.equal(props.onErased.calls.length + props.onClose.calls.length, 0);
});

test('la carta rimasta su Stripe si ritenta dalla scheda, e lo fa solo il titolare', async () => {
  const props = { c: { ...ERASED, stripe_customer_id: 'cus_1' }, canErase: true, onErased: spy(), t, lang: 'it', fireToast: spy(), toastErr: spy() };
  const post = spy(Promise.resolve({ client: ERASED, unlinked_dependents: [], card_left: false }));
  globalThis.__api = { post };
  const m = mount(box.ErasedBanner, props);
  assert.match(textOf(m.tree), /Dati personali cancellati il 22 dicembre 2026/);
  await find(m.tree, (el) => el.type === 'button').props.onClick();
  assert.deepEqual([post.calls, props.onErased.calls], [[['/api/clients/7/erasure']], [[ERASED]]]);
  assert.equal(find(mount(box.ErasedBanner, { ...props, canErase: false }).tree, (el) => el.type === 'button'), null);
  assert.equal(find(mount(box.ErasedBanner, { ...props, c: ERASED }).tree, (el) => el.type === 'button'), null);
});

const openProfile = async (client, isOwner = true) => {
  installDom();
  globalThis.__api = { get: spy((path) => Promise.resolve(path === '/api/clients/7' ? client : [])) };
  globalThis.__dash = {
    t, lang: 'it', fireToast: spy(), hasScope: () => true, clientCategories: [], openModal: spy(), live: { events: [] },
    setSelClient: spy(), session: { is_owner: isOwner },
  };
  const m = mount(ClientProfile, { clientId: 7, onChanged: spy(), onDeleted: spy() });
  mounted.push(m);
  await flush(); m.render();
  return m;
};
const named = (m, name) => find(m.tree, (el) => el.type?.name === name);
const tabNames = (m) => findAll(m.tree, (el) => el.type === 'button' && el.key != null).map(textOf);

test('la cancellazione la offre «Consensi», e solo al titolare', async () => {
  for (const [owner, kind] of [[true, 'function'], [false, 'undefined']]) {
    const m = await openProfile(SOFIA, owner);
    find(m.tree, (el) => el.type === 'button' && textOf(el) === 'Consensi').props.onClick();
    m.render();
    assert.equal(typeof named(m, 'ConsensiTab').props.onErase, kind);
    if (!owner) continue;
    named(m, 'ConsensiTab').props.onErase();
    m.render();
    assert.equal(named(m, 'ErasureModal').props.open, true);
    // cancellata mentre si guardava «Consensi»: quella pagina non c'è più
    named(m, 'ErasureModal').props.onErased(ERASED);
    m.render();
    assert.deepEqual([tabNames(m), !!named(m, 'StoricoTab'), !!named(m, 'ConsensiTab')], [['Storico'], true, false]);
    assert.equal(m.props.onChanged.calls.length, 1);
  }
});

test('sulla scheda cancellata restano numeri e storico: niente contatti, modifiche o «Riattiva»', async () => {
  const m = await openProfile(ERASED);
  assert.deepEqual(tabNames(m), ['Storico']);
  assert.ok(named(m, 'ErasedBanner') && named(m, 'ProfileKpis'));
  for (const gone of ['ProfileLabels', 'ProfileDetails', 'LanguageCard']) assert.equal(named(m, gone), null, gone);
  assert.doesNotMatch(textOf(m.tree), /Chiama|WhatsApp|Email|Modifica|Riattiva|Scheda archiviata|Senza telefono/);
  // la scheda di chi c'è ancora li ha
  assert.match(textOf((await openProfile(SOFIA)).tree), /Chiama.*Email.*Modifica/);
});
