// Moduli e consensi nella dashboard: il contratto con /api/consents, le regole
// pure della scheda «Moduli e salute» (consents.js) e dell'editor dei moduli
// (consentDocs.js), e l'avviso nel dettaglio della visita (ConsentAlert vero,
// montato con test/grid-harness.mjs): senza moduli né dichiarazione non
// compare niente.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { clientConsentsApi, consentDocsApi, consentSettingsApi } from '../src/api/consents.js';
import { getClientConsents, getConsentCheck } from '../src/sections/agenda/agendaApi.js';
import {
  docStatus, docStatusMeta, docText, eventSentence, formsTabVisible, healthAlerts, signerOf, healthBody, healthForm, revokeConsequence, signBlocker,
  signBody, signatureImageSrc, sourceLabel, visitAlerts, withdrawnNote,
} from '../src/sections/clienti/consents.js';
import {
  appOffNotice, appSwitches, changesSignedText, docBody, docForm, docProblems, emptyDocForm, listState, versionNotice,
} from '../src/sections/impostazioni/consentDocs.js';
import { find, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const t = (it) => it;
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };

/* ---- contratto con il server --------------------------------------------- */

test('le chiamate di /api/consents: percorso, metodo e corpo come li vuole il server', () => {
  const calls = [];
  const rec = (method) => (path, a, b) => { calls.push([method, path, a, b]); return 'ok'; };
  globalThis.__api = { get: rec('GET'), post: rec('POST'), put: rec('PUT'), del: rec('DELETE'), patch: rec('PATCH'), postForm: rec('POSTFORM') };
  const B = { x: 1 };
  consentDocsApi.list();
  consentDocsApi.list({ archived: true });
  consentDocsApi.get(5);
  consentDocsApi.versions(5);
  consentDocsApi.create(B);
  consentDocsApi.update(5, B);
  consentDocsApi.remove(5);
  clientConsentsApi.get(7);
  clientConsentsApi.signature(7, 3);
  clientConsentsApi.sign(7, B);
  clientConsentsApi.revoke(7, 3, B);
  clientConsentsApi.updateHealth(7, B);
  clientConsentsApi.healthRevisions(7);
  clientConsentsApi.updatePreferences(7, B);
  getConsentCheck(41);
  getClientConsents(7);
  consentSettingsApi.get();
  consentSettingsApi.update(B);
  assert.deepEqual(calls, [
    ['GET', '/api/consents/documents', undefined, undefined],
    ['GET', '/api/consents/documents', { params: { archived: true } }, undefined],
    ['GET', '/api/consents/documents/5', undefined, undefined],
    ['GET', '/api/consents/documents/5/versions', undefined, undefined],
    ['POST', '/api/consents/documents', B, undefined],
    ['PUT', '/api/consents/documents/5', B, undefined],
    ['DELETE', '/api/consents/documents/5', undefined, undefined],
    ['GET', '/api/consents/clients/7', undefined, undefined],
    ['GET', '/api/consents/clients/7/signatures/3', undefined, undefined],
    ['POST', '/api/consents/clients/7/signatures', B, undefined],
    ['POST', '/api/consents/clients/7/signatures/3/revoke', B, undefined],
    ['PUT', '/api/consents/clients/7/health', B, undefined],
    ['GET', '/api/consents/clients/7/health/revisions', undefined, undefined],
    ['PUT', '/api/consents/clients/7/preferences', B, undefined],
    ['GET', '/api/consents/appointments/41/check', undefined, undefined],
    ['GET', '/api/consents/clients/7', undefined, undefined],
    ['GET', '/api/consents/settings', undefined, undefined],
    ['PUT', '/api/consents/settings', B, undefined],
  ]);
});

/* ---- scheda «Moduli e salute» -------------------------------------------- */

test('«Moduli e salute» solo per chi ha il permesso Clienti', () => {
  assert.equal(formsTabVisible((scope) => scope === 'clients'), true);
  assert.equal(formsTabVisible((scope) => scope === 'agenda'), false);
  assert.equal(formsTabVisible(undefined), false);
});

test('lo stato della cliente rispetto a un modulo', () => {
  assert.equal(docStatusMeta('signed', t).label, 'Firmato');
  assert.equal(docStatusMeta('outdated', t).label, 'Da rinnovare');
  assert.equal(docStatusMeta('missing', t).label, 'Da firmare');
});

test('firmato e poi tolto dalla scheda o dall’app: lo stato lo dice e il modulo si ripropone', () => {
  // 07-08 della revisione del 22/12/2026
  const off = { status: 'signed', consent_withdrawn: true, consent_withdrawn_at: '2026-03-03T09:00:00+01:00' };
  assert.equal(docStatus({ status: 'signed', consent_withdrawn: false }), 'signed');
  assert.equal(docStatus(off), 'withdrawn');
  assert.equal(docStatusMeta(docStatus(off), t).label, 'Consenso tolto');
  assert.equal(withdrawnNote(off, t, 'it'), 'firmato, poi consenso tolto il 3 mar 2026');
  assert.equal(withdrawnNote({ ...off, consent_withdrawn_at: null }, t, 'it'), 'firmato, poi consenso tolto');
  assert.equal(withdrawnNote({ status: 'signed' }, t, 'it'), '');
  // una versione vecchia resta «Da rinnovare»
  assert.equal(docStatus({ ...off, status: 'outdated' }), 'outdated');
});

test('in evidenza solo ciò che conta per il trattamento', () => {
  assert.deepEqual(healthAlerts(null, t), []);
  const h = { allergies: ' Nichel ', sensitivities: '', contraindications: 'Pacemaker', medications: 'Antistaminici', pregnancy: 'no', notes: 'x' };
  assert.deepEqual(healthAlerts(h, t).map((a) => [a.field, a.text]), [['allergies', 'Nichel'], ['contraindications', 'Pacemaker']]);
  assert.deepEqual(healthAlerts({ ...h, allergies: '', contraindications: '', pregnancy: 'breastfeeding' }, t).map((a) => a.text), ['In allattamento']);
});

test('la dichiarazione si salva con i soli campi cambiati e la data della copia', () => {
  const saved = { allergies: 'Nichel', sensitivities: '', contraindications: '', medications: '', pregnancy: '', notes: '', updated_at: '2026-12-01T10:00:00.000Z' };
  const form = healthForm(saved);
  assert.equal(healthBody(form, saved), null, 'niente cambiato, niente da mandare');
  assert.deepEqual(healthBody({ ...form, allergies: 'Nichel, lattice ', pregnancy: 'pregnant' }, saved),
    { allergies: 'Nichel, lattice', pregnancy: 'pregnant', expected_updated_at: '2026-12-01T10:00:00.000Z' });
  // la prima dichiarazione: nessuna copia da proteggere
  assert.deepEqual(healthBody({ ...healthForm(null), allergies: 'Nichel' }, null), { allergies: 'Nichel' });
});

test('la firma: cosa manca, e il corpo che parte', () => {
  const doc = { id: 3, requires_signature: true };
  assert.equal(signBlocker({ document: null }, t), 'Scegli il modulo da firmare');
  assert.equal(signBlocker({ document: doc, channel: 'tablet', valid: false }, t), 'Manca la firma: firma nel riquadro');
  assert.equal(signBlocker({ document: doc, channel: 'tablet', valid: true }, t), '');
  // su carta la firma è sul foglio: serve la conferma dello staff
  assert.equal(signBlocker({ document: doc, channel: 'paper', valid: false, accepted: false }, t), 'Conferma che il modulo cartaceo è firmato');
  assert.equal(signBlocker({ document: doc, channel: 'paper', accepted: true }, t), '');
  assert.equal(signBlocker({ document: { id: 4, requires_signature: false }, channel: 'staff', accepted: false }, t), 'Spunta la conferma di accettazione');

  assert.deepEqual(signBody({ document: doc, channel: 'tablet', lang: 'en', signerName: ' Sofia ', png: 'data:image/png;base64,AA', accepted: false, appointmentId: 41 }),
    { document_id: 3, channel: 'tablet', lang: 'en', signer_name: 'Sofia', accepted: false, signature_png: 'data:image/png;base64,AA', appointment_id: 41 });
  // l'impronta del testo mostrato parte con la firma (409 se il modulo è cambiato nel frattempo)
  assert.equal(signBody({ document: { ...doc, content_hash: 'abc' }, channel: 'tablet', png: 'x' }).content_hash, 'abc');
  // su carta il disegno non parte, anche se c'è
  assert.equal('signature_png' in signBody({ document: doc, channel: 'paper', png: 'data:image/png;base64,AA', accepted: true }), false);
});

test('l’immagine della firma si chiede all’API, non alla dashboard', () => {
  // il server la dà relativa: in produzione dashboard e API stanno su due domini
  assert.equal(signatureImageSrc({ image_url: '/media/consent_signatures/1/7/a.png?t=abc' }),
    'http://localhost:8000/media/consent_signatures/1/7/a.png?t=abc');
  assert.equal(signatureImageSrc({ image_url: null }), null);
  assert.equal(signatureImageSrc(null), null);
});

test('la conferma della revoca dice cosa succede ai consensi della scheda', () => {
  assert.match(revokeConsequence({ document_kind: 'marketing' }, t), /consenso marketing/);
  assert.match(revokeConsequence({ document_kind: 'privacy' }, t), /consenso privacy della scheda/);
  const informed = revokeConsequence({ document_kind: 'informed' }, t);
  assert.match(informed, /Non si annulla/);
  assert.doesNotMatch(informed, /marketing|privacy/);
});

test('il testo nella lingua della cliente, con l’italiano come ripiego', () => {
  const doc = { title_it: 'Consenso', title_en: 'Consent', body_it: 'Testo', body_en: '  ', warnings_it: 'Sole', warnings_en: '' };
  assert.deepEqual(docText(doc, 'en'), { title: 'Consent', body: 'Testo', warnings: 'Sole' });
  assert.deepEqual(docText(doc, 'it'), { title: 'Consenso', body: 'Testo', warnings: 'Sole' });
});

test('il registro dei consensi in parole', () => {
  assert.equal(eventSentence({ kind: 'channel', channel: 'sms', granted: false }, t, 'it'), 'Marketing via SMS revocato');
  assert.equal(eventSentence({ kind: 'marketing', granted: true }, t, 'it'), 'Consenso marketing concesso');
  assert.equal(eventSentence({ kind: 'document', granted: true, document_title_it: 'Privacy' }, t, 'it'), 'Firmato «Privacy»');
  assert.equal(sourceLabel('', t), 'Scheda cliente o modulo contatti');
  assert.equal(sourceLabel('app', t), 'App cliente');
  // le righe nuove del registro: flag privacy, promemoria, modulo contatti
  assert.equal(eventSentence({ kind: 'privacy', granted: true }, t, 'it'), 'Informativa privacy accettata');
  assert.equal(eventSentence({ kind: 'reminders', granted: false }, t, 'it'), 'Promemoria WhatsApp disattivati');
  assert.equal(sourceLabel('form', t), 'Modulo contatti');
});

test('gli avvisi della visita: vuoti senza moduli né allergie', () => {
  assert.deepEqual(visitAlerts(null, [], t, 'it'), { consents: [], health: [] });
  assert.deepEqual(visitAlerts({ missing: [], has_alerts: false, health: null }, [], t, 'it'), { consents: [], health: [] });
  const check = {
    missing: [{ document_id: 9, title_it: 'Laser', title_en: '', version: 2, status: 'outdated', service_ids: [3] }],
    has_alerts: true,
    health: { allergies: 'Nichel', sensitivities: '', contraindications: '', pregnancy: '' },
  };
  const out = visitAlerts(check, [{ id: 3, name_it: 'Epilazione laser' }], t, 'it');
  assert.deepEqual(out.consents, [{ id: 9, text: "«Laser» da rinnovare: c'è una versione nuova", services: 'Epilazione laser' }]);
  assert.deepEqual(out.health.map((a) => a.text), ['Nichel']);
});

/* ---- editor dei moduli ---------------------------------------------------- */

test('un modulo nuovo si manda intero; uno esistente con i soli campi cambiati', () => {
  const form = { ...emptyDocForm(), title_it: ' Privacy ', body_it: 'Testo', service_ids: [3] };
  assert.equal(docProblems(emptyDocForm(), t), 'Scrivi il titolo del modulo');
  assert.equal(docProblems({ ...emptyDocForm(), title_it: 'A' }, t), 'Scrivi il testo del modulo');
  assert.equal(docProblems(form, t), '');
  assert.equal(docBody(form, null).title_it, 'Privacy');

  const original = { id: 5, version: 1, kind: 'informed', title_it: 'Laser', title_en: '', body_it: 'Testo', body_en: '', warnings_it: '', warnings_en: '', requires_signature: true, service_ids: [3, 4], signatures_count: 2 };
  const same = docForm(original);
  assert.equal(docBody(same, original), null);
  // servizi nello stesso insieme ma in ordine diverso: non è un cambio
  assert.equal(docBody({ ...same, service_ids: [4, 3] }, original), null);
  const onlyServices = docBody({ ...same, service_ids: [3] }, original);
  assert.deepEqual(onlyServices, { service_ids: [3] });
  assert.equal(changesSignedText(onlyServices), false, 'i servizi non sono il testo firmato');
  const text = docBody({ ...same, warnings_it: 'Niente sole' }, original);
  assert.deepEqual(text, { warnings_it: 'Niente sole' });
  assert.equal(changesSignedText(text), true);
});

test('gli interruttori dell’app: spenti finché non si sa; la salute vale solo con l’app accesa', () => {
  assert.deepEqual(appSwitches(null), { app: false, health: false });
  assert.deepEqual(appSwitches({ app_enabled: false, app_health: true }), { app: false, health: false });
  assert.deepEqual(appSwitches({ app_enabled: true, app_health: true }), { app: true, health: true });
});

test('moduli in uso e app spenta: l’avviso che si firmano solo in salone', () => {
  const docs = [{ id: 1, is_active: true }];
  assert.equal(appOffNotice(null, docs, t), '', 'impostazioni non ancora lette');
  assert.equal(appOffNotice({ app_enabled: true }, docs, t), '');
  assert.equal(appOffNotice({ app_enabled: false }, [], t), '', 'nessun modulo: niente da dire');
  assert.equal(appOffNotice({ app_enabled: false }, [{ id: 2, is_active: false }], t), '');
  assert.equal(appOffNotice({ app_enabled: false }, 'error', t), '');
  assert.match(appOffNotice({ app_enabled: false }, docs, t), /si firmano solo in salone/);
});

test('l’elenco dei moduli non caricato non diventa «Nessun modulo»', () => {
  assert.equal(listState(null), 'loading');
  assert.equal(listState('error'), 'error');
  assert.equal(listState([]), 'empty');
  assert.equal(listState([{ id: 1 }]), 'list');
});

test('l’avviso della versione nuova solo per i moduli già firmati', () => {
  assert.equal(versionNotice({ version: 1, signatures_count: 0 }, t), '');
  assert.match(versionNotice({ version: 2, signatures_count: 4 }, t), /versione 3/);
});

/* ---- l'avviso nel dettaglio della visita (componente vero) ----------------- */

const { default: ConsentAlert } = await loadComponent('apps/dashboard/src/sections/agenda/modals/detail/ConsentAlert.jsx', {
  stubs: ['SignModal.jsx'],
});
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

function setupAlert(check) {
  installDom();
  globalThis.__api = { get: spy(Promise.resolve(check)) };
  globalThis.__dash = { t, lang: 'it', services: [{ id: 3, name_it: 'Laser' }], hasScope: () => true, fireToast: spy() };
  const m = mount(ConsentAlert, { appt: { id: 41, updated_at: 'x', client: { id: 7, full_name: 'Maria Russo' } } });
  mounted.push(m);
  return m;
}

test('senza moduli né dichiarazione l’avviso non compare', async () => {
  const m = setupAlert({ missing: [], has_alerts: false, health: null });
  await flush(); m.render();
  assert.equal(globalThis.__api.get.calls[0][0], '/api/consents/appointments/41/check');
  assert.equal(textOf(m.tree), '');
});

test('consenso da firmare e allergie dichiarate compaiono, con «Fai firmare»', async () => {
  const m = setupAlert({
    missing: [{ document_id: 9, title_it: 'Consenso laser', version: 1, status: 'missing', service_ids: [3] }],
    has_alerts: true,
    health: { allergies: 'Nichel', sensitivities: '', contraindications: '', pregnancy: '' },
  });
  await flush(); m.render();
  const text = textOf(m.tree);
  assert.match(text, /«Consenso laser» non firmato/);
  assert.match(text, /Laser/);
  assert.match(text, /Nichel/);
  assert.ok(find(m.tree, (el) => el.type === 'button' && textOf(el).includes('Fai firmare')));
});

test('«Fai firmare» dal dettaglio della visita apre il modulo nella lingua della cliente', async () => {
  installDom();
  const check = {
    missing: [{ document_id: 9, title_it: 'Consenso laser', version: 1, status: 'missing', service_ids: [3] }],
    has_alerts: false, health: null,
  };
  const replies = {
    '/api/consents/appointments/41/check': check,
    '/api/consents/clients/7': { documents: [{ document_id: 9, status: 'missing' }], health: { declared: false } },
    '/api/clients/7': { id: 7, full_name: 'Mary Russo', lang: 'en' },
  };
  globalThis.__api = { get: spy((path) => Promise.resolve(replies[path])) };
  globalThis.__dash = { t, lang: 'it', services: [{ id: 3, name_it: 'Laser' }], hasScope: () => true, fireToast: spy() };
  const m = mount(ConsentAlert, { appt: { id: 41, updated_at: 'x', client: { id: 7, full_name: 'Mary Russo' } } });
  mounted.push(m);
  await flush(); m.render();
  find(m.tree, (el) => el.type === 'button' && textOf(el).includes('Fai firmare')).props.onClick();
  await flush(); m.render();
  const modal = find(m.tree, (el) => el.type?.name === 'SignModal');
  assert.ok(modal, 'il modulo da firmare si apre');
  assert.deepEqual(modal.props.client, { id: 7, full_name: 'Mary Russo', lang: 'en' });
  assert.equal(modal.props.documentId, 9);
});

test('la scheda «Moduli e salute» fa firmare di nuovo chi ha tolto il consenso', async () => {
  const { default: ModuliTab } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/ModuliTab.jsx', {
    stubs: ['SignModal.jsx', 'DkModal.jsx', 'DkConfirm.jsx'],
  });
  installDom();
  const row = (id, more) => ({ document_id: id, kind: 'marketing', title_it: `Modulo ${id}`, version: 1, status: 'signed', service_ids: [], consent_withdrawn: false, ...more });
  globalThis.__api = { get: spy(Promise.resolve({
    documents: [row(1), row(2, { consent_withdrawn: true, consent_withdrawn_at: '2026-03-03T09:00:00+01:00' })],
    signatures: [], health: { declared: false },
  })) };
  globalThis.__dash = { t, lang: 'it', hasScope: () => true, fireToast: spy() };
  const m = mount(ModuliTab, { c: { id: 7, full_name: 'Maria Russo', lang: 'it' } });
  mounted.push(m);
  await flush(); m.render();
  assert.match(textOf(m.tree), /Modulo 1Consenso marketing · v1FirmatoModulo 2/);
  assert.match(textOf(m.tree), /Modulo 2Consenso marketing · v1 · firmato, poi consenso tolto il 3 mar 2026Consenso toltoFai firmare/);
});

test('chi firma: la lingua dalla scheda completa, l’italiano se non c’è', () => {
  assert.deepEqual(signerOf({ id: 7, full_name: 'Mary' }, { id: 7, lang: 'en' }), { id: 7, full_name: 'Mary', lang: 'en' });
  assert.deepEqual(signerOf({ id: 7, full_name: 'Mary' }, null), { id: 7, full_name: 'Mary', lang: 'it' });
});
