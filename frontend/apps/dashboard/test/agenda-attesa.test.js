// Classifica della lista d'attesa per uno slot liberato: il giorno della
// settimana va letto sul calendario del SALONE, non su quello del dispositivo
// (caccia ai bug del 22/09/2026, reperti 12-19 e 02-25).
//
// Il fuso del dispositivo si fissa qui, prima di qualunque data: il difetto si
// vede solo quando dispositivo e salone non sono d'accordo sul giorno.
process.env.TZ = 'Asia/Tokyo';

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { setSalonTz } from '@youty/shared';
import { wlRank, wlSlot, wlWhatsAppMsg } from '../src/sections/agenda/lib.js';

test('il venerdì sera del salone resta venerdì anche per un dispositivo già a sabato', () => {
  // Salone a New York: venerdì 2 ottobre alle 21:00 (a Tokyo è già sabato).
  setSalonTz('America/New_York');
  try {
    const appt = { start: '2026-10-02T21:00:00-04:00', operator_id: 1, items: [{ service_id: 5, operator_id: 1 }] };
    const created = new Date().toISOString();   // stessa anzianità: decide la preferenza
    const weekend = { id: 1, preference: 'weekend', operator_id: null, created_at: created };
    const venerdi = { id: 2, preference: 'exact', exact_days: [4], operator_id: null, created_at: created };
    const ranked = wlRank([weekend, venerdi], appt);
    assert.deepEqual(ranked.map((w) => w.id), [2, 1], 'chi ha chiesto il venerdì passa davanti a chi aspetta il weekend');
  } finally {
    setSalonTz('Europe/Rome');
  }
});

test('in una visita con due operatrici si propone il pezzo di quel servizio', () => {
  // N. 6 della revisione del 23/12/2026: a chi aspettava la manicure delle 10:45
  // con Marta si proponevano le 10:00 con Giulia.
  const appt = {
    start: '2026-10-02T10:00:00+02:00', operator_id: 1, total_duration_min: 90,
    items: [
      { service_id: 5, operator_id: 1, duration_min: 30, soak_min: 15, order: 0 },
      { service_id: 6, operator_id: 2, duration_min: 45, order: 1 },
    ],
  };
  const w = { id: 1, client_name: 'Bea Rossi', service_id: 6, service_name: 'Manicure', operator_id: null };
  assert.deepEqual(wlSlot(w, appt), { startMin: 645, endMin: 690, operatorId: 2 });
  assert.match(wlWhatsAppMsg(w, appt, 'it', ''), /Manicure alle 10:45–11:30/);
  assert.deepEqual(wlSlot({ ...w, service_id: 5 }, appt), { startMin: 600, endMin: 645, operatorId: 1 });
});

test('la preferenza mattina o pomeriggio guarda l’ora del servizio aspettato', () => {
  const appt = {
    start: '2026-10-02T12:00:00+02:00', operator_id: 1,
    items: [
      { service_id: 5, operator_id: 1, duration_min: 60, order: 0 },
      { service_id: 6, operator_id: 2, duration_min: 45, order: 1 },
    ],
  };
  const w = { service_id: 6, operator_id: null, created_at: new Date().toISOString() };
  const ranked = wlRank([{ ...w, id: 1, preference: 'morning' }, { ...w, id: 2, preference: 'afternoon' }], appt);
  assert.deepEqual(ranked.map((x) => x.id), [2, 1]);
});
