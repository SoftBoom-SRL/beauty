// notes.js — logica pura delle note di vendita (nessun React).
import { centsToApi, toCents } from './money.js';

/** «YYYY-MM» spostato di n mesi (anche oltre l'anno: 2026-12 + 1 = 2027-01). */
export function shiftMonth(month, n) {
  const [y, m] = month.split('-').map(Number);
  const d = new Date(y, m - 1 + n, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

/** L'importo scritto a mano («20», «20,50», «1.250») → «20.50» per l'API, o null se
 *  non è un importo positivo. */
export function parseAmount(text) {
  const cents = toCents(text);
  return cents > 0 ? centsToApi(cents) : null;
}
