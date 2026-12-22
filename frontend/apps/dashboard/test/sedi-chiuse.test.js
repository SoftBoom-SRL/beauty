// Impostazioni → Sedi: eliminare una sede con una storia la chiude (08-01 della
// revisione del 22/12/2026). La pagina dice com'è andata e la fa riaprire.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

const { default: LocationsPage } = await loadComponent('apps/dashboard/src/sections/impostazioni/LocationsPage.jsx', {
  stubs: ['DkModal.jsx', 'DkConfirm.jsx', 'DkSeg.jsx'],
});

const t = (it) => it;
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

async function page({ isOwner = true, removed = { ok: true, closed: true } } = {}) {
  installDom();
  const calls = [];
  const toasts = [];
  const centro = { id: 1, name: 'Centro', address: '', phone: '', is_default: true, closed_at: null };
  const nord = { id: 2, name: 'Nord', address: '', phone: '', is_default: false, closed_at: null };
  const mare = { id: 3, name: 'Mare', address: '', phone: '', is_default: false, closed_at: '2026-12-20T10:00:00Z' };
  globalThis.__api = {
    get: (url, opts) => { calls.push(['GET', url, opts?.params]); return Promise.resolve([centro, nord, mare]); },
    post: (url) => { calls.push(['POST', url]); return Promise.resolve({ ...mare, closed_at: null }); },
    del: (url) => { calls.push(['DELETE', url]); return Promise.resolve(removed); },
    put: spy(), patch: spy(),
  };
  globalThis.__dash = {
    t, lang: 'it', session: { is_owner: isOwner }, settings: {}, reload: { salon: () => Promise.resolve() },
    fireToast: (x) => toasts.push(x.msg),
  };
  const m = mount(LocationsPage, { onBack: spy() });
  mounted.push(m);
  await tick();
  m.render();
  return { m, calls, toasts };
}

const closedBox = (m) => find(m.tree, (n) => n.props?.['data-closed-locations'] !== undefined);

test('le sedi chiuse stanno in fondo, a parte, e il titolare le riapre', async () => {
  const { m, calls, toasts } = await page();
  assert.deepEqual(calls[0], ['GET', '/api/core/locations', { closed: true }]);
  const box = closedBox(m);
  assert.match(textOf(box), /Mare/);
  assert.doesNotMatch(textOf(box), /Centro|Nord/);
  find(box, (n) => n.type === 'button').props.onClick();
  await tick();
  assert.deepEqual(calls.filter((c) => c[0] === 'POST'), [['POST', '/api/core/locations/3/reopen']]);
  assert.deepEqual(toasts, ['Mare riaperta']);
});

test('chi non è titolare le vede ma non le riapre', async () => {
  const { m } = await page({ isOwner: false });
  assert.equal(findAll(closedBox(m), (n) => n.type === 'button').length, 0);
});

test('il messaggio dice se la sede è stata chiusa o eliminata', async () => {
  for (const [removed, msg] of [
    [{ ok: true, closed: true }, 'Sede chiusa: la sua storia resta nei conti'],
    [{ ok: true, closed: false }, 'Sede eliminata'],
  ]) {
    const { m, calls, toasts } = await page({ removed });
    // la seconda riga è Nord: si apre la scheda, «Elimina», conferma
    findAll(m.tree, (n) => /dk-row/.test(n.props?.className || ''))[1].props.onClick();
    const modal = find(m.render(), (n) => n.props?.foot);
    find(modal.props.foot, (n) => n.type === 'button' && /Elimina/.test(textOf(n))).props.onClick();
    const confirm = find(m.render(), (n) => n.props?.onConfirm);
    assert.match(confirm.props.detail, /la sede viene chiusa: la sua storia resta nei conti/);
    await confirm.props.onConfirm();
    await tick();
    assert.deepEqual(calls.filter((c) => c[0] === 'DELETE'), [['DELETE', '/api/core/locations/2']]);
    assert.deepEqual(toasts, [msg]);
  }
});

test('11-04: scegliendo un’altra predefinita si legge che quella di prima resta prenotabile', async () => {
  const { m } = await page();
  const note = () => find(m.tree, (n) => n.props?.['data-replaced'] !== undefined);
  const flag = (checked) => { find(m.tree, (n) => n.type === 'input' && n.props.type === 'checkbox').props.onChange({ target: { checked } }); m.render(); };
  const row = (i) => { findAll(m.tree, (n) => /dk-row/.test(n.props?.className || ''))[i].props.onClick(); m.render(); };
  row(1);                                   // Nord
  assert.equal(note(), null);
  flag(true);
  assert.match(textOf(note()), /Al posto di Centro, che resta prenotabile/);
  row(0);                                   // Centro, che lo è già
  assert.equal(note(), null);
});
