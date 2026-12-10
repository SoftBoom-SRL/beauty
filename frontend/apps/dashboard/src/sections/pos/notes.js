// notes.js — logica pura delle note di vendita (nessun React).

/** «YYYY-MM» spostato di n mesi (anche oltre l'anno: 2026-12 + 1 = 2027-01). */
export function shiftMonth(month, n) {
  const [y, m] = month.split('-').map(Number);
  const d = new Date(y, m - 1 + n, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

/** L'importo scritto a mano («20», «20,50», «1.250,00») → stringa «20.50» per
 *  l'API, o null se non è un importo positivo. Niente float: si lavora sul testo,
 *  come per i soldi altrove (centesimi interi). */
export function parseAmount(text) {
  let s = String(text ?? '').trim().replace(/[€\s]/g, '');
  if (!s) return null;
  if (s.includes(',')) s = s.replace(/\./g, '').replace(',', '.');
  if (!/^\d+(\.\d{1,2})?$/.test(s)) return null;
  return Number(s) > 0 ? s : null;
}
