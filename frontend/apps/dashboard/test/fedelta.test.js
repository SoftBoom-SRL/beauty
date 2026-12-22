// Promozioni (fedeltà, coupon, gift card): le regole pure della sezione.
// Caccia ai bug del 22/09/2026 — 07-01/14-01 (timbri per euro), 07-07 (scadute
// «attive»), C21 (codici mascherati), 07-15/14-13/17-15 (fuso del salone e
// «+N mesi» che sforava a fine mese).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { setSalonTz } from '@youty/shared';
import { addMonthsClamped, endOfSalonDayIso, expiryInMonthsIso, salonDay, shortDate } from '../src/sections/fedelta/dates.js';
import { adjustBody, movementLabel } from '../src/sections/fedelta/movements.js';
import { couponUsesLabel, earnFields, earnMetricsFor, effectiveStatus, isMaskedCode, loyaltyProgress, maxUsesFor, STAMP_METRICS, usesMode } from '../src/sections/fedelta/meta.js';
import { find, findAll, loadComponent, mount, textOf, tick } from './grid-harness.mjs';

test('tessera a timbri: mai «per euro», rapporto 1 (C18)', () => {
  // il modello vuoto della dashboard nasce per_euro: scegliendo «A timbri» partiva così,
  // e il server dava un timbro per ogni euro (una piega da 45 € = quattro premi)
  assert.deepEqual(earnFields('stamps', 'per_euro', 1), { earn_metric: 'per_visit', earn_ratio: '1.00' });
  assert.deepEqual(earnFields('stamps', undefined, undefined), { earn_metric: 'per_visit', earn_ratio: '1.00' });
  // visita o servizio si scelgono; un rapporto rimasto dai punti non passa (0,5 → nessun timbro)
  assert.deepEqual(earnFields('stamps', 'per_service', '0.50'), { earn_metric: 'per_service', earn_ratio: '1.00' });
  assert.deepEqual(earnFields('stamps', 'per_visit', 3), { earn_metric: 'per_visit', earn_ratio: '1.00' });
  // il selettore dei timbri offre solo visita e servizio
  assert.deepEqual(earnMetricsFor('stamps').map((m) => m.k), STAMP_METRICS);
  assert.deepEqual(STAMP_METRICS, ['per_visit', 'per_service']);
});

test('scadenza e bonus dei punti non si impostano: il server non li applica (03-08)', async () => {
  const { default: LoyaltyEditModal } = await loadComponent('apps/dashboard/src/sections/fedelta/modals/LoyaltyEditModal.jsx', {
    stubs: ['ColorWheel.jsx'],
  });
  const sent = [];
  globalThis.__api = { put: (url, body) => { sent.push({ url, body }); return Promise.resolve({}); } };
  const draft = {
    id: 4, name: 'Punti', type: 'points', earn_metric: 'per_euro', earn_ratio: '1.00', reward_type: 'coupon_amount',
    reward_value: '10.00', threshold: 100, enrollment: 'auto', points_expiry_months: 12, bonus: { birthday: true },
    color: '#6366F1', active: true,
  };
  const m = mount(LoyaltyEditModal, {
    draft, setDraft: () => {}, onClose: () => {}, onSaved: () => {}, onDeactivated: () => {}, canWrite: true,
    t: (it) => it, lang: 'it', fireToast: () => {}, services: [],
  });
  const text = textOf(m.tree);
  assert.match(text, /Regole generali.*Iscrizione.*Automatica/);
  assert.doesNotMatch(text, /Scadenza punti|Punti bonus|Compleanno/);
  // quello che il salone aveva già salvato non si perde
  const save = findAll(find(m.tree, (el) => el.props.foot).props.foot, (el) => el.type === 'button').find((b) => textOf(b) === 'Salva');
  save.props.onClick();
  await tick();
  assert.deepEqual([sent[0].body.points_expiry_months, sent[0].body.bonus], [12, { birthday: true }]);
});

test('programmi a punti: metrica e rapporto restano quelli scelti', () => {
  assert.deepEqual(earnFields('points', 'per_euro', 2), { earn_metric: 'per_euro', earn_ratio: '2.00' });
  assert.deepEqual(earnFields('points', 'per_visit', '1.5'), { earn_metric: 'per_visit', earn_ratio: '1.50' });
  assert.deepEqual(earnFields('tiers', undefined, undefined), { earn_metric: 'per_euro', earn_ratio: '1.00' });
  assert.ok(earnMetricsFor('points').some((m) => m.k === 'per_euro'));
});

test('carta o coupon oltre la scadenza si mostra «scaduto» (07-07, C21)', () => {
  const now = Date.parse('2026-09-23T10:00:00+02:00');
  // «Piega» regalata scaduta la settimana scorsa: a database resta «active»
  assert.equal(effectiveStatus({ status: 'active', expires_at: '2026-09-16T23:59:00+02:00' }, now), 'expired');
  assert.equal(effectiveStatus({ status: 'active', expires_at: '2026-09-30T23:59:00+02:00' }, now), 'active');
  assert.equal(effectiveStatus({ status: 'active', expires_at: null }, now), 'active');
  // gli altri stati restano quelli del server (già calcolato lì: C21)
  assert.equal(effectiveStatus({ status: 'redeemed', expires_at: '2026-09-16T23:59:00+02:00' }, now), 'redeemed');
  assert.equal(effectiveStatus({ status: 'expired', expires_at: null }, now), 'expired');
});

test('codici mascherati per chi non ha marketing né cassa (C21)', () => {
  assert.equal(isMaskedCode('••••1234'), true);
  assert.equal(isMaskedCode('GC-7Q2K-1234'), false);
  assert.equal(isMaskedCode(null), false);
});

test('«+N mesi» si ferma a fine mese (07-15)', () => {
  // con setMonth: 31 agosto + 6 mesi = 3 marzo, 30 novembre + 3 mesi = 2 marzo
  assert.equal(addMonthsClamped('2026-08-31', 6), '2027-02-28');
  assert.equal(addMonthsClamped('2027-08-31', 6), '2028-02-29');  // bisestile
  assert.equal(addMonthsClamped('2026-11-30', 3), '2027-02-28');
  assert.equal(addMonthsClamped('2026-12-31', 1), '2027-01-31');
  assert.equal(addMonthsClamped('2026-01-15', 12), '2027-01-15');
  assert.equal(expiryInMonthsIso(6, '2026-08-31'), '2027-02-28T22:59:00.000Z');  // 23:59 a Roma (CET)
});

test('scadenze e date sull\u2019orologio del salone, non del dispositivo (14-13, 17-15)', () => {
  try {
    setSalonTz('Europe/Rome');
    assert.equal(endOfSalonDayIso('2026-09-30'), '2026-09-30T21:59:00.000Z');   // 23:59 CEST
    // le 23:30 UTC del 22 sono già il 23 a Roma: la data a video è quella del salone
    assert.equal(shortDate('2026-09-22T23:30:00Z', 'it'), '23/09/2026');
    assert.equal(salonDay('2026-09-22T23:30:00Z'), '2026-09-23');
    // una data pura (la consegna) resta quel giorno
    assert.equal(shortDate('2026-12-24', 'it'), '24/12/2026');
    setSalonTz('America/New_York');
    assert.equal(endOfSalonDayIso('2026-09-30'), '2026-10-01T03:59:00.000Z');   // 23:59 EDT
    assert.equal(shortDate('2026-09-22T23:30:00Z', 'en'), '22/09/2026');
  } finally {
    setSalonTz('Europe/Rome');
  }
});

test('coupon: una volta, N volte o senza limite', () => {
  const t = (it) => it;
  assert.equal(usesMode(1), 'one');
  assert.equal(usesMode(5), 'many');
  assert.equal(usesMode(null), 'unlimited');
  assert.equal(maxUsesFor('one', 7), 1);
  assert.equal(maxUsesFor('many', 5), 5);
  assert.equal(maxUsesFor('many', 1), 2);   // «più volte» vuol dire almeno due
  assert.equal(maxUsesFor('unlimited', 5), null);
  assert.equal(couponUsesLabel({ max_uses: 1, uses: 1 }, t), null);
  assert.equal(couponUsesLabel({ max_uses: 5, uses: 2 }, t), 'Usato 2/5');
  assert.equal(couponUsesLabel({ max_uses: null, uses: 1 }, t), 'Usato 1 volta · senza limite');
});

test('carta VIP: la modifica del saldo, con il motivo e senza incasso', () => {
  const t = (it) => it;
  assert.deepEqual(adjustBody('add', '25,50', ' Bonus ', t), { body: { amount: '25.50', note: 'Bonus' } });
  assert.deepEqual(adjustBody('remove', '10', 'Errore', t), { body: { amount: '-10.00', note: 'Errore' } });
  assert.deepEqual(adjustBody('set', '0', 'Chiusa', t), { body: { new_balance: '0.00', note: 'Chiusa' } });
  assert.ok(adjustBody('add', '10', '   ', t).error);   // il motivo è obbligatorio
  assert.ok(adjustBody('add', '0', 'x', t).error);
  assert.ok(adjustBody('set', '', 'x', t).error);
  assert.equal(movementLabel({ kind: 'adjust' }, t), 'Modifica manuale');
});

/* Bonus della carta VIP (Beauty Boutique 16/11, «paga 500 € e riceve 600 €»):
 * la ricarica lo dice prima di confermare, con la stessa regola del server. */
test('bonus carta VIP: vale la soglia più alta raggiunta', async () => {
  const { vipBonusCents } = await import('../src/sections/fedelta/vipBonus.js');
  const rules = [{ min_amount: '500.00', bonus: '100.00' }, { min_amount: '200.00', bonus: '30.00' }];
  assert.equal(vipBonusCents(rules, '199,99'), 0);
  assert.equal(vipBonusCents(rules, '200'), 3000);
  assert.equal(vipBonusCents(rules, '499.99'), 3000);
  assert.equal(vipBonusCents(rules, '500'), 10000);
  assert.equal(vipBonusCents(rules, '1000'), 10000);
  assert.equal(vipBonusCents(rules, '1.000'), 10000);   // mille, non uno (11-01)
  assert.equal(vipBonusCents([], '500'), 0);
  assert.equal(vipBonusCents(null, '500'), 0);
  assert.equal(vipBonusCents(rules, ''), 0);
});

test('10-14: «Elimina» di un coupon chiede conferma, poi cancella', async () => {
  const { default: CouponEditModal } = await loadComponent('apps/dashboard/src/sections/fedelta/modals/CouponEditModal.jsx', {
    stubs: ['ClientPicker.jsx'],
  });
  const calls = [];
  let deleted = 0;
  globalThis.__api = { del: (url) => { calls.push(url); return Promise.resolve({ ok: true }); } };
  const m = mount(CouponEditModal, {
    draft: { id: 8, code: 'NATALE10', kind: 'percent', value: '10.00', status: 'active', origin: 'manual', max_uses: 1, client: { id: 3, full_name: 'Marta Fiorentini' } },
    setDraft: () => {}, onClose: () => {}, onSaved: () => {}, onDeleted: () => { deleted += 1; }, canWrite: true, t: (it) => it, lang: 'it', fireToast: () => {},
  });
  const dialog = () => find(m.tree, (el) => el.props.confirmLabel === 'Elimina');
  const foot = () => find(m.tree, (el) => el.props.foot).props.foot;
  find(foot(), (el) => el.type === 'button' && textOf(el) === 'Elimina').props.onClick();
  await tick();
  m.render();
  assert.deepEqual(calls, []);
  assert.equal(dialog().props.open, true);
  assert.match(dialog().props.message + dialog().props.detail, /NATALE10.*Marta Fiorentini/);
  dialog().props.onConfirm();
  await tick();
  assert.deepEqual([calls, deleted], [['/api/marketing/coupons/8'], 1]);
});

test('03-02: il saldo sotto zero di chi ha il premio di un conto annullato', () => {
  assert.deepEqual(loyaltyProgress(-50, 100), { pct: 0, reached: false, left: 150 });
  assert.deepEqual(loyaltyProgress(45, 100), { pct: 45, reached: false, left: 55 });
  assert.deepEqual(loyaltyProgress(120, 100), { pct: 100, reached: true, left: 0 });
  assert.deepEqual(loyaltyProgress(null, 10), { pct: 0, reached: false, left: 10 });
});
