// Chi è nel team ma non ha un ruolo (04-14 della revisione del 22/12/2026): con
// «Accedi con Yourang» si entrava così, e la dashboard si apriva con la rubrica
// delle clienti e un errore per tutto il resto. Ora il server non apre niente, e
// la pagina dice che cosa manca (NoRolePage).
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

const { default: App } = await loadComponent('apps/dashboard/src/App.jsx', {
  realCtx: true, stubs: ['LoginPage.jsx', 'NoRolePage.jsx', 'Shell.jsx'],
});
const { default: NoRolePage } = await loadComponent('apps/dashboard/src/NoRolePage.jsx');
const { useLiveFeed } = await loadComponent('apps/dashboard/src/app/liveFeed.js');

const mounted = [];
afterEach(() => {
  while (mounted.length) mounted.pop().unmount();
  globalThis.__session = null; globalThis.__refresh = undefined;
});
const SESSION = {
  user: { id: 7, email: 'mara@x.it' }, salon: { id: 1, name: 'The Parlour' },
  scopes: [], is_owner: false, salons_count: 1, needs_role: true, refresh: 'r1',
};
const button = (m, data) => find(m.tree, (el) => el.type === 'button' && el.props[data] !== undefined);

test('la dashboard si apre a chi ha un ruolo; a chi non ce l\'ha, la pagina che lo dice', () => {
  installDom();
  const shown = (session) => {
    globalThis.__session = session;
    const m = mount(App);
    mounted.push(m);
    return findAll(m.tree, (el) => typeof el.type === 'function').map((el) => el.type.name).filter((n) => n !== 'LangProvider')[0];
  };
  assert.equal(shown(null), 'LoginPage');
  assert.equal(shown(SESSION), 'NoRolePage');
  assert.equal(shown({ ...SESSION, needs_role: false }), 'DashboardProvider');
  // la sessione salvata prima di questa versione non porta il campo
  const { needs_role: _, ...before } = SESSION;
  assert.equal(shown(before), 'DashboardProvider');
});

test('dice con quale account e in quale salone, e «ricontrolla» rinnova la sessione', async () => {
  installDom();
  const m = mount(NoRolePage, { session: SESSION });
  mounted.push(m);
  assert.match(textOf(m.tree), /L’accesso con mara@x\.it è riuscito, ma in The Parlour non hai ancora un ruolo/);
  globalThis.__refresh = spy(true);
  await button(m, 'data-check').props.onClick();
  m.render();
  assert.equal(globalThis.__refresh.calls.length, 1);
  assert.ok(textOf(m.tree).includes('Ancora nessun ruolo'));
  assert.ok(!button(m, 'data-check').props.disabled, 'si può riprovare');
  globalThis.__refresh = spy(false);
  await button(m, 'data-check').props.onClick();
  m.render();
  assert.ok(textOf(m.tree).includes('Impossibile contattare il server'));
});

test('chi lavora anche in un altro salone ci passa da lì', async () => {
  installDom();
  globalThis.__session = { ...SESSION, salons_count: 2 };
  const next = { ...SESSION, salon: { id: 2, name: 'Mare' }, needs_role: false };
  globalThis.__api = {
    get: spy(() => Promise.resolve([{ id: 2, name: 'Mare', current: false }, { id: 1, name: 'The Parlour', current: true }])),
    post: spy(() => Promise.resolve(next)),
  };
  const m = mount(NoRolePage, { session: globalThis.__session });
  mounted.push(m);
  await tick(); m.render();
  const there = findAll(m.tree, (el) => el.type === 'button' && el.props['data-salon'] !== undefined);
  assert.deepEqual(there.map(textOf), ['Entra in Mare']);
  await there[0].props.onClick();
  assert.deepEqual(globalThis.__api.post.calls, [['/api/auth/staff/switch-salon', { salon_id: 2, refresh: 'r1' }]]);
  assert.equal(globalThis.__session, next);
});

test('tolto il ruolo a dashboard aperta, il primo 403 del feed rinnova la sessione', async () => {
  installDom();
  document.visibilityState = 'visible';
  globalThis.EventSource = class { addEventListener() {} close() {} };
  for (const [status, renewals] of [[403, 1], [500, 0]]) {
    globalThis.__refresh = spy(true);
    const refused = () => Promise.reject(new globalThis.__ApiError(status, 'no', null));
    globalThis.__api = { get: refused, post: refused };
    const m = mount(() => useLiveFeed({ user: { id: 7 } }));
    await tick(); await tick();
    m.unmount();
    assert.equal(globalThis.__refresh.calls.length, renewals, String(status));
  }
});
