// Caccia 22/09 — regole sulle visite nell'app cliente (lib/appointments.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  apptMinutes, apptPlaceLabel, depositDueMs, depositExpired, sameBooking, underNotice,
} from '../src/lib/appointments.js';
import { svcMinutes } from '../src/lib/catalog.js';

// 16-05: la Home lasciata aperta mostrava «Paga ora» anche dopo la scadenza
// della caparra; il pagamento arrivava dopo il rilascio dell'orario e finiva
// in un rimborso.
test('caparra: «Paga ora» solo fino alla scadenza', () => {
  const appt = { deposit_status: 'required', deposit_due_at: '2026-09-23T10:30:00+02:00' };
  const due = Date.parse('2026-09-23T08:30:00Z');
  assert.equal(depositDueMs(appt), due);
  assert.equal(depositExpired(appt, due - 60000), false);
  assert.equal(depositExpired(appt, due), true);
  assert.equal(depositExpired(appt, due + 60000), true);
});

test('caparra: senza scadenza o già pagata non scade', () => {
  const now = Date.parse('2030-01-01T00:00:00Z');
  assert.equal(depositExpired({ deposit_status: 'required', deposit_due_at: null }, now), false);
  assert.equal(depositExpired({ deposit_status: 'paid', deposit_due_at: '2026-09-23T10:30:00+02:00' }, now), false);
  assert.equal(depositDueMs(null), null);
});

// 12-10 e APP-06 (22/12/2026): lo stesso limite di `client_notice_ok` sul server.
test('preavviso: a 24 ore esatte si può ancora, un attimo dopo no', () => {
  const appt = { start: '2026-12-23T11:00:00+01:00' };
  const dayBefore = Date.parse('2026-12-22T10:00:00Z');
  assert.equal(underNotice(appt, 24, dayBefore), false);
  assert.equal(underNotice(appt, 24, dayBefore + 1), true);
  assert.equal(underNotice(appt, 48, dayBefore), true);
  assert.equal(underNotice(appt, 0, dayBefore + 23 * 3600000), false);
});

// 09-07 (contratto C4): colore 60' + 40' di posa si leggeva «1h» nel listino
// e nel riepilogo, mentre l'agenda tiene la cliente 1h 40'.
test('durata del listino = lavoro + posa', () => {
  assert.equal(svcMinutes({ duration_min: 60, soak_min: 40 }), 100);
  assert.equal(svcMinutes({ duration_min: 45 }), 45);            // backend senza soak_min
  assert.equal(svcMinutes({ duration_min: 30, soak_min: 0 }), 30);
});

test('durata di un appuntamento = dall\'inizio alla fine, posa compresa', () => {
  const appt = {
    start: '2026-09-24T10:00:00+02:00',
    end: '2026-09-24T11:40:00+02:00',
    services: [{ service_id: 3, duration_min: 60 }],
  };
  assert.equal(apptMinutes(appt), 100);
  // senza la fine: la somma dei servizi (con la posa, se c'è)
  assert.equal(apptMinutes({ services: [{ duration_min: 60, soak_min: 40 }, { duration_min: 30 }] }), 130);
});

// 16-08: la cliente ha già il taglio alle 10:00 e prenota la manicure alle
// 10:00; il primo POST si perde per strada, lei riprova e il controllo «esiste
// già?» trovava il taglio: «Fatto!» per una manicure mai creata.
test('riprova: è la stessa prenotazione solo con lo stesso orario E gli stessi servizi', () => {
  const taglio = { start: '2026-09-24T10:00:00+02:00', status: 'confirmed', services: [{ service_id: 1 }] };
  const start = '2026-09-24T08:00:00.000Z'; // stesso istante, scritto come lo manda la disponibilità
  assert.equal(sameBooking(taglio, { start, serviceIds: [2] }), false);
  assert.equal(sameBooking(taglio, { start, serviceIds: [1] }), true);
  const coppia = { ...taglio, services: [{ service_id: 2 }, { service_id: 1 }] };
  assert.equal(sameBooking(coppia, { start, serviceIds: [1, 2] }), true);
  assert.equal(sameBooking(coppia, { start, serviceIds: [1] }), false);
  assert.equal(sameBooking({ ...taglio, status: 'cancelled' }, { start, serviceIds: [1] }), false);
  assert.equal(sameBooking(taglio, { start: '2026-09-24T08:30:00.000Z', serviceIds: [1] }), false);
  // la sede conta solo se si sanno tutte e due
  const mare = { ...taglio, location: { id: 2 } };
  assert.deepEqual([null, 2, 1].map((locationId) => sameBooking(mare, { start, serviceIds: [1], locationId })), [true, true, false]);
  assert.equal(sameBooking(taglio, { start, serviceIds: [1], locationId: 1 }), true);
});

// Rilievo #34: la sede della visita si dice solo quando il server la manda
// (più sedi prenotabili online); con una sede sola la scheda è quella di prima.
test('sede della visita: nome e indirizzo, niente senza `location`', () => {
  assert.equal(apptPlaceLabel({ location: { id: 2, name: 'Mare', address: 'Lungomare 5' } }), 'Mare · Lungomare 5');
  assert.equal(apptPlaceLabel({ location: { id: 2, name: 'Mare', address: '' } }), 'Mare');
  assert.equal(apptPlaceLabel({ location: null }), '');
  assert.equal(apptPlaceLabel({}), '');
  assert.equal(apptPlaceLabel(null), '');
});
