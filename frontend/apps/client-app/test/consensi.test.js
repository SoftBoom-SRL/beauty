// «Privacy e consensi» dell'app cliente: gli endpoint (src/api/consents.js)
// e la logica pura (src/lib/consents.js) — cosa c'è da firmare, i canali, la
// dichiarazione da salvare, quando si può firmare.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadModule } from './load.mjs';
import { channelRows, docText, healthChanges, healthForm, signProblem, signedList, toSign } from '../src/lib/consents.js';

const SHARED = `
const call = (m) => (...args) => globalThis.__apiCall(m, ...args);
export const api = { get: call('get'), post: call('post'), put: call('put'), patch: call('patch'), del: call('del') };
`;
const calls = [];
globalThis.__apiCall = (...args) => { calls.push(args); return Promise.resolve({ ok: true }); };
const C = await loadModule('src/api/consents.js', { shared: SHARED });
const t = (it) => it;

test('ogni endpoint: metodo, percorso e corpo', async () => {
  const B = { x: 1 };
  const CASES = [
    [() => C.getConsents(), ['get', '/api/consents/client/overview']],
    [() => C.getConsentDocument(4), ['get', '/api/consents/client/documents/4']],
    [() => C.getConsentSignature(9), ['get', '/api/consents/client/signatures/9']],
    [() => C.signConsent(B), ['post', '/api/consents/client/signatures', B]],
    [() => C.updateConsentPreferences(B), ['put', '/api/consents/client/preferences', B]],
    [() => C.updateHealth(B), ['put', '/api/consents/client/health', B]],
  ];
  for (const [run, want] of CASES) {
    calls.length = 0;
    assert.deepEqual(await run(), { ok: true });
    assert.equal(JSON.stringify(calls), JSON.stringify([want]), want[1]);
  }
  const tested = new Set(CASES.map(([run]) => /C\.(\w+)\(/.exec(String(run))[1]));
  assert.deepEqual(Object.keys(C).filter((name) => !tested.has(name)), []);
});

test('da firmare: mai firmati o aggiornati, l’informativa per prima', () => {
  const docs = [
    { document_id: 1, kind: 'marketing', status: 'missing' },
    { document_id: 2, kind: 'informed', status: 'outdated' },
    { document_id: 3, kind: 'privacy', status: 'missing' },
    { document_id: 4, kind: 'privacy', status: 'signed' },
  ];
  assert.deepEqual(toSign(docs).map((d) => d.document_id), [3, 2, 1]);
  assert.deepEqual(toSign(undefined), []);
  assert.deepEqual(signedList([{ id: 1, valid: true }, { id: 2, valid: false }]).map((s) => s.id), [1]);
});

test('i canali: accesi finché la cliente non li spegne, fermi senza consenso', () => {
  const rows = channelRows({ marketing: true, channels: [{ channel: 'sms', allowed: false }] }, t);
  assert.deepEqual(rows.map((r) => [r.channel, r.on, r.disabled]), [
    ['whatsapp', true, false], ['email', true, false], ['sms', false, false], ['phone', true, false],
  ]);
  assert.ok(channelRows({ marketing: false, channels: [] }, t).every((r) => r.disabled));
});

test('la dichiarazione: solo i campi cambiati, con la data della copia', () => {
  const saved = { allergies: 'Nichel', pregnancy: '', updated_at: '2026-12-01T10:00:00.000Z' };
  assert.equal(healthChanges(healthForm(saved), saved), null);
  assert.deepEqual(healthChanges({ ...healthForm(saved), contraindications: ' Pacemaker ' }, saved),
    { contraindications: 'Pacemaker', expected_updated_at: '2026-12-01T10:00:00.000Z' });
});

test('si firma solo col disegno (o la spunta, se il modulo non chiede la firma)', () => {
  assert.equal(signProblem({ requires_signature: true }, { valid: false }, t), 'Firma nel riquadro col dito');
  assert.equal(signProblem({ requires_signature: true }, { valid: true }, t), '');
  assert.equal(signProblem({ requires_signature: false }, { accepted: false }, t), 'Spunta «Ho letto e accetto»');
  assert.equal(signProblem({ requires_signature: false }, { accepted: true }, t), '');
  assert.equal(signProblem(null, {}, t), 'Modulo non disponibile');
});

test('il testo nella lingua della cliente, con l’italiano come ripiego', () => {
  const doc = { title_it: 'Privacy', title_en: 'Privacy notice', body_it: 'Testo', body_en: '', warnings_it: '', warnings_en: '' };
  assert.deepEqual(docText(doc, 'en'), { title: 'Privacy notice', body: 'Testo', warnings: '' });
});

/* ---- gli schermi veri (test/fake-app.mjs) ---------------------------------- */

const { fakeCtx, loadScreen, pending, reply, tap, text, calls: netCalls } = await import('./fake-app.mjs');
const { findAll, mount } = await import('./load.mjs');
// Nel Profilo la pagina dei consensi è un componente muto: si guarda che si apra.
const { default: Profilo } = await loadScreen('src/screens/Profilo.jsx', ['Consensi.jsx']);
const { default: Consensi } = await loadScreen('src/screens/Consensi.jsx');
const byName = (s, name) => findAll(s.tree, (el) => el.type?.name === name);

test('il Profilo non chiama niente di nuovo all’apertura; «Privacy e consensi» apre la pagina', async () => {
  fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(Profilo);
  try {
    assert.ok(!netCalls().some((c) => String(c[1]).startsWith('/api/consents')));
    assert.equal(byName(s, 'Consensi').length, 0);
    await tap(s, 'Privacy e consensi');
    assert.equal(byName(s, 'Consensi').length, 1);
  } finally { s.unmount(); }
});

const PREFS = { marketing: true, channels: ['whatsapp', 'email', 'sms', 'phone'].map((channel) => ({ channel, allowed: true })) };
const EMPTY_HEALTH = { declared: false, allergies: '', sensitivities: '', contraindications: '', medications: '', pregnancy: '', notes: '' };

test('senza moduli niente da firmare; un canale si revoca con un tocco', async () => {
  const { toasts } = fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(Consensi, { onBack: () => {} });
  try {
    const overview = pending('get', '/api/consents/client/overview');
    assert.equal(overview.length, 1);
    await reply(overview[0], { documents: [], signatures: [], health: EMPTY_HEALTH, preferences: PREFS });
    s.render();
    assert.match(text(s), /Nessun modulo da firmare/);
    assert.doesNotMatch(text(s), /Da firmare/);
    byName(s, 'Toggle')[1].props.onChange(false);   // [0] il consenso principale, [1] WhatsApp
    const put = pending('put', '/api/consents/client/preferences');
    assert.deepEqual(put.map((c) => c.args), [[{ channels: { whatsapp: false } }]]);
    await reply(put[0], { ...PREFS, channels: [{ channel: 'whatsapp', allowed: false }] });
    s.render();
    assert.deepEqual(toasts.at(-1), { msg: 'WhatsApp: revocato', icon: 'check' });
  } finally { s.unmount(); }
});

test('un modulo da firmare compare in cima', async () => {
  fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(Consensi, { onBack: () => {} });
  try {
    await reply(pending('get', '/api/consents/client/overview')[0], {
      documents: [{ document_id: 3, kind: 'privacy', title_it: 'Informativa privacy', title_en: '', version: 2, status: 'outdated', requires_signature: true, service_ids: [] }],
      signatures: [], health: EMPTY_HEALTH, preferences: PREFS,
    });
    s.render();
    assert.match(text(s), /Da firmareInformativa privacyAggiornato: rileggi e firma di nuovo/);
  } finally { s.unmount(); }
});
