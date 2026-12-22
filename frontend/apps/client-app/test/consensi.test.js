// «Privacy e consensi» dell'app cliente: gli endpoint (src/api/consents.js)
// e la logica pura (src/lib/consents.js) — cosa c'è da firmare, i canali, la
// dichiarazione da salvare, quando si può firmare.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadModule } from './load.mjs';
import { sessionName } from '../src/lib/client.js';
import {
  appSignBody, asksHealthAtSigning, channelRows, consentsEntryVisible, docText, signProblem, signedList, toSign,
} from '../src/lib/consents.js';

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
    [() => C.getConsentSettings(), ['get', '/api/consents/client/settings']],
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

test('spento di serie: la voce del Profilo e le domande sulla salute solo se il salone le accende', () => {
  assert.equal(consentsEntryVisible(null), false);
  assert.equal(consentsEntryVisible(undefined), false);
  assert.equal(consentsEntryVisible({ app_enabled: false, health_enabled: false }), false);
  assert.equal(consentsEntryVisible({ app_enabled: true, health_enabled: false }), true);
  const informed = { kind: 'informed' };
  assert.equal(asksHealthAtSigning(informed, null), false);     // il salone non la raccoglie dall'app
  assert.equal(asksHealthAtSigning(informed, { declared: false }), true);
  assert.equal(asksHealthAtSigning({ kind: 'privacy' }, { declared: false }), false);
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

test('si firma solo col disegno (o la spunta, se il modulo non chiede la firma)', () => {
  assert.equal(signProblem({ requires_signature: true }, { valid: false }, t), 'Firma nel riquadro col dito');
  assert.equal(signProblem({ requires_signature: true }, { valid: true }, t), '');
  assert.equal(signProblem({ requires_signature: false }, { accepted: false }, t), 'Spunta «Ho letto e accetto»');
  assert.equal(signProblem({ requires_signature: false }, { accepted: true }, t), '');
  assert.equal(signProblem(null, {}, t), 'Modulo non disponibile');
});

test('la firma dall’app porta l’impronta del testo letto', () => {
  const doc = { id: 4, requires_signature: true, content_hash: 'f00d' };
  assert.deepEqual(appSignBody(doc, { lang: 'en', name: ' Giada ', png: 'data:image/png;base64,AA', accepted: true }),
    { document_id: 4, lang: 'en', signer_name: 'Giada', accepted: false, signature_png: 'data:image/png;base64,AA', content_hash: 'f00d' });
  const tick = appSignBody({ id: 5, requires_signature: false }, { lang: 'it', name: 'G', accepted: true, health: { allergies: 'Nichel' } });
  assert.deepEqual(tick, { document_id: 5, lang: 'it', signer_name: 'G', accepted: true, health: { allergies: 'Nichel' } });
});

test('il testo nella lingua della cliente, con l’italiano come ripiego', () => {
  const doc = { title_it: 'Privacy', title_en: 'Privacy notice', body_it: 'Testo', body_en: '', warnings_it: '', warnings_en: '' };
  assert.deepEqual(docText(doc, 'en'), { title: 'Privacy notice', body: 'Testo', warnings: '' });
});

/* ---- gli schermi veri (test/fake-app.mjs) ---------------------------------- */

const { fail, fakeCtx, loadScreen, pending, reply, tap, text, calls: netCalls } = await import('./fake-app.mjs');
const { button, findAll, mount, renderHook, textOf } = await import('./load.mjs');
// Nel Profilo la pagina dei consensi è un componente muto: si guarda che si apra.
const { default: Profilo } = await loadScreen('src/screens/Profilo.jsx', ['Consensi.jsx']);
const { default: Consensi, DocSign, HealthForm, SignedDoc } = await loadScreen('src/screens/Consensi.jsx');
const byName = (s, name) => findAll(s.tree, (el) => el.type?.name === name);

test('senza interruttore il Profilo è quello di prima: nessuna voce «Privacy e consensi»', async () => {
  fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(Profilo);
  try {
    // l'unica domanda nuova all'apertura: se il salone l'ha accesa (nessun dato dei consensi)
    assert.deepEqual(netCalls().filter((c) => String(c[1]).startsWith('/api/consents')).map((c) => c[1]), ['/api/consents/client/settings']);
    s.render();
    assert.doesNotMatch(text(s), /Privacy e consensi/);           // senza risposta, niente voce
    await reply(pending('get', '/api/consents/client/settings')[0], { app_enabled: false, health_enabled: false });
    s.render();
    assert.doesNotMatch(text(s), /Privacy e consensi/);
  } finally { s.unmount(); }
});

test('acceso dal salone, «Privacy e consensi» apre la pagina', async () => {
  fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(Profilo);
  try {
    await reply(pending('get', '/api/consents/client/settings')[0], { app_enabled: true, health_enabled: false });
    s.render();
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

test('chi ha firmato il modulo marketing e poi ha spento le promozioni lo legge accanto alla firma', async () => {
  // 07-08 della revisione del 22/12/2026: «Firmato» da solo diceva il contrario
  fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(Consensi, { onBack: () => {} });
  const signature = (id, kind) => ({ id, document_kind: kind, document_title_it: `Modulo ${kind}`, valid: true, signed_at: '2026-03-01T10:00:00+01:00' });
  try {
    await reply(pending('get', '/api/consents/client/overview')[0], {
      documents: [], signatures: [signature(1, 'marketing'), signature(2, 'privacy')], health: null, preferences: { ...PREFS, marketing: false },
    });
    s.render();
    assert.equal(text(s).match(/Poi hai spento offerte e promozioni/g).length, 1);
    assert.match(text(s), /Modulo marketing[^M]*Poi hai spento offerte e promozioniModulo privacy/);
    // riaccese dall'interruttore qui sopra, la riga sparisce
    byName(s, 'Toggle')[0].props.onChange(true);
    await reply(pending('put', '/api/consents/client/preferences')[0], PREFS);
    s.render();
    assert.doesNotMatch(text(s), /Poi hai spento/);
  } finally { s.unmount(); }
});

test('senza la dichiarazione di salute dall\'app la pagina non la chiede', async () => {
  fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(Consensi, { onBack: () => {} });
  try {
    await reply(pending('get', '/api/consents/client/overview')[0], { documents: [], signatures: [], health: null, preferences: PREFS });
    s.render();
    assert.doesNotMatch(text(s), /La tua salute/);
    assert.match(text(s), /Offerte e promozioni/);
  } finally { s.unmount(); }
});

test('la sua firma si vede: l’immagine si chiede al dominio dell’API', async () => {
  fakeCtx({ client: { first_name: 'Giada' } });
  const s = mount(SignedDoc, { id: 9, onBack: () => {} });
  try {
    await reply(pending('get', '/api/consents/client/signatures/9')[0], {
      id: 9, valid: true, lang: 'it', document_version: 1, signed_at: '2026-12-01T10:00:00+01:00',
      image_url: '/media/consent_signatures/1/7/a.png?t=abc',
      document: { title_it: 'Informativa privacy', body_it: 'Testo', warnings_it: '' },
    });
    s.render();
    const [img] = findAll(s.tree, (el) => el.type === 'img');
    // relativa, la chiedeva al dominio dell'app (che risponde con la sua pagina)
    assert.equal(img.props.src, 'https://api.test/media/consent_signatures/1/7/a.png?t=abc');
  } finally { s.unmount(); }
});

/* ---- la dichiarazione cambiata dal salone (11-02 della revisione del 22/12/2026) ---- */

const LATEX = { ...EMPTY_HEALTH, declared: true, allergies: 'Lattice', updated_at: '2026-12-22T09:00:00.000Z' };
const area = (s, label) => findAll(findAll(s.tree, (el) => el.type === 'label' && textOf(el).startsWith(label)), (el) => el.type === 'textarea')[0];
const write = (s, label, value) => { area(s, label).props.onChange({ target: { value } }); s.render(); };
/** Lo schermo figlio con il `refresh` del genitore: la copia nuova arriva dalle props. */
function mountHealth(Comp, props, fresh) {
  const all = { onBack() {}, ...props, refresh: async () => { all.health = fresh; } };
  return mount(Comp, all);
}

test('salva la dichiarazione mentre il salone la cambia: si rilegge, e quello che ha scritto resta', async () => {
  const { toasts } = fakeCtx({ client: { first_name: 'Giada' } });
  let saved = 0;
  const s = mountHealth(HealthForm, { health: EMPTY_HEALTH, onSaved: () => { saved += 1; } }, LATEX);
  try {
    write(s, 'Farmaci', 'Eutirox');
    write(s, 'Allergie', 'Nichel');
    await tap(s, 'Salva');
    const [put] = pending('put', '/api/consents/client/health');
    assert.deepEqual(put.args, [{ allergies: 'Nichel', medications: 'Eutirox', expected_updated_at: null }]);
    await fail(put, 412, 'La dichiarazione è cambiata nel frattempo: ricarica la scheda');
    s.render(); s.render();
    assert.equal(saved, 0);
    assert.match(toasts.at(-1).msg, /il salone ha aggiornato queste informazioni: controlla e salva di nuovo/);
    assert.deepEqual([area(s, 'Farmaci').props.value, area(s, 'Allergie').props.value], ['Eutirox', 'Nichel']);
    assert.match(text(s), /Il salone ha scritto: Lattice/);
    await tap(s, 'Salva');
    assert.equal(pending('put', '/api/consents/client/health')[1].args[0].expected_updated_at, LATEX.updated_at);
  } finally { s.unmount(); }
});

test('firma con la dichiarazione che ha davanti; se è cambiata la ricontrolla senza rifirmare', async () => {
  const { toasts } = fakeCtx({ client: { first_name: 'Giada', last_name: 'Neri' } });
  let signed = 0;
  const s = mountHealth(DocSign, { id: 3, health: EMPTY_HEALTH, onSigned: () => { signed += 1; } }, LATEX);
  try {
    await reply(pending('get', '/api/consents/client/documents/3')[0], { id: 3, kind: 'informed', title_it: 'Laser', body_it: 'Testo', warnings_it: '', requires_signature: true });
    s.render();
    byName(s, 'SignaturePad')[0].props.onChange({ valid: true, png: 'data:image/png;base64,AA' });
    s.render();
    await tap(s, 'Firma');
    const [post] = pending('post', '/api/consents/client/signatures');
    assert.equal(post.args[0].signer_name, 'Giada Neri');
    assert.deepEqual(post.args[0].health, { expected_updated_at: null });
    await fail(post, 412, 'La dichiarazione è cambiata nel frattempo: ricarica la scheda');
    s.render(); s.render();
    assert.match(toasts.at(-1).msg, /controllale e tocca di nuovo «Firma»/);
    assert.equal(area(s, 'Allergie').props.value, 'Lattice');
    await tap(s, 'Firma');
    const again = pending('post', '/api/consents/client/signatures')[1];
    assert.deepEqual([again.args[0].health, again.args[0].signature_png], [{ expected_updated_at: LATEX.updated_at }, 'data:image/png;base64,AA']);
    await reply(again, { id: 1 });
    assert.equal(signed, 1);
  } finally { s.unmount(); }
});

test('il nome proposto: nome e cognome; con una sessione senza cognome nessuno, e ci pensa il server', async () => {
  // Solo «Giada» restava sulla prova della firma e sulla spedizione (12-06).
  assert.deepEqual([{ first_name: 'Giada', last_name: 'Neri' }, { first_name: 'Giada', last_name: '' }, { first_name: 'Giada' }, null].map(sessionName), ['Giada Neri', 'Giada', '', '']);
  fakeCtx({ client: { first_name: 'Giada' } });        // aperta prima che il server mandasse il cognome
  const s = mount(DocSign, { id: 3, health: null, refresh: async () => {}, onBack() {}, onOutdated() {}, onSigned() {} });
  try {
    await reply(pending('get', '/api/consents/client/documents/3')[0], { id: 3, title_it: 'Privacy', body_it: 'Testo', warnings_it: '', requires_signature: false });
    s.render();
    findAll(s.tree, (el) => el.type === 'input' && el.props.type === 'checkbox')[0].props.onChange({ target: { checked: true } });
    s.render();
    await tap(s, 'Firma');
    assert.equal(pending('post', '/api/consents/client/signatures')[0].args[0].signer_name, '');
  } finally { s.unmount(); }
});

test('12-05: pubblicata una versione nuova mentre la leggeva, si torna all’elenco riletto', async () => {
  const doc = { id: 3, kind: 'privacy', title_it: 'Informativa privacy', body_it: 'Testo', warnings_it: '', requires_signature: false };
  // firma e il server risponde 409, o riapre la vecchia e risponde 404: tutte e due tornano indietro
  for (const [loaded, status] of [[true, 409], [false, 404]]) {
    const { toasts } = fakeCtx({ client: { first_name: 'Giada' } });
    let outdated = 0;
    const s = mount(DocSign, { id: 3, health: null, refresh: async () => {}, onBack() {}, onOutdated: async () => { outdated += 1; }, onSigned() {} });
    try {
      const [get] = pending('get', '/api/consents/client/documents/3');
      if (loaded) {
        await reply(get, doc);
        s.render();
        findAll(s.tree, (el) => el.type === 'input' && el.props.type === 'checkbox')[0].props.onChange({ target: { checked: true } });
        s.render();
        await tap(s, 'Firma');
        await fail(pending('post', '/api/consents/client/signatures')[0], status, 'Il modulo è stato aggiornato: rileggi la versione nuova prima di firmare');
      } else await fail(get, status, 'Modulo non trovato');
      assert.deepEqual([outdated, toasts.length], [1, 1], String(status));
    } finally { s.unmount(); }
  }

  // l'elenco: riletto prima di chiudere il modulo, così la voce porta alla versione nuova
  fakeCtx({ client: { first_name: 'Giada' } });
  const { default: Page } = await loadScreen('src/screens/Consensi.jsx');
  const row = (document_id, version) => ({ documents: [{ document_id, kind: 'privacy', title_it: 'Informativa privacy', version, status: 'outdated' }], signatures: [], health: null, preferences: PREFS });
  const s = renderHook(Page, { onBack() {} });
  try {
    await reply(pending('get', '/api/consents/client/overview')[0], row(3, 1));
    s.render();
    button(s.result, /Informativa privacy/).props.onClick();
    s.render();
    assert.equal(s.result.props.id, 3);
    s.result.props.onOutdated();
    await reply(pending('get', '/api/consents/client/overview')[1], row(8, 2));
    s.render();
    button(s.result, /Informativa privacy/).props.onClick();
    s.render();
    assert.equal(s.result.props.id, 8);
  } finally { s.unmount(); }
});
