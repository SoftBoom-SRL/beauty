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
import { findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { default: StoricoTab } = await loadComponent('apps/dashboard/src/sections/clienti/tabs/StoricoTab.jsx', { expand: ['SaleMeta'] });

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
