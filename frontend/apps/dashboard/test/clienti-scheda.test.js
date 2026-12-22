// Scheda cliente: il PUT porta solo i campi cambiati e i consensi mostrano
// solo le date che il server ha registrato (caccia ai bug del 22/09/2026:
// 14-05, 06-10, 14-14; contratto C15).
//
// Prima ogni salvataggio rimandava l'intera copia letta all'apertura: la
// cliente revocava il marketing dall'app, la reception cambiava un'etichetta
// o correggeva il nome e il marketing tornava attivo, con la data della
// revoca cancellata.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { clientChanges, consentStamp, exclusiveBadge } from '../src/sections/clienti/helpers.js';
import { find, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: NewClientModal } = await loadComponent('apps/dashboard/src/sections/clienti/modals/NewClientModal.jsx');

/* La scheda come l'ha letta la reception aprendo «Modifica». */
const opened = {
  id: 7,
  first_name: 'Maria',
  last_name: 'Rossi',
  phone: '+393331234567',
  email: '',
  wa: true,
  lang: 'it',
  categories: [{ id: 3, name: 'VIP' }, { id: 5, name: 'Colore' }],
  gender: 'female',
  birthday: '--03-15',
  origin: 'Instagram',
  since: '2021-05-10',
  deposit_always: false,
  whatsapp_reminders: true,
  consents: { privacy: true, marketing: true, marketing_at: '2026-01-10T09:00:00+01:00' },
  reliability: 92,
  is_active: true,
};

/* I valori del modulo come li costruisce NewClientModal. */
const form = (patch = {}) => ({
  first_name: 'Maria', last_name: 'Rossi', phone: '+393331234567', wa: true,
  email: '', lang: 'it', category_ids: [5, 3], gender: 'female', birthday: '--03-15',
  origin: 'Instagram', since: '2021-05-10', deposit_always: false, whatsapp_reminders: true,
  ...patch,
});

test('modulo non toccato: nessun campo da mandare (anche con le etichette in altro ordine)', () => {
  assert.deepEqual(clientChanges(opened, form()), {});
});

test('corretto solo il nome: parte solo il nome, mai consensi, lingua o promemoria', () => {
  const body = clientChanges(opened, form({ first_name: 'Marta' }));
  assert.deepEqual(body, { first_name: 'Marta' });
  for (const k of ['consents', 'lang', 'whatsapp_reminders', 'is_active', 'reliability']) {
    assert.equal(k in body, false, `${k} non deve viaggiare`);
  }
});

test('i consensi non partono mai dal modulo anagrafica, nemmeno se qualcuno li passa', () => {
  const body = clientChanges(opened, { ...form(), consents: { marketing: true } });
  assert.deepEqual(body, {});
});

test('svuotare compleanno e «cliente dal» manda null, cambiare le etichette manda la lista', () => {
  assert.deepEqual(
    clientChanges(opened, form({ birthday: null, since: null, category_ids: [3] })),
    { birthday: null, since: null, category_ids: [3] },
  );
});

test('i campi vuoti della scheda (null, assenti) valgono come i vuoti del modulo', () => {
  const sparse = { id: 8, first_name: 'Anna', phone: '+393330000000', categories: [] };
  const same = {
    first_name: 'Anna', last_name: '', phone: '+393330000000', wa: false, email: '', lang: 'it',
    category_ids: [], gender: '', birthday: null, origin: '', since: null,
    deposit_always: false, whatsapp_reminders: false,
  };
  assert.deepEqual(clientChanges(sparse, same), {});
  assert.deepEqual(clientChanges(sparse, { ...same, email: 'anna@example.com' }), { email: 'anna@example.com' });
});

test('consenso dato con la data del server: si mostra', () => {
  assert.deepEqual(
    consentStamp({ privacy: true, privacy_at: '2026-09-20T10:15:00+02:00' }, 'privacy'),
    { kind: 'given', at: '2026-09-20T10:15:00+02:00' },
  );
});

test('consenso revocato: si mostra la revoca, non la vecchia data di concessione', () => {
  const cs = { marketing: false, marketing_at: '', marketing_revoked_at: '2026-09-21T18:02:00+02:00' };
  assert.deepEqual(consentStamp(cs, 'marketing'), { kind: 'revoked', at: '2026-09-21T18:02:00+02:00' });
  // dati di prima della correzione: la revoca lasciava `marketing_at` e basta
  assert.equal(consentStamp({ marketing: false, marketing_at: '2026-01-10T09:00:00+01:00' }, 'marketing'), null);
});

test('nessuna data registrata (o illeggibile): nessuna promessa', () => {
  assert.equal(consentStamp({ card_charge: true }, 'card_charge'), null);
  assert.equal(consentStamp({ privacy: true, privacy_at: 'ieri' }, 'privacy'), null);
  assert.equal(consentStamp(undefined, 'privacy'), null);
});

/* La Exclusive Card in testata: la scadenza si vedeva solo nel Portafoglio
 * (Beauty Boutique, 11/2026). */
test('Exclusive Card in testata: niente senza iscrizione, poi attiva, in scadenza o scaduta', () => {
  const t = (it) => it;
  assert.equal(exclusiveBadge(null, t, 'it'), null);
  assert.deepEqual(exclusiveBadge({ expires_on: '2027-05-10', active: true, days_left: 165 }, t, 'it'),
    { tone: 'ok', text: 'Exclusive Card fino al 10 mag 2027' });
  assert.equal(exclusiveBadge({ expires_on: '2026-12-20', active: true, days_left: 24 }, t, 'it').tone, 'warn');
  assert.equal(exclusiveBadge({ expires_on: '2026-12-20', active: true, days_left: 24 }, t, 'it').text, 'Exclusive Card scade il 20 dic 2026');
  assert.deepEqual(exclusiveBadge({ expires_on: '2026-10-01', active: false, days_left: -56 }, t, 'it'),
    { tone: 'off', text: 'Exclusive Card scaduta il 1 ott 2026' });
});

test('la prima nota che non si salva resta a video, con «Riprova» (11-18 della revisione del 22/12/2026)', async () => {
  installDom();
  const sofia = { id: 31, full_name: 'Sofia Ricci' };
  let down = true;
  const sent = [];
  globalThis.__api = {
    post: async (url, body) => {
      sent.push([url, body.text ?? body.first_name]);
      if (url === '/api/clients/') return sofia;
      if (down) throw new globalThis.__ApiError(0, 'Errore di rete');
      return { id: 1 };
    },
  };
  globalThis.__dash = { t: (it) => it, lang: 'it', clientCategories: [], fireToast: spy(), setSelClient: spy(), setTab: spy(), tab: 'agenda', openModal: spy() };
  const props = { onClose: spy(), onSaved: spy() };
  const m = mount(NewClientModal, props);
  const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); m.render(); };
  const write = (type, value, ok = () => true) => { find(m.tree, (el) => el.type === type && ok(el.props)).props.onChange({ target: { value } }); m.render(); };
  const button = (label) => find(m.tree.props.foot, (el) => el.type === 'button' && textOf(el).includes(label)).props;
  write('input', 'Sofia', (p) => p.autoFocus);
  write('textarea', 'Allergica all’acetone');
  button('Crea cliente').onClick();
  await settle();
  assert.equal(m.tree.props.title, 'La nota non è stata salvata');
  assert.equal(find(m.tree, (el) => el.type === 'textarea').props.value, 'Allergica all’acetone');
  assert.equal(props.onClose.calls.length, 0);
  down = false;
  button('Riprova').onClick();
  await settle();
  assert.deepEqual(sent, [['/api/clients/', 'Sofia'], ['/api/clients/31/notes', 'Allergica all’acetone'], ['/api/clients/31/notes', 'Allergica all’acetone']]);
  assert.deepEqual([props.onSaved.calls, props.onClose.calls.length, globalThis.__dash.setSelClient.calls], [[[sofia]], 1, [[31]]]);
  m.unmount();
});

test('senza la nota si può andare avanti: la scheda c’è già e non se ne crea un’altra (11-18)', async () => {
  installDom();
  const sofia = { id: 31, full_name: 'Sofia Ricci' };
  const created = [];
  globalThis.__api = { post: async (url, body) => { if (url !== '/api/clients/') throw new globalThis.__ApiError(0, 'Errore di rete'); created.push(body.first_name); return sofia; } };
  globalThis.__dash = { t: (it) => it, lang: 'it', clientCategories: [], fireToast: spy(), setSelClient: spy(), setTab: spy(), tab: 'agenda', openModal: spy() };
  const props = { onClose: spy(), afterSave: 'book' };
  const m = mount(NewClientModal, props);
  find(m.tree, (el) => el.type === 'input' && el.props.autoFocus).props.onChange({ target: { value: 'Sofia' } });
  m.render();
  find(m.tree, (el) => el.type === 'textarea').props.onChange({ target: { value: 'Preferisce Marta' } });
  m.render();
  find(m.tree.props.foot, (el) => el.type === 'button' && textOf(el).includes('Crea cliente')).props.onClick();
  for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r));
  m.render();
  m.tree.props.onClose();                 // anche la «x»: la prenotazione prosegue con lei
  assert.deepEqual([created, props.onClose.calls.length], [['Sofia'], 1]);
  assert.deepEqual(globalThis.__dash.openModal.calls, [['newappt', { prefill: { clientId: 31, clientName: 'Sofia Ricci' } }]]);
  m.unmount();
});
