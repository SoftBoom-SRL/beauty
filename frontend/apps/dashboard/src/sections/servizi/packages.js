// packages.js — i pacchetti del listino senza React: validità, sedute e quali
// non si vendono perché contengono un servizio in archivio.
//
// Venduto in cassa, un pacchetto diventa una carta a sedute per ogni servizio
// (le sedute sono la quantità della riga) che scade `validity_days` giorni
// dopo la vendita. Editor e schede lo dicono con le stesse parole.
// Logica pura (provata da apps/dashboard/test/crediti.test.js).

/** Giorni di validità massimi (come `MAX_PACKAGE_VALIDITY_DAYS` del server). */
export const MAX_VALIDITY_DAYS = 3650;

/** «Valido 90 giorni dalla vendita» o «Senza scadenza». */
export function validityLabel(days, t) {
  const n = Number(days);
  if (!Number.isFinite(n) || n <= 0) return t('Senza scadenza', 'No expiry');
  return n === 1
    ? t('Valido 1 giorno dalla vendita', 'Valid 1 day from purchase')
    : t(`Valido ${n} giorni dalla vendita`, `Valid ${n} days from purchase`);
}

/** Le sedute di un servizio nel pacchetto: «1 seduta», «5 sedute». */
export function sessionsText(qty, t) {
  const n = Math.max(1, Number(qty) || 1);
  return n === 1 ? t('1 seduta', '1 session') : t(`${n} sedute`, `${n} sessions`);
}

/** I servizi del pacchetto finiti in archivio: finché ne ha uno la cassa non lo
 *  vende e il listino dell'app non lo mostra (`on_sale` del server). Si calcola
 *  dal listino, che la sezione tiene aggiornato a ogni archiviazione. */
export const archivedIn = (items, services) => (items || [])
  .map((it) => (services || []).find((s) => s.id === it.service_id))
  .filter((s) => s?.archived_at);

/** I pacchetti in vendita che si fermano archiviando quel servizio. */
export const packagesStoppedBy = (packages, serviceId, services) => (packages || []).filter((p) => p.active
  && (p.items || []).some((it) => it.service_id === serviceId)
  && !archivedIn(p.items, services).length);

/** Il valore del campo «Valido per … giorni» da mandare: un intero, o null
 *  (vuoto = senza scadenza). */
export function validityDaysPayload(value) {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? Math.min(n, MAX_VALIDITY_DAYS) : null;
}
