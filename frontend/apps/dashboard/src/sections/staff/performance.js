// staff/performance.js — i numeri della linguetta «Performance» che si provano
// senza DOM (test/staff-performance.test.js). Gli altri (incasso, occupazione)
// stanno in lib.js.
import { locationFilterParams } from '../../ui/locationFilter.js';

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

/** I parametri di GET /api/staff/{id}/performance: sei mesi, e la sede solo se
 *  il salone ne ha più d'una e ne è scelta una (rilievo 38). Con «Tutte le
 *  sedi» o una sede sola è la chiamata di sempre. */
export function performanceParams(locations, locationId) {
  return { months: 6, ...locationFilterParams(locations, locationId) };
}
