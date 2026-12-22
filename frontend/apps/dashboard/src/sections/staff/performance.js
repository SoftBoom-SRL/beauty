// staff/performance.js — i numeri della linguetta «Performance» che si provano
// senza DOM (test/staff-performance.test.js). Gli altri (incasso, occupazione)
// stanno in lib.js.
import { locationFilterParams } from '../../ui/locationFilter.js';

/** Un conteggio del mese in corso: `services_count` (righe di visita chiuse fatte
 *  da lei, anche senza incasso) o `clients_count` (le clienti servite nel mese).
 *  `known` = il server lo manda (una dashboard aperta durante il deploy parla
 *  ancora col server di prima, che non lo ha: allora il riquadro non compare). */
export function monthCount(perf, key) {
  const rows = perf || [];
  return { known: rows.some((p) => key in p), last: rows.length ? Number(rows[rows.length - 1][key] ?? 0) : 0 };
}

/** I parametri di GET /api/staff/{id}/performance: sei mesi, e la sede solo se
 *  il salone ne ha più d'una e ne è scelta una (rilievo 38). Con «Tutte le
 *  sedi» o una sede sola è la chiamata di sempre. */
export function performanceParams(locations, locationId) {
  return { months: 6, ...locationFilterParams(locations, locationId) };
}
