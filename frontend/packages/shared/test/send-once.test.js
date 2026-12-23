// La chiave degli invii (src/sendOnce.js): dopo un errore di rete si ripreme
// «Incassa» e il server deve riconoscere che è lo stesso invio. Era una seconda
// vendita (03-17, 10-03 e 11-07 della revisione del 22/12/2026), e per la cliente
// che prenota una seconda visita (12-02).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ApiError } from '../src/apiErrors.js';
import { UNKNOWN_FOR_MS, forgetSent, leftUnknown, sendOnce, unanswered } from '../src/sendOnce.js';

/* Manda `what` con l'esito dato e ritorna la chiave usata. */
async function sent(what, outcome, opts) {
  let key;
  await sendOnce(what, (k) => { key = k; return outcome ? Promise.reject(outcome) : Promise.resolve('ok'); }, opts).catch(() => {});
  return key;
}
const lost = new TypeError('Failed to fetch');

test('senza risposta la chiave resta quella; con una risposta il prossimo invio è nuovo', async () => {
  const first = await sent('pos', lost);
  assert.equal(await sent('pos', new ApiError(502, 'Bad gateway')), first);   // il server può aver registrato
  assert.equal(await sent('pos', null), first);
  const second = await sent('pos', new ApiError(422, 'Giacenza insufficiente'));
  assert.notEqual(second, first);
  assert.notEqual(await sent('pos', null), second);   // rifiutato: non c'è niente da riconoscere
});

test('ogni incasso ha la sua chiave, e dopo dieci minuti si ricomincia', async () => {
  const at = Date.parse('2026-12-22T10:00:00+01:00');
  const top = await sent('top-up:1', lost, { now: at });
  assert.notEqual(await sent('top-up:2', lost, { now: at }), top);
  assert.equal(await sent('top-up:1', lost, { now: at + UNKNOWN_FOR_MS - 1 }), top);
  assert.notEqual(await sent('top-up:1', null, { now: at + 2 * UNKNOWN_FOR_MS }), top);
});

test('gli invii di cui non si sa l\'esito si possono chiedere, dal più recente, e chiudere', async () => {
  const now = Date.now();
  await sent('booking:1', lost, { about: { start: '18:00' }, now: now - 2000 });
  await sent('booking:2', new ApiError(504, 'Gateway Timeout'), { about: { start: '18:30' }, now: now - 1000 });
  await sent('booking:3', new ApiError(409, 'Occupato'), { about: { start: '19:00' }, now });
  await sent('altro:1', lost, { now });
  assert.deepEqual(unanswered('booking:', now), [
    { what: 'booking:2', about: { start: '18:30' } }, { what: 'booking:1', about: { start: '18:00' } },
  ]);
  assert.deepEqual(unanswered('booking:', now + UNKNOWN_FOR_MS), []);
  forgetSent('booking:');
  assert.deepEqual(unanswered('booking:', now), []);
  assert.equal(unanswered('altro:', now).length, 1);
  assert.deepEqual([lost, new ApiError(500, 'x'), new ApiError(409, 'x')].map(leftUnknown), [true, true, false]);
});

test('gli invii senza risposta si ritrovano ricaricando la pagina', async () => {
  const kept = {};
  globalThis.sessionStorage = { getItem: (k) => kept[k] ?? null, setItem: (k, v) => { kept[k] = v; } };
  try {
    const before = await import('../src/sendOnce.js?prima');
    const after = () => import('../src/sendOnce.js?dopo');
    let first; let again;
    await before.sendOnce('pos', (k) => { first = k; return Promise.reject(lost); }).catch(() => {});
    await (await after()).sendOnce('pos', (k) => { again = k; return Promise.resolve('ok'); });
    assert.equal(again, first);
  } finally {
    delete globalThis.sessionStorage;
  }
});
