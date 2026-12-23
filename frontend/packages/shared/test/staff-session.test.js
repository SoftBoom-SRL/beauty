// La sessione dello staff quando il token di un'ora scade: si rinnova da sola, e si
// esce solo se il server la rifiuta (10-08 della revisione del 22/12/2026).
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { installDom, loadComponent } from '../../../apps/dashboard/test/grid-harness.mjs';

const KEY = 'yt.staff.session';
const storage = {};
let staffAuth, api;
const probe = 'packages/shared/test/fixtures/session-probe.js';

/* Le risposte del server, in ordine: [stato, corpo] o un errore di rete. */
let answers = [];
let asked = [];
globalThis.fetch = async (url, { headers }) => {
  asked.push([new URL(url).pathname, headers.Authorization || '']);
  const next = answers.shift();
  if (next instanceof Error) throw next;
  const [status, body] = next;
  return new Response(typeof body === 'string' ? body : JSON.stringify(body), { status });
};

beforeEach(async () => {
  installDom({ storage });
  delete globalThis.window;   // staffAuth ascolta le altre schede solo se c'è una finestra
  ({ staffAuth, api } = await loadComponent(probe));
  staffAuth.applySession({ user: { id: 1 }, access: 'vecchio', refresh: 'r1' });
  staffAuth.installStaffAuth();
  answers = []; asked = [];
});

const EXPIRED = [401, { detail: 'Unauthorized' }];

test('un 502 mentre si rinnova non butta fuori: l’errore è quello, e al colpo dopo si riparte', async () => {
  answers = [EXPIRED, [502, 'Bad Gateway']];
  await assert.rejects(api.get('/api/sales/'), (err) => err.status === 502 && /^Il server non risponde/.test(err.message));
  assert.equal(staffAuth.getSession().refresh, 'r1');
  assert.ok(storage[KEY], 'nemmeno le altre schede escono');

  answers = [EXPIRED, [200, { user: { id: 1 }, access: 'nuovo', refresh: 'r2' }], [200, { ok: true }]];
  assert.deepEqual(await api.get('/api/sales/'), { ok: true });
  assert.deepEqual(asked.at(-1), ['/api/sales/', 'Bearer nuovo']);
});

test('con la rete caduta a metà la sessione resta, e l’errore è «di rete»', async () => {
  answers = [EXPIRED, new TypeError('Failed to fetch')];
  await assert.rejects(api.get('/api/sales/'), TypeError);
  assert.equal(staffAuth.getSession().refresh, 'r1');
  // chi rinnova di sua iniziativa sa solo che non è andata
  answers = [new TypeError('Failed to fetch')];
  assert.equal(await staffAuth.refresh(), false);
  assert.equal(staffAuth.getSession().refresh, 'r1');
});

test('se il server rifiuta il token si esce', async () => {
  answers = [EXPIRED, [401, { detail: 'Sessione non più valida: esegui di nuovo l\'accesso' }]];
  await assert.rejects(api.get('/api/sales/'), (err) => err.status === 401);
  assert.equal(staffAuth.getSession(), null);
  assert.equal(storage[KEY], undefined);
});
