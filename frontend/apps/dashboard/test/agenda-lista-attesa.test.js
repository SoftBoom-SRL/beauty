// La lista d'attesa al banco (WaitlistModal e la colonna di destra dell'agenda):
// chi aspetta, chi è stata contattata, e come tornano indietro. 09-14 della
// revisione del 22/12/2026: segnata «Contattata», alla riapertura Noemi non
// c'era più, e un clic sbagliato non si annullava.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: WaitlistModal } = await loadComponent('apps/dashboard/src/sections/agenda/modals/WaitlistModal.jsx');
const { default: RightRail } = await loadComponent('apps/dashboard/src/sections/agenda/RightRail.jsx', { expand: ['WaitListRail'] });

const flush = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
const entry = (id, name, extra = {}) => ({
  id, client_id: id + 100, client_name: name, service_id: 5, service_name: 'Pedicure', operator_id: null, status: 'active',
  preference: 'any', location_id: null, created_at: `2026-12-${10 + id}T09:00:00Z`, contacted_at: null, ...extra,
});
const contacted = (on) => ({ status: 'contacted', contacted_at: `2026-12-${on}T10:00:00Z` });

const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

function dash() {
  installDom();
  globalThis.__dash = {
    t: (it) => it, lang: 'it', salon: { locations: [] }, location: null, showRevenue: false, hasScope: () => true,
    fireToast: spy(), openModal: spy(),
  };
  return globalThis.__dash;
}

async function modal(rows) {
  const d = dash();
  const posts = [];
  const byId = new Map(rows.map((r) => [r.id, r]));
  globalThis.__api = {
    get: () => Promise.resolve([...byId.values()]),
    post: (url) => {
      posts.push(url);
      const [, id, what] = /waitlist\/(\d+)\/(\w+)$/.exec(url);
      const row = { ...byId.get(Number(id)), ...(what === 'contacted' ? contacted(22) : { status: 'active', contacted_at: null }) };
      byId.set(row.id, row);
      return Promise.resolve(row);
    },
  };
  const m = mount(WaitlistModal, { onClose: spy() });
  mounted.push(m);
  const settle = async () => { await flush(); m.render(); };
  await settle();
  const cards = () => findAll(m.tree, (el) => el.props?.className === 'dk-card');
  const card = (name) => cards().find((c) => textOf(c).includes(name));
  const press = async (name, text) => { find(card(name), (el) => el.type === 'button' && textOf(el) === text).props.onClick(); await settle(); };
  return { d, m, posts, settle, card, press, names: () => cards().map((c) => /[A-Z][a-z]+ [A-Z][a-z]+/.exec(textOf(c))[0]) };
}

test('chi è stata contattata resta in fondo, con la data, e si può ancora proporre', async () => {
  const g = await modal([entry(1, 'Noemi Pagano', contacted(20)), entry(2, 'Rita Neri'), entry(3, 'Sara Bianchi', contacted(21))]);
  assert.deepEqual(g.names(), ['Rita Neri', 'Sara Bianchi', 'Noemi Pagano'], 'prima chi aspetta, poi l\'ultima contattata');
  assert.match(textOf(g.card('Noemi')), /Contattata il 20 dicembre/);
  assert.ok(find(g.card('Noemi'), (el) => el.type === 'button' && textOf(el) === 'Proponi'));
  assert.equal(find(g.card('Noemi'), (el) => el.type === 'button' && textOf(el) === 'Contattato'), null);
});

test('un clic sbagliato su «Contattato» si annulla, dall\'avviso o dalla scheda', async () => {
  const g = await modal([entry(1, 'Noemi Pagano'), entry(2, 'Rita Neri')]);
  await g.press('Noemi', 'Contattato');
  assert.deepEqual(g.names(), ['Rita Neri', 'Noemi Pagano']);
  const toast = g.d.fireToast.calls.at(-1)[0];
  assert.deepEqual([toast.msg, toast.undo], ['Noemi segnata come contattata', 'Annulla']);
  toast.undoFn();
  await g.settle();
  assert.deepEqual(g.names(), ['Noemi Pagano', 'Rita Neri']);
  await g.press('Rita', 'Contattato');
  await g.press('Rita', 'Rimetti in attesa');
  assert.deepEqual(g.posts, ['1/contacted', '1/waiting', '2/contacted', '2/waiting'].map((x) => '/api/agenda/waitlist/' + x));
  assert.equal(g.d.fireToast.calls.at(-1)[0].msg, 'Rita è di nuovo in attesa');
});

test('in inglese le date sono in inglese (09-17)', async () => {
  const g = await modal([entry(2, 'Rita Neri'), entry(1, 'Noemi Pagano', contacted(20))]);
  globalThis.__dash = { ...globalThis.__dash, t: (it, en) => en, lang: 'en' };
  g.m.render();
  assert.match(textOf(g.card('Rita')), /Since 12 December · \d+d/);
  assert.match(textOf(g.card('Noemi')), /Contacted on 20 December/);
});

test('nella colonna di destra solo chi aspetta; se restano solo contattate lo dice', () => {
  dash();
  const rail = (waitlist) => { const m = mount(RightRail, { waitlist }); mounted.push(m); return textOf(m.tree); };
  const text = rail([entry(1, 'Noemi Pagano', contacted(20)), entry(2, 'Rita Neri')]);
  assert.ok(text.includes('Rita Neri') && !text.includes('Noemi'));
  assert.match(rail([entry(1, 'Noemi Pagano', contacted(20))]), /Nessuna in attesa · 1 già contattata/);
  assert.match(rail([]), /Nessuna richiesta · apri/);
});
