// staff/performance.js — i numeri della linguetta «Performance» che si provano
// senza DOM (test/staff-performance.test.js). Gli altri (incasso, occupazione)
// stanno in lib.js.

/** I servizi svolti del mese in corso (righe di visita chiuse fatte da lei,
 *  anche senza incasso): `known` = il server li manda (una dashboard aperta
 *  durante il deploy parla ancora col server di prima, che non ha
 *  `services_count`: allora il riquadro non compare). */
export function servicesStats(perf) {
  const rows = perf || [];
  const known = rows.some((p) => 'services_count' in p);
  const last = rows.length ? Number(rows[rows.length - 1].services_count ?? 0) : 0;
  return { known, last };
}
