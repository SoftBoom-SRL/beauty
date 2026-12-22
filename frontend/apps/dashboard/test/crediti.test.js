// Trattamenti già pagati (15/10): regalo, pagato in anticipo dalla cliente,
// sedute di un pacchetto. Ovunque compariva «Regalo» — giorno, settimana,
// mese, anteprima, dettaglio, nuova prenotazione, scheda cliente, Promozioni —
// una cliente col pacchetto da cinque manicure risultava «Regalo», e al banco
// non si sapeva quante sedute le restavano. Qui le etichette (fedelta/credits.js),
// la maschera della gift card (fedelta/giftCardForm.js), i pacchetti a listino
// (servizi/packages.js) e i pezzi dell'agenda che le mostrano.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isoAtMin, parseISO, setSalonTz, toDateStr, todayStr } from '@youty/shared';
import {
  canTopUpCard, creditIcon, creditKind, creditLabel, creditOrigin, creditTitle, creditsTitle, giverName, isOwnCredit, ownsCredit,
  sessionsLabel, sessionsLeftText, splitClientCredits,
} from '../src/sections/fedelta/credits.js';
import { MAX_SESSIONS, giftCardMissing, giftCardPayload, giftCardValueCents } from '../src/sections/fedelta/giftCardForm.js';
import { sessionsText, validityDaysPayload, validityLabel } from '../src/sections/servizi/packages.js';
import { usableGiftCards } from '../src/sections/agenda/modals/rules.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

setSalonTz('Europe/Rome');
const t = (it) => it;
const en = (it, en_) => en_;
const MARIA = 7;

// Le carte come le mandano agenda (`appt.gifts`) ed elenco di Promozioni.
const pacchetto = {
  gift_card_id: 31, code: 'PACC1234ABCD', service_id: 3, service_name: 'Manicure', balance: '90.00',
  from_name: '', kind: 'package', sessions_total: 5, sessions_left: 3, session_value: '30.00',
  package_name: 'Mani perfette', expires_at: '2027-01-15T22:59:00Z',
};
const giaPagato = { ...pacchetto, gift_card_id: 32, code: 'PREP1234ABCD', kind: 'prepaid', sessions_total: 1, sessions_left: 1, package_name: '', balance: '40.00', expires_at: null };
const regalo = { ...giaPagato, gift_card_id: 33, code: 'GIFT1234ABCD', kind: 'gift', from_name: 'Carla Ricci' };

test('tre tipi con tre icone; senza `kind` (server di prima) è un regalo', () => {
  assert.deepEqual([pacchetto, giaPagato, regalo].map(creditKind), ['package', 'prepaid', 'gift']);
  assert.deepEqual([pacchetto, giaPagato, regalo].map(creditIcon), ['box', 'wallet', 'gift']);
  assert.equal(creditKind({ code: 'X' }), 'gift');
  assert.equal(creditKind({ kind: 'abbonamento' }), 'gift');
});

test('le sedute: rimaste su totali, e nessuna parola per la carta da una seduta', () => {
  assert.equal(sessionsLabel(pacchetto, t), '3/5 sedute');
  assert.equal(sessionsLabel(giaPagato, t), '');
  assert.equal(sessionsLabel({ sessions_total: 1, sessions_left: 1 }, t, { always: true }), '1/1 seduta');
  assert.equal(sessionsLabel(pacchetto, en), '3/5 sessions');
  assert.equal(sessionsLeftText(pacchetto, t), '3 sedute rimaste su 5');
  assert.equal(sessionsLeftText({ ...pacchetto, sessions_left: 1 }, t), '1 seduta rimasta su 5');
  assert.equal(sessionsLeftText(pacchetto, en), '3 of 5 sessions left');
});

test('«Regalo · da X», «Già pagato», «Pacchetto · N/M sedute»', () => {
  assert.equal(creditLabel(regalo, t), 'Regalo · da Carla Ricci');
  assert.equal(creditLabel(giaPagato, t), 'Già pagato');
  assert.equal(creditLabel(pacchetto, t), 'Pacchetto · 3/5 sedute');
  // un pacchetto da una seduta la dice lo stesso; un già pagato a sedute le aggiunge
  assert.equal(creditLabel({ ...pacchetto, sessions_total: 1, sessions_left: 1 }, t), 'Pacchetto · 1/1 seduta');
  assert.equal(creditLabel({ ...giaPagato, sessions_total: 3, sessions_left: 2 }, t), 'Già pagato · 2/3 sedute');
  // il nome di chi regala si può accorciare, o togliere dove sta già accanto
  assert.equal(creditLabel(regalo, t, { from: 'Carla' }), 'Regalo · da Carla');
  assert.equal(creditLabel(regalo, t, { withFrom: false }), 'Regalo');
  assert.equal(creditLabel({ ...regalo, from_name: '' }, t), 'Regalo');
  assert.equal(creditLabel(pacchetto, en), 'Package · 3/5 sessions');
});

test('da dove viene e la descrizione intera (tooltip, anteprima)', () => {
  assert.equal(creditOrigin(pacchetto, t), 'Pacchetto «Mani perfette»');
  assert.equal(creditOrigin(giaPagato, t), 'Pagato in anticipo');
  assert.equal(creditOrigin(regalo, t), 'Regalo da Carla Ricci');
  assert.equal(
    creditTitle(pacchetto, t, 'it'),
    'Manicure · Pacchetto «Mani perfette» · 3 sedute rimaste su 5 · residuo €90,00 · scade il 15/01/2027 · PACC1234ABCD',
  );
  // il codice mascherato (C21) non si mostra come codice da usare
  assert.equal(creditTitle({ ...giaPagato, code: '••••ABCD' }, t, 'it'), 'Manicure · Pagato in anticipo · residuo €40,00');
  // senza lingua (i blocchi della griglia hanno solo `t`) vale quella di t
  assert.match(creditTitle(pacchetto, en, null, { code: false }), /^Manicure · Package «Mani perfette» · 3 of 5 sessions left · left €90\.00 · expires /);
  assert.equal(creditsTitle([regalo, giaPagato], t, 'it', { code: false }).split('\n').length, 2);
});

test('chi l’ha regalata: mai la cliente stessa', () => {
  // dall'elenco di Promozioni (senza from_name): conta chi l'ha comprata
  const card = { buyer_client_id: 9, buyer_name: 'Carla Ricci', recipient_client_id: MARIA };
  assert.equal(giverName(card, MARIA), 'Carla Ricci');
  assert.equal(giverName({ ...card, buyer_client_id: MARIA, buyer_name: 'Maria Russo' }, MARIA), '');
  // dall'agenda il server l'ha già deciso
  assert.equal(giverName({ ...card, from_name: '' }, MARIA), '');
});

test('la scheda cliente: i suoi trattamenti da fare in cima, esauriti e scaduti a parte', () => {
  const now = Date.parse('2026-10-15T10:00:00Z');
  const base = { gift_service_id: 3, gift_service_name: 'Manicure', payment_status: 'paid', status: 'active', recipient_client_id: MARIA, buyer_client_id: MARIA, recipient_name: 'Maria Russo' };
  const cards = [
    { ...base, id: 1, expires_at: null },                                            // senza scadenza: in fondo
    { ...base, id: 2, expires_at: '2026-11-01T22:59:00Z' },                          // scade prima: in cima
    { ...base, id: 3, status: 'redeemed' },                                          // esaurito
    { ...base, id: 4, expires_at: '2026-10-01T21:59:00Z' },                          // scaduto (attivo a database)
    { ...base, id: 5, gift_service_id: null },                                       // carta a importo
    { ...base, id: 6, recipient_client_id: 12, recipient_name: 'Giulia' },           // regalo per un'altra
    { ...base, id: 7, recipient_client_id: null, recipient_name: '' },               // comprato per sé
  ];
  const { open, closed, others } = splitClientCredits(cards, MARIA, now);
  assert.deepEqual(open.map((g) => g.id), [2, 1, 7]);
  assert.deepEqual(closed.map((g) => g.id), [3, 4]);
  assert.deepEqual(others.map((g) => g.id), [5, 6]);
  assert.equal(ownsCredit(cards[6], MARIA), true);
  assert.equal(ownsCredit({ ...cards[6], recipient_name: 'Zia Carla' }, MARIA), false);
});

test('il credito si ricarica, il premio della fedeltà no: il saldo si corregge a tutti e due (03-06)', () => {
  const vip = { gift_service_id: null, payment_status: 'paid', paid_method: 'cash', status: 'active', recipient_client_id: MARIA };
  const both = (g) => [canTopUpCard(g, MARIA), isOwnCredit(g, MARIA)];
  assert.deepEqual(both(vip), [true, true]);
  assert.deepEqual(both({ ...vip, status: 'redeemed' }), [true, true]);
  assert.deepEqual(both({ ...vip, paid_method: 'import' }), [true, true]);
  assert.deepEqual(both({ ...vip, paid_method: 'loyalty' }), [false, true]);
  for (const g of [{ ...vip, gift_service_id: 3 }, { ...vip, payment_status: 'unpaid' }, { ...vip, status: 'cancelled' },
    { ...vip, expires_at: '2020-01-01T00:00:00Z' }, { ...vip, recipient_client_id: 99 }]) {
    assert.deepEqual(both(g), [false, false], JSON.stringify(g));
  }
});

test('nuova prenotazione: un pacchetto in omaggio (saldo zero) copre ancora il servizio', () => {
  const card = (extra) => ({
    id: 1, gift_service_id: 3, payment_status: 'paid', status: 'active', balance: '0.00',
    expires_at: null, recipient_client_id: MARIA, recipient_name: 'Maria Russo', buyer_client_id: MARIA, ...extra,
  });
  assert.deepEqual(usableGiftCards([card({ sessions_left: 4 })], MARIA).map((g) => g.id), [1]);
  // a saldo zero e senza sedute non copre niente (e un server senza sedute resta com'era)
  assert.deepEqual(usableGiftCards([card({ sessions_left: 0 }), card({ id: 2 })], MARIA), []);
});

/* ---- la maschera «Nuova gift card» -------------------------------------- */

const SOFIA = { id: 4, full_name: 'Sofia Ricci' };
const ANNA = { id: 5, full_name: 'Anna Neri' };
const PIEGA = { id: 3, price: '25.00' };
const form = (extra) => ({
  kind: 'gift', type: 'service', value: 50, service: PIEGA, sessions: 3, buyer: ANNA, recipient: SOFIA,
  recipientName: '', byName: false, paid: true, paidMethod: 'card', scheduled: true, deliveryDate: '2026-12-24',
  expiryMonths: 0, canCash: true, canPayLater: true, ...extra,
});

test('il valore di un trattamento è il listino per le sedute', () => {
  assert.equal(giftCardValueCents(form()), 7500);
  assert.equal(giftCardValueCents(form({ type: 'amount', value: 40.5 })), 4050);
  assert.equal(giftCardValueCents(form({ service: null })), 0);
});

test('che cosa manca per salvare, detto e non solo spento', () => {
  assert.deepEqual(giftCardMissing(form(), t), []);
  assert.deepEqual(giftCardMissing(form({ service: null }), t), ['Scegli il trattamento']);
  assert.deepEqual(giftCardMissing(form({ sessions: 0 }), t), [`Le sedute vanno da 1 a ${MAX_SESSIONS}`]);
  assert.deepEqual(giftCardMissing(form({ sessions: MAX_SESSIONS + 1 }), t), [`Le sedute vanno da 1 a ${MAX_SESSIONS}`]);
  assert.deepEqual(giftCardMissing(form({ kind: 'prepaid', recipient: null }), t), ['Scegli la cliente che ha pagato']);
  assert.deepEqual(giftCardMissing(form({ recipient: null }), t), ['Indica chi riceve il regalo']);
  assert.deepEqual(giftCardMissing(form({ recipient: null, byName: true, recipientName: 'Zia Carla' }), t), []);
  assert.deepEqual(giftCardMissing(form({ canCash: false }), t), ['Serve il permesso «vendite» per incassare']);
});

test('«Già pagato»: una cliente sola, acquirente e destinataria, senza consegna', () => {
  const body = giftCardPayload(form({ kind: 'prepaid', buyer: ANNA }));
  assert.deepEqual(body, {
    kind: 'prepaid', value: '75.00', gift_service_id: 3, sessions: 3,
    buyer_client_id: 4, recipient_client_id: 4, recipient_name: 'Sofia Ricci',
    paid: true, paid_method: 'card', delivery_date: null, expires_at: null,
  });
});

test('un regalo resta com’era, con le sedute se è un trattamento', () => {
  assert.deepEqual(giftCardPayload(form({ expiryMonths: 6 }), '2026-08-31'), {
    kind: 'gift', value: '75.00', gift_service_id: 3, sessions: 3,
    buyer_client_id: 5, recipient_client_id: 4, recipient_name: 'Sofia Ricci',
    paid: true, paid_method: 'card', delivery_date: '2026-12-24', expires_at: '2027-02-28T22:59:00.000Z',
  });
  const amount = giftCardPayload(form({ type: 'amount', value: 50, recipient: null, byName: true, recipientName: ' Zia Carla ', paid: false }));
  assert.deepEqual(amount, {
    kind: 'gift', value: '50.00', buyer_client_id: 5, recipient_client_id: null, recipient_name: 'Zia Carla',
    paid: false, paid_method: '', delivery_date: '2026-12-24', expires_at: null,
  });
});

test('credito già esistente (carta VIP del gestionale di prima): pagato senza incasso, solo con «vendite»', () => {
  const vip = form({ kind: 'prepaid', type: 'amount', value: 120, imported: true, paid: true });
  assert.deepEqual(giftCardPayload(vip), {
    kind: 'prepaid', value: '120.00', buyer_client_id: 4, recipient_client_id: 4, recipient_name: 'Sofia Ricci',
    paid: false, paid_method: '', imported: true, delivery_date: null, expires_at: null,
  });
  assert.deepEqual(giftCardMissing(vip, t), []);
  assert.deepEqual(giftCardMissing({ ...vip, canCash: false }, t), ['Serve il permesso «vendite» per importare un credito']);
});

/* ---- i pacchetti a listino ------------------------------------------------ */

test('validità e sedute dei pacchetti', () => {
  assert.equal(validityLabel(90, t), 'Valido 90 giorni dalla vendita');
  assert.equal(validityLabel(1, t), 'Valido 1 giorno dalla vendita');
  assert.equal(validityLabel(null, t), 'Senza scadenza');
  assert.equal(validityLabel(365, en), 'Valid 365 days from purchase');
  assert.equal(sessionsText(5, t), '5 sedute');
  assert.equal(sessionsText(1, t), '1 seduta');
  // il campo vuoto è «senza scadenza»; il server non accetta oltre dieci anni
  assert.equal(validityDaysPayload(''), null);
  assert.equal(validityDaysPayload(0), null);
  assert.equal(validityDaysPayload(180), 180);
  assert.equal(validityDaysPayload(99999), 3650);
});

/* ---- l'agenda: blocchi, anteprima, dettaglio ------------------------------ */

const { default: ItemBlock } = await loadComponent('apps/dashboard/src/sections/agenda/grid/ItemBlock.jsx');
const { default: WeekBlock } = await loadComponent('apps/dashboard/src/sections/agenda/grid/WeekBlock.jsx');
const { default: ApptHoverCard } = await loadComponent('apps/dashboard/src/sections/agenda/grid/ApptHoverCard.jsx');
const { default: ServicesReadOnly } = await loadComponent('apps/dashboard/src/sections/agenda/modals/detail/ServicesReadOnly.jsx');
const { default: ClientMetaBar } = await loadComponent('apps/dashboard/src/sections/agenda/modals/detail/ClientMetaBar.jsx');
const { ApptLine } = await loadComponent('apps/dashboard/src/sections/agenda/month/DayParts.jsx');

const visit = {
  id: 9, client: { id: MARIA, full_name: 'Maria Russo', phone: '' }, client_name: 'Maria Russo', operator_id: 1, status: 'confirmed',
  start: '2026-10-20T10:00:00+02:00', startMin: 600, endMin: 690, deposit_status: 'none', total_price: '75.00',
  items: [
    { id: 1, service_id: 3, service_name: 'Manicure', operator_id: 1, duration_min: 45, price: '40.00' },
    { id: 2, service_id: 4, service_name: 'Piega', operator_id: 1, duration_min: 45, price: '35.00' },
  ],
  gifts: [pacchetto],
};
const iconsOf = (tree) => findAll(tree, (el) => typeof el.type === 'function' && el.props?.name).map((el) => el.props.name);

test('vista giorno: il servizio coperto ha l’icona del suo tipo, l’altro no', () => {
  installDom();
  const block = (item) => ItemBlock({
    block: { item, appt: visit, isFirst: item.id === 1, index: item.id - 1, activeMin: 45, soakMin: 0 },
    startMin: 600, color: '#FDE2E4', t, lang: 'it', canWrite: true, onDown: () => {},
  });
  const covered = block(visit.items[0]);
  const mark = find(covered, (el) => el.props?.role === 'img');
  assert.match(mark.props['aria-label'], /^Manicure · Pacchetto «Mani perfette» · 3 sedute rimaste su 5/);
  assert.ok(iconsOf(covered).includes('box'));
  assert.equal(find(block(visit.items[1]), (el) => el.props?.role === 'img'), null);
});

test('vista giorno: l’aggiuntivo già pagato ha il segno del suo tipo nella sua etichetta «+ Nail art»', () => {
  // l'aggiuntivo non è un blocco (dura 0 minuti): senza il segno nell'etichetta
  // la nail art regalata non si vedrebbe da nessuna parte nella griglia
  installDom();
  const [manicure] = visit.items;
  const nailArt = { id: 5, service_id: 9, service_name: 'Nail art', operator_id: 1, duration_min: 0, soak_min: 0, price: '10.00' };
  const a = { ...visit, items: [manicure, nailArt], gifts: [{ ...regalo, service_id: 9, service_name: 'Nail art' }] };
  const tree = ItemBlock({
    block: { item: manicure, addons: [nailArt], total: 1, appt: a, isFirst: true, index: 0, activeMin: 45, soakMin: 0 },
    startMin: 600, color: '#FDE2E4', t, lang: 'it', canWrite: true, onDown: () => {},
  });
  const label = find(tree, (el) => el.props?.['data-addon'] === 5);
  assert.equal(textOf(label), '+ Nail art');
  const marks = findAll(tree, (el) => el.props?.role === 'img');
  assert.equal(marks.length, 1, 'la manicure non è coperta: un segno solo');
  assert.equal(find(label, (el) => el === marks[0]), marks[0], 'ed è nell’etichetta della nail art');
  assert.match(marks[0].props['aria-label'], /^Nail art · Regalo da Carla Ricci/);
  assert.ok(iconsOf(label).includes('gift'));
});

test('vista settimana e mese: l’icona del tipo, con le sedute nel tooltip', () => {
  installDom();
  const a = { ...visit, gifts: [giaPagato] };
  const week = WeekBlock({ a, colorOf: () => '#C9B8F2', t, canWrite: true, left: 0, width: '100%' });
  const flag = find(week, (el) => el.type === 'span' && /Pagato in anticipo/.test(el.props?.title || ''));
  assert.ok(flag, 'il tooltip dice «Pagato in anticipo»');
  assert.ok(iconsOf(flag).includes('wallet'));
  const line = ApptLine({ a: { ...visit, gifts: [pacchetto] }, color: '#999', t });
  const icon = find(line, (el) => el.props?.role === 'img');
  assert.match(icon.props.title, /Pacchetto «Mani perfette» · 3 sedute rimaste su 5/);
  assert.ok(iconsOf(icon).includes('box'));
});

test('anteprima e dettaglio: «Pacchetto · 3/5 sedute», «Regalo · da Carla Ricci»', () => {
  installDom();
  const hover = ApptHoverCard({ hover: { a: visit, x: 0, y: 0, side: 'right' }, t, lang: 'it', operators: [], colorOf: () => '#999' });
  assert.match(textOf(hover), /Manicure · Pacchetto · 3\/5 sedute/);
  const rows = ServicesReadOnly({ appt: visit, operators: [], t, lang: 'it' });
  const chip = find(rows, (el) => el.type === 'span' && /Pacchetto/.test(el.props?.title || ''));
  assert.equal(textOf(chip), 'Pacchetto · 3/5 sedute');
  const bar = ClientMetaBar({ appt: { ...visit, gifts: [regalo, pacchetto] }, sm: { label: 'Confermato', color: '#000', tint: '#eee' }, t, lang: 'it', openClient: () => {} });
  const chips = findAll(bar, (el) => el.type === 'span' && el.props?.title && /Manicure/.test(el.props.title)).map(textOf);
  assert.deepEqual(chips, ['Regalo · da Carla Ricci', 'Pacchetto · 3/5 sedute']);
});

/* ---- nuova prenotazione: il servizio già pagato col suo nome, prezzo barrato ---- */

const { default: NewApptModal } = await loadComponent('apps/dashboard/src/sections/agenda/modals/NewApptModal.jsx', {
  stubs: ['ClientPicker.jsx'],
  expand: ['BookingShell', 'BookingFoot', 'DateBar', 'ServiceStep', 'TimeStep', 'ManualTime'],
});

const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };

async function drawerWith(cards) {
  installDom();
  const d = parseISO(todayStr());
  d.setDate(d.getDate() + 3);
  const day = toDateStr(d);
  globalThis.__api = {
    get: (url) => {
      if (url === '/api/clients/7') return Promise.resolve({ id: MARIA, full_name: 'Maria Russo' });
      if (url === '/api/marketing/gift-cards') return Promise.resolve({ items: cards });
      return Promise.resolve([]);
    },
    post: () => Promise.resolve({}), put: () => Promise.resolve({}), patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t, lang: 'it', serviceCategories: [], fireToast: spy(), hasScope: () => true, settings: { slot_interval_min: 15 },
    agendaPick: null, setAgendaPick: spy(), setTab: spy(), locationId: null,
    services: [{ id: 3, name_it: 'Manicure', duration_min: 45, soak_min: 0, price: '40.00', category_id: 1 }],
    operators: [{ id: 1, first_name: 'Anna', last_name: 'Neri', initials: 'AN', service_ids: [3] }],
  };
  const m = mount(NewApptModal, {
    prefill: { clientId: MARIA, clientName: 'Maria Russo', serviceIds: [3], date: day, start: isoAtMin(day, 600), operatorId: 1 },
    onClose: spy(), onCreated: spy(),
  });
  await flush(); m.render(); await flush(); m.render();
  return m;
}

const owned = (extra) => ({
  id: 40, code: 'PACC1234ABCD', gift_service_id: 3, gift_service_name: 'Manicure', payment_status: 'paid', status: 'active',
  balance: '0.00', initial_value: '0.00', expires_at: null, buyer_client_id: MARIA, buyer_name: 'Maria Russo',
  recipient_client_id: MARIA, recipient_name: 'Maria Russo', ...extra,
});

test('nuova prenotazione: «Pacchetto · 4/5 sedute» e «Già pagato» col prezzo barrato, «Regalo» da chi l’ha regalato', async () => {
  const chipOf = (m) => find(m.tree, (el) => el.type === 'span' && /^Manicure ·/.test(el.props?.title || ''));
  const priceOf = (m) => find(m.tree, (el) => el.type === 'span' && el.props?.className === 't-num' && textOf(el) === '€40,00');

  // pacchetto in omaggio: saldo zero, quattro sedute su cinque
  let m = await drawerWith([owned({ kind: 'package', sessions_total: 5, sessions_left: 4, package_name: 'Mani perfette' })]);
  assert.equal(textOf(chipOf(m)), 'Pacchetto · 4/5 sedute');
  assert.equal(priceOf(m).props.style.textDecoration, 'line-through');
  m.unmount();

  m = await drawerWith([owned({ kind: 'prepaid', balance: '40.00' })]);
  assert.equal(textOf(chipOf(m)), 'Già pagato');
  assert.equal(priceOf(m).props.style.textDecoration, 'line-through');
  m.unmount();

  // comprata da lei senza `kind` (un server di prima): «Regalo», senza il suo nome
  m = await drawerWith([owned({ balance: '40.00' })]);
  assert.equal(textOf(chipOf(m)), 'Regalo');
  m.unmount();
  m = await drawerWith([owned({ balance: '40.00', buyer_client_id: 9, buyer_name: 'Carla Ricci' })]);
  assert.equal(textOf(chipOf(m)), 'Regalo · da Carla');
  m.unmount();
});

/* ---- la sede che incassa (10-01 della revisione del 22/12/2026) ----------- */

const DUE_SEDI = { id: 1, locations: [{ id: 1, name: 'Prati' }, { id: 2, name: 'Africano' }] };
const UNA_SEDE = { id: 1, locations: [{ id: 1, name: 'Prati' }] };

/** Monta `Comp` con la sede 2 attiva e l'api finta: `posts` sono i POST partiti,
 *  senza la chiave dell'invio (incasso-ripetuto.test.js). `refuse`: l'errore del server. */
async function cassa(Comp, props, { salon = DUE_SEDI, get, refuse }) {
  installDom();
  const posts = [];
  globalThis.__dash = {
    t, lang: 'it', salon, locationId: 2, services: [], hasScope: () => true, fireToast: () => {},
    settings: { exclusive_card: { enabled: true, product_discount_pct: 10 } },
  };
  globalThis.__api = {
    get: async (path) => get(path),
    post: async (path, body) => {
      const sent = { ...body };
      delete sent.request_key;
      posts.push([path, sent]);
      if (refuse) throw refuse();
      return { ...VIP, expires_on: '2027-12-22' };
    },
  };
  const m = mount(Comp, props);
  await tick();
  m.render();
  return { m, posts };
}
const VIP = {
  id: 9, code: 'VIP123456789', kind: 'prepaid', gift_service_id: null, recipient_client_id: MARIA, buyer_client_id: MARIA,
  initial_value: '100.00', balance: '40.00', status: 'active', payment_status: 'paid', sessions_total: 1, sessions_left: 1,
};
const clic = (m, etichetta) => {
  find(m.tree, (el) => el.type === 'button' && textOf(el).includes(etichetta)).props.onClick();
  m.render();
};

test('Exclusive Card: la quota va nella cassa della sede attiva; con una sede sola non si dice', async () => {
  const { default: ExclusiveCardBox } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/ExclusiveCardBox.jsx');
  const get = () => ({ renewal: false, amount: '30.00', expires_on: '2027-12-22', membership: null });
  for (const [salon, sede] of [[DUE_SEDI, { location_id: 2 }], [UNA_SEDE, {}]]) {
    const { m, posts } = await cassa(ExclusiveCardBox, { clientId: MARIA, autoOpen: true }, { salon, get });
    clic(m, 'Incassa');
    // con la quota e la nuova scadenza che si leggono nel riquadro
    assert.deepEqual(posts, [[`/api/marketing/exclusive-cards/client/${MARIA}/subscribe`, {
      method: 'card', receipt_issued: true, ...sede, amount: '30.00', expires_on: '2027-12-22',
    }]]);
  }
});

test('Exclusive Card: se un’altra postazione l’ha appena iscritta, il riquadro rilegge quota e scadenza (11-07)', async () => {
  const { default: ExclusiveCardBox } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/ExclusiveCardBox.jsx');
  let quote = { renewal: false, amount: '30.00', expires_on: '2027-12-22', membership: null };
  const { m } = await cassa(ExclusiveCardBox, { clientId: MARIA, autoOpen: true }, {
    get: () => quote, refuse: () => new globalThis.__ApiError(409, 'Intanto l’iscrizione è cambiata'),
  });
  assert.match(textOf(m.tree), /Iscrizione: €30/);
  quote = { renewal: true, amount: '25.00', expires_on: '2028-12-22', membership: { active: true, expires_on: '2027-12-22' } };
  clic(m, 'Incassa');
  for (let i = 0; i < 3; i++) { await tick(); m.render(); }
  assert.match(textOf(m.tree), /Rinnovo anticipato: €25/);
});

test('ricarica della carta VIP dalla scheda cliente: incassa la sede attiva', async () => {
  const { default: CardTopUp } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/CardTopUp.jsx');
  const onDone = spy();
  const { m, posts } = await cassa(CardTopUp, { card: VIP, onDone }, { get: () => [] });
  const amount = () => find(m.tree, (el) => el.type === 'input' && el.props['aria-label'] === 'Importo della ricarica').props;
  amount().onChange({ target: { value: '1.200' } });
  m.render();
  clic(m, 'Ricarica');
  assert.deepEqual(posts, [['/api/marketing/gift-cards/9/top-up', { amount: '1200.00', method: 'card', receipt_issued: true, location_id: 2 }]]);
  await tick();
  m.render();
  assert.deepEqual([onDone.calls.length, onDone.calls[0][0].id, amount().value], [1, 9, '']);
});

test('portafoglio: una risposta lenta della carta di prima non riapre la finestra, né la cambia', async () => {
  const { default: WalletTab } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/WalletTab.jsx', { stubs: ['CardMovements.jsx', 'ExclusiveCardBox.jsx', 'CardTopUp.jsx'] });
  const other = { ...VIP, id: 10, code: 'VIP987654321', balance: '15.00' };
  const get = (path) => (path.startsWith('/api/marketing/gift-cards') ? { items: [VIP, other] } : path.includes('loyalty') ? [] : { items: [] });
  const { m } = await cassa(WalletTab, { c: { id: MARIA } }, { get });
  const open = (code) => { find(m.tree, (el) => el.type === 'div' && el.props.onClick && textOf(el).includes(code)).props.onClick(); m.render(); };
  const box = () => find(m.tree, (el) => el.type?.name === 'DkModal');
  const topUp = () => find(m.tree, (el) => el.type?.name === 'CardTopUp').props;
  open(VIP.code);
  assert.equal(topUp().card.id, 9);
  const { onDone } = topUp();
  onDone({ ...VIP, balance: '90.00' });
  m.render();
  assert.equal(topUp().card.balance, '90.00', 'la carta aperta si aggiorna');
  box().props.onClose();
  m.render();
  onDone({ ...VIP, balance: '140.00' });
  m.render();
  assert.equal(box(), null, 'la finestra chiusa resta chiusa');
  open(other.code);
  onDone({ ...VIP, balance: '190.00' });
  m.render();
  assert.deepEqual([topUp().card.id, topUp().card.balance], [10, '15.00']);
});

test('Promozioni: la carta «da pagare» e quella venduta adesso le incassa la sede attiva', async () => {
  const { default: GiftSub } = await loadComponent('apps/dashboard/src/sections/fedelta/GiftSub.jsx', { stubs: ['GiftCardModal.jsx'] });
  const due = { ...VIP, id: 12, payment_status: 'unpaid', created_at: '2026-12-20T10:00:00Z' };
  const { m, posts } = await cassa(GiftSub, {}, { get: () => ({ items: [due], total: 1, kpi: null }) });
  clic(m, 'Segna pagata');
  clic(m, 'Contanti');
  assert.deepEqual(posts, [['/api/marketing/gift-cards/12/mark-paid', { method: 'cash', location_id: 2 }]]);
  // la maschera «Nuova gift card» la riceve e la manda solo con un incasso
  const conSede = { cashLocation: { location_id: 2 } };
  assert.equal(giftCardPayload(form(conSede)).location_id, 2);
  assert.ok(!('location_id' in giftCardPayload(form({ ...conSede, paid: false }))));
  assert.ok(!('location_id' in giftCardPayload(form({ ...conSede, kind: 'prepaid', type: 'amount', value: 50, imported: true }))));
});
