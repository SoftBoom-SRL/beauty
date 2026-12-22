// Rettifiche di cassa del titolare: i pagamenti di un conto chiuso si
// rettificano a parità di totale e un giorno di cassa alla volta; i movimenti
// manuali hanno il verso (entrata/uscita) e il motivo. Il server ha l'ultima
// parola (sales.corrections): qui si prova che il corpo è quello giusto e che
// gli errori si dicono prima del clic.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  correctionBody, correctionError, correctionGap, correctionGroups, correctionText, dayLabel, initialRows,
  movementBody, movementError,
} from '../src/sections/pos/corrections.js';

const t = (it) => it;
const cash = { id: 1, method: 'cash', amount: '60.00', created_at: '2026-11-03T10:00:00+01:00' };
const card = { id: 2, method: 'card', amount: '40.00', created_at: '2026-11-03T10:00:00+01:00' };
const gift = { id: 3, method: 'gift_card', amount: '30.00', created_at: '2026-11-03T10:00:00+01:00' };
const later = { id: 4, method: 'cash', amount: '25.00', created_at: '2026-11-05T18:30:00+01:00' };

test('i pagamenti rettificabili si dividono per giorno di cassa, senza le gift card', () => {
  const groups = correctionGroups([later, cash, gift, card]);
  assert.deepEqual(groups.map((g) => [g.day, g.ids, g.cents]), [
    ['2026-11-03', [1, 2], 10000],
    ['2026-11-05', [4], 2500],
  ]);
  assert.deepEqual(correctionGroups([gift]), []);
});

test('un saldo incassato in un\'altra sede si rettifica a parte, anche nello stesso giorno (03-05)', () => {
  const elsewhere = { ...card, id: 6, location_id: 2 };
  const groups = correctionGroups([cash, elsewhere, card]);
  assert.deepEqual(groups.map((g) => [g.day, g.locationId, g.ids]), [['2026-11-03', null, [1, 2]], ['2026-11-03', 2, [6]]]);
  assert.equal(new Set(groups.map((g) => g.key)).size, 2);
});

test('il modulo parte dai pagamenti del giorno, un metodo per riga', () => {
  const [group] = correctionGroups([cash, card, { ...cash, id: 5, amount: '10.00' }]);
  assert.deepEqual(initialRows(group).map((r) => [r.method, r.amount]), [['cash', '70.00'], ['card', '40.00']]);
});

test('la rettifica tiene il totale, cambia qualcosa e ha il motivo', () => {
  const [group] = correctionGroups([cash, card]);
  const ok = [{ method: 'card', amount: '100' }];
  assert.equal(correctionError(ok, group, 'Pagato con la carta', t), '');
  assert.match(correctionError([{ method: 'card', amount: '90' }], group, 'motivo', t), /Il totale deve restare € 100,00/);
  assert.equal(correctionGap([{ method: 'card', amount: '90' }], group), 1000);
  assert.equal(correctionGap([{ method: 'card', amount: '110' }], group), -1000);
  assert.equal(correctionError(initialRows(group), group, 'motivo', t), 'I pagamenti sono già così');
  assert.equal(correctionError(ok, group, ' x ', t), 'Scrivi il motivo della rettifica');
  assert.equal(correctionError([{ method: 'gift_card', amount: '100' }], group, 'motivo', t), 'Metodo non ammesso: contanti, carta, bonifico o altro');
  assert.equal(correctionError([{ method: 'card', amount: '' }], group, 'motivo', t), 'Indica i pagamenti corretti');
});

test('il corpo porta i pagamenti del giorno da sostituire e gli importi in centesimi giusti', () => {
  const [group] = correctionGroups([cash, card]);
  const body = correctionBody([{ method: 'cash', amount: '55,5' }, { method: 'card', amount: '44.50' }, { method: 'other', amount: '' }], group, '  Ripartizione sbagliata ');
  assert.deepEqual(body, {
    payments: [{ method: 'cash', amount: '55.50' }, { method: 'card', amount: '44.50' }],
    payment_ids: [1, 2],
    reason: 'Ripartizione sbagliata',
  });
});

test('il movimento di cassa: verso, importo, metodo, giorno non futuro e motivo', () => {
  const fields = { amount: '20', method: 'cash', reason: 'Fondo cassa', day: '2026-11-03', today: '2026-11-03' };
  assert.equal(movementError(fields, t), '');
  assert.equal(movementError({ ...fields, amount: '' }, t), "Indica l'importo");
  assert.equal(movementError({ ...fields, method: 'gift_card' }, t), 'Scegli il metodo');
  assert.equal(movementError({ ...fields, day: '2026-11-04' }, t), 'Il giorno non può essere nel futuro');
  assert.equal(movementError({ ...fields, reason: '' }, t), 'Scrivi il motivo del movimento');
  assert.deepEqual(movementBody({ ...fields, direction: 'out', amount: '15,5' }),
    { amount: '-15.50', method: 'cash', reason: 'Fondo cassa', day: '2026-11-03' });
  assert.deepEqual(movementBody({ ...fields, direction: 'in', locationId: 7 }),
    { amount: '20.00', method: 'cash', reason: 'Fondo cassa', day: '2026-11-03', location_id: 7 });
});

test('il registro: prima → dopo per i pagamenti, verso e metodo per un movimento', () => {
  const fmt = { t, methodLabel: (m) => ({ cash: 'Contanti', card: 'Carta' }[m] || m), money: (x) => '€' + Number(x).toFixed(2) };
  const payments = {
    kind: 'payments',
    before: { payments: [{ method: 'cash', amount: '100.00' }] },
    after: { payments: [{ method: 'cash', amount: '60.00' }, { method: 'card', amount: '40.00' }] },
  };
  assert.equal(correctionText(payments, fmt), 'Contanti €100.00 → Contanti €60.00 + Carta €40.00');
  assert.equal(correctionText({ kind: 'movement', after: { amount: '-15.50', method: 'cash' } }, fmt), 'Uscita €15.50 · Contanti');
  assert.equal(correctionText({ kind: 'movement', after: { amount: '20.00', method: 'card' } }, fmt), 'Entrata €20.00 · Carta');
  assert.equal(dayLabel('2026-11-03'), '03/11/2026');
  assert.equal(dayLabel(null), '');
});
