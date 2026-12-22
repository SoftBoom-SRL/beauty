// La chiave degli incassi (api/sendOnce.js): dopo un errore di rete si ripreme
// «Incassa» e il server deve riconoscere che è lo stesso invio. Era una seconda
// vendita (03-17, 10-03 e 11-07 della revisione del 22/12/2026).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ApiError } from '@youty/shared';
import { sendOnce, UNKNOWN_FOR_MS } from '../src/api/sendOnce.js';

/* Manda `what` con l'esito dato e ritorna la chiave usata. */
async function sent(what, outcome, now) {
  let key;
  await sendOnce(what, (k) => { key = k; return outcome ? Promise.reject(outcome) : Promise.resolve('ok'); }, now).catch(() => {});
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
  const top = await sent('top-up:1', lost, at);
  assert.notEqual(await sent('top-up:2', lost, at), top);
  assert.equal(await sent('top-up:1', lost, at + UNKNOWN_FOR_MS - 1), top);
  assert.notEqual(await sent('top-up:1', null, at + 2 * UNKNOWN_FOR_MS), top);
});

test('gli invii senza risposta si ritrovano ricaricando la pagina', async () => {
  const kept = {};
  globalThis.sessionStorage = { getItem: (k) => kept[k] ?? null, setItem: (k, v) => { kept[k] = v; } };
  try {
    const before = await import('../src/api/sendOnce.js?prima');
    const after = () => import('../src/api/sendOnce.js?dopo');
    let first; let again;
    await before.sendOnce('pos', (k) => { first = k; return Promise.reject(lost); }).catch(() => {});
    await (await after()).sendOnce('pos', (k) => { again = k; return Promise.resolve('ok'); });
    assert.equal(again, first);
  } finally {
    delete globalThis.sessionStorage;
  }
});
