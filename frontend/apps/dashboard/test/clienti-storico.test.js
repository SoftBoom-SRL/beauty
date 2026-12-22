// Storico cliente: date sul calendario del salone e caparra dopo i rimborsi
// (caccia ai bug del 22/09/2026: 14-13, 06-18, 14-25), più le date pure e il
// «compleanno tra N giorni» della scheda.
//
// I test girano con il fuso del processo (di solito UTC): è proprio il caso
// della postazione su un altro fuso rispetto al salone di Roma.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { setSalonTz } from '../../../packages/shared/src/format.js';
import { dateLabel, daysToBirthday, depositBadge, timelineDate, visitPaidState } from '../src/sections/clienti/helpers.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: StoricoTab } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/StoricoTab.jsx', { expand: ['SaleMeta', 'VisitCard', 'SheetRow'] });

test('visita serale: nella timeline vale il giorno del salone, non quello del dispositivo', () => {
  setSalonTz('Europe/Rome');
  // 23:30 UTC del 14 marzo = 00:30 del 15 a Roma
  assert.deepEqual(timelineDate('2026-03-14T23:30:00Z', 'it', '2026-09-23'), { day: 15, month: 'mar', year: '' });
  // Capodanno: a Roma è già il 2026, sul dispositivo in UTC ancora il 2025
  assert.deepEqual(timelineDate('2025-12-31T23:30:00Z', 'en', '2026-09-23'), { day: 1, month: 'Jan', year: '' });
  assert.deepEqual(timelineDate('2025-06-02T10:00:00+02:00', 'it', '2026-09-23'), { day: 2, month: 'giu', year: '25' });
});

test('una data pura resta quel giorno anche per un salone a ovest di Greenwich', () => {
  setSalonTz('America/New_York');
  try {
    assert.equal(dateLabel('2021-05-10', 'it'), '10 mag 2021');
    // un istante invece si legge sull'orologio del salone
    assert.equal(dateLabel('2021-05-10T02:00:00Z', 'it'), '9 mag 2021');
  } finally {
    setSalonTz('Europe/Rome');
  }
});

test('compleanno: i giorni si contano da «oggi» del salone', () => {
  assert.equal(daysToBirthday('--03-15', '2026-03-15'), 0);
  assert.equal(daysToBirthday('1990-03-16', '2026-03-15'), 1);
  // appena passato → l'anno prossimo (e il cambio dell'ora non sposta il conto)
  assert.equal(daysToBirthday('--03-14', '2026-03-15'), 364);
  assert.equal(daysToBirthday('--03-30', '2026-03-28'), 2);
  assert.equal(daysToBirthday('', '2026-03-15'), null);
});

test('caparra pagata e poi rimborsata in parte: si mostra quanto resta a credito', () => {
  const a = { deposit_status: 'paid', deposit_amount: '30.00', deposit_refunded_amount: '10.00', deposit_credit: '20.00' };
  assert.deepEqual(depositBadge(a), { kind: 'paid', amount: 20, refunded: 10 });
  // risposta senza deposit_credit: lo stesso conto, in centesimi
  assert.deepEqual(depositBadge({ deposit_status: 'paid', deposit_amount: '30.10', deposit_refunded_amount: '10.05' }), { kind: 'paid', amount: 20.05, refunded: 10.05 });
});

test('caparra da restituire o in rimborso: compare, con quanto manca', () => {
  assert.deepEqual(depositBadge({ deposit_status: 'refund_due', deposit_amount: '30.00', deposit_refunded_amount: '0.00' }), { kind: 'refund_due', amount: 30, refunded: 0 });
  assert.deepEqual(depositBadge({ deposit_status: 'refunding', deposit_amount: '30.00', deposit_refunded_amount: '10.00' }), { kind: 'refunding', amount: 20, refunded: 10 });
  assert.equal(depositBadge({ deposit_status: 'refunded', deposit_amount: '30.00', deposit_refunded_amount: '30.00' }).kind, 'refunded');
  assert.deepEqual(depositBadge({ deposit_status: 'forfeited', deposit_amount: '25.00' }), { kind: 'forfeited', amount: 25, refunded: 0 });
});

test('nessuna caparra, o richiesta e non pagata: niente etichetta', () => {
  assert.equal(depositBadge({ deposit_status: 'none', deposit_amount: '0.00' }), null);
  assert.equal(depositBadge({ deposit_status: 'required', deposit_amount: '30.00' }), null);
});

test('conto unico: la visita incassata nel conto dell\'altra non è «non incassato»', () => {
  assert.equal(visitPaidState({ sale: { id: 1 } }, false), 'paid');
  assert.equal(visitPaidState({ sale: { id: 1, amount_due: '0.00' } }, false), 'paid');
  assert.equal(visitPaidState({ sale: { id: 1, amount_due: '10.00' } }, false), 'due');
  assert.equal(visitPaidState({ sale: null, covered_by_sale: { id: 1, appointment_id: 7 } }, false), 'shared');
  assert.equal(visitPaidState({ sale: null, covered_by_sale: null }, true), 'expected');
  assert.equal(visitPaidState({ sale: null, covered_by_sale: null }, false), 'unpaid');
});

test('le vendite della cliente: ogni riga ha il suo nome, anche la quota dell’Exclusive Card (10-05)', async () => {
  // la riga restava senza scritta, con la sola icona
  const pos = { kind: 'pos', appointment_id: null, deposit_appointment_id: null, total: '50.00', payments: [], receipt_issued: true };
  const line = (id, patch) => ({ id, qty: 1, amount: '50.00', service_id: null, service_name: '', product_name: '', package_name: '', gift_card_code: null, ...patch });
  const entries = [
    { kind: 'sale', date: '2026-12-20T10:00:00+01:00', sale: { ...pos, id: 1, lines: [line(1, { line_type: 'membership' })] } },
    { kind: 'sale', date: '2026-12-19T10:00:00+01:00', sale: { ...pos, id: 2, lines: [line(2, { line_type: 'product', product_id: 3, product_name: 'Shampoo' }), line(3, { line_type: 'service' })] } },
  ];
  installDom();
  globalThis.__api = { get: () => Promise.resolve({ entries, counts: {}, sales_hidden: false }) };
  globalThis.__dash = { t: (it) => it, lang: 'it', services: [], fireToast: spy(), hasScope: () => true, openModal: spy(), modal: null };
  const m = mount(StoricoTab, { c: { id: 7 } });
  await new Promise((r) => setImmediate(r));
  m.render();
  const names = findAll(m.tree, (x) => x.type === 'span' && x.props.style?.fontWeight === 600 && x.props.style?.color === 'var(--ink)').map(textOf);
  assert.deepEqual(names, ['Exclusive Card', 'Shampoo', 'Spedizione']);
  m.unmount();
});

test('una rilettura che cade lascia lo storico a video; alla prima lettura si dice che non è caricato (11-13)', async () => {
  const start = '2026-12-18T10:00:00+01:00';
  const visit = {
    kind: 'visit', date: start, upcoming: false, elsewhere: false, sale: null, deposit_sale: null, covered_by_sale: null, notes: [], sheets: [],
    appointment: { id: 20, location_id: null, start, end: '2026-12-18T11:00:00+01:00', status: 'closed', total_duration_min: 60, total_price: '70.00', items: [{ id: 1, service_name: 'Gel', operator_name: 'Marta Neri', duration_min: 60, price: '70.00' }] },
  };
  installDom();
  let down = false;
  globalThis.__api = { get: () => (down ? Promise.reject(new globalThis.__ApiError(0, 'Errore di rete')) : Promise.resolve({ entries: [visit], counts: { visits: 1 }, sales_hidden: false })) };
  const fireToast = spy();
  globalThis.__dash = { t: (it) => it, lang: 'it', services: [], fireToast, hasScope: () => true, openModal: spy(), modal: null };
  const settle = async (m) => { await new Promise((r) => setImmediate(r)); m.render(); };
  const empty = (m) => find(m.tree, (x) => x.type?.name === 'EmptyState')?.props;
  const m = mount(StoricoTab, { c: { id: 7 } });
  await settle(m);
  // si scrive una nota sotto la visita, e intanto una vendita del salone fa rileggere
  find(m.tree, (x) => x.type === 'button' && textOf(x).includes('Nota / foto')).props.onClick();
  m.render();
  const composer = () => find(m.tree, (x) => x.type?.name === 'NoteComposer');
  assert.ok(composer());
  down = true;
  globalThis.__useLive([]);
  await settle(m);
  assert.ok(composer(), 'la nota che si sta scrivendo resta');
  assert.match(textOf(m.tree), /Gel/);
  assert.deepEqual([empty(m), fireToast.calls.length], [undefined, 0], 'per le modifiche degli altri niente avvisi');
  m.unmount();
  // aperta senza rete: non è una cliente senza visite
  const first = mount(StoricoTab, { c: { id: 7 } });
  await settle(first);
  assert.equal(empty(first).title, 'Storico non caricato');
  assert.equal(fireToast.calls.length, 1);
  down = false;
  empty(first).onAction();
  await settle(first);
  assert.match(textOf(first.tree), /Gel/);
  first.unmount();
});

test('note della cliente non caricate: si dice, e si riprova; non è «Nessuna nota»', async () => {
  const { default: NotesTab } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/NotesTab.jsx');
  installDom();
  let down = true;
  globalThis.__api = { get: () => (down ? Promise.reject(new globalThis.__ApiError(0, 'Errore di rete')) : Promise.resolve([{ id: 1, text: 'Allergica all’acetone', visibility: 'private', attachments: [] }])) };
  globalThis.__dash = { t: (it) => it, lang: 'it', fireToast: spy(), hasScope: () => true };
  const m = mount(NotesTab, { clientId: 7 });
  const settle = async () => { await new Promise((r) => setImmediate(r)); m.render(); };
  await settle();
  const empty = () => find(m.tree, (x) => x.type?.name === 'EmptyState')?.props;
  assert.equal(empty().title, 'Note non caricate');
  down = false;
  empty().onAction();
  m.render();
  await settle();
  assert.deepEqual([empty(), find(m.tree, (x) => x.type?.name === 'NoteCard').props.note.id], [undefined, 1]);
  m.unmount();
});

test('una nota, o una sua foto, si elimina solo dopo la conferma (come 11-20)', async () => {
  const { NoteCard } = await loadComponent('apps/dashboard/src/sections/clienti/NoteBits.jsx');
  installDom();
  const deleted = [];
  globalThis.__api = { del: async (url) => { deleted.push(url); } };
  globalThis.__dash = { t: (it) => it, lang: 'it', fireToast: spy() };
  const note = { id: 5, text: 'Allergica all’acetone', visibility: 'private', created_at: '2026-12-18T10:00:00+01:00', attachments: [{ id: 8, name: 'mani.jpg', url: '/x', size: 10, is_image: true }] };
  const props = { note, clientId: 7, canWrite: true, onChanged: spy(), onDeleted: spy() };
  const m = mount(NoteCard, props);
  const confirm = () => find(m.tree, (x) => x.type?.name === 'DkConfirm').props;
  const x = () => find(m.tree, (el) => el.type === 'button' && el.props.title === 'Elimina nota').props;
  x().onClick();
  m.render();
  assert.deepEqual([confirm().open, confirm().message, deleted], [true, '«Allergica all’acetone»', []]);
  assert.match(confirm().detail, /anche il suo allegato/);
  confirm().onClose();
  m.render();
  assert.equal(confirm().open, false);
  find(m.tree, (el) => el.type?.name === 'AttachmentGrid').props.onRemove(note.attachments[0]);
  m.render();
  assert.deepEqual([confirm().title, confirm().message], ['Eliminare l’allegato?', 'mani.jpg']);
  await confirm().onConfirm();
  m.render();
  assert.deepEqual([deleted, props.onChanged.calls[0][0].attachments, props.onDeleted.calls], [['/api/clients/7/notes/5/attachments/8'], [], []]);
  x().onClick();
  m.render();
  await confirm().onConfirm();
  assert.deepEqual([deleted.at(-1), props.onDeleted.calls], ['/api/clients/7/notes/5', [[note]]]);
  m.unmount();
});

test('visita di una sede che chi guarda non vede: quando, che cosa e dove, senza importi né gesti (04-04)', async () => {
  // dalla scheda della cliente uscivano importo, metodo e nota interna di una visita che aperta per id dà 404
  const items = [{ id: 1, service_name: 'Gel', operator_name: 'Marta Neri', duration_min: 60 }];
  const there = { id: 21, location_id: 2, location_name: 'Africano', start: '2026-12-20T10:00:00+01:00', end: '2026-12-20T11:00:00+01:00', status: 'closed', total_duration_min: 60, items };
  const here = { ...there, id: 20, location_id: 1, location_name: undefined, start: '2026-12-18T10:00:00+01:00', end: '2026-12-18T11:00:00+01:00', total_price: '70.00', note: 'unghie corte', items: [{ ...items[0], price: '70.00' }] };
  const visit = (appointment, patch) => ({ kind: 'visit', date: appointment.start, upcoming: false, elsewhere: false, appointment, sale: null, deposit_sale: null, covered_by_sale: null, notes: [], sheets: [], ...patch });
  const entries = [visit(there, { elsewhere: true, sheets: [{ id: 5, treatment: 'Gel', category: 'nail' }] }), visit(here)];
  installDom();
  globalThis.__api = { get: () => Promise.resolve({ entries, counts: {}, sales_hidden: false }) };
  const openModal = spy();
  globalThis.__dash = { t: (it) => it, lang: 'it', salon: { locations: [{ id: 1, name: 'Prati' }, { id: 2, name: 'Africano' }] }, services: [], fireToast: spy(), hasScope: () => true, openModal, modal: null };
  const m = mount(StoricoTab, { c: { id: 7 } });
  await new Promise((r) => setImmediate(r));
  m.render();
  const [first, second] = findAll(m.tree, (x) => x.props?.className === 'dk-card').map((card) => ({ card, text: textOf(card) }));
  assert.match(first.text, /Gel/);
  assert.match(first.text, /Marta/);
  assert.match(first.text, /· Africano/);
  assert.match(first.text, /importo riservato/);
  assert.doesNotMatch(first.text, /€|NaN|non incassato|Nota \/ foto/);
  // la scheda tecnica si apre, ma una nuova da lì non si aggancia a quella visita (il server risponde 404)
  find(first.card, (x) => x.props?.className === 'dk-row').props.onClick();
  assert.deepEqual([openModal.calls[0][1].apptId, openModal.calls[0][1].viewSheetId], [null, 5]);
  // quella della sua sede è com'era, con la sede accanto
  assert.match(second.text, /· Prati/);
  assert.match(second.text, /70,00/);
  assert.match(second.text, /unghie corte/);
  assert.match(second.text, /Nota \/ foto trattamento/);
  m.unmount();
});
