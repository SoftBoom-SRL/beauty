// alerts.js — Magazzino: il riquadro «Sotto scorta» e gli avvisi per email
// (LowStockBanner, StockAlertsModal). Regole pure, provate da `npm test`
// (apps/dashboard/test/magazzino-avvisi.test.js).

/** I prodotti attivi sotto la scorta minima, i più scoperti prima (quanto
 *  manca alla soglia), poi per nome. È la stessa regola del contatore
 *  «Sottoscorta» e del filtro «Sotto soglia»: `stock_state` del server. */
export function lowStockList(products) {
  const gap = (p) => Number(p.min_threshold || 0) - Number(p.stock_qty || 0);
  return (products || [])
    .filter((p) => p.active && p.stock_state === 'low')
    .sort((a, b) => gap(b) - gap(a) || String(a.name).localeCompare(String(b.name)));
}

/** «Tinta 6.0, Shampoo e altri 3»: i primi `max` nomi, poi quanti restano. */
export function lowStockNames(list, t, max = 3) {
  const names = (list || []).slice(0, max).map((p) => p.name);
  const rest = (list || []).length - names.length;
  if (!names.length) return '';
  if (rest <= 0) return names.join(', ');
  return names.join(', ') + ' ' + t(`e altri ${rest}`, `and ${rest} more`);
}

/** Il testo del campo destinatari → elenco di email (virgole, punti e virgola,
 *  spazi o a capo), minuscole, senza doppioni. Il server le rivalida. */
export function parseRecipients(text) {
  const out = [];
  for (const raw of String(text || '').split(/[\s,;]+/)) {
    const email = raw.trim().toLowerCase();
    if (email && !out.includes(email)) out.push(email);
  }
  return out;
}

/** Al massimo 5 destinatari, come il server (inventory.alerts.MAX_RECIPIENTS). */
export const MAX_RECIPIENTS = 5;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/** Cosa non va nei destinatari, in una frase; '' se vanno bene. */
export function recipientsError(list, t) {
  const bad = (list || []).find((e) => !EMAIL_RE.test(e));
  if (bad) return t(`Indirizzo email non valido: ${bad}`, `Invalid email address: ${bad}`);
  if ((list || []).length > MAX_RECIPIENTS) return t(`Al massimo ${MAX_RECIPIENTS} destinatari`, `At most ${MAX_RECIPIENTS} recipients`);
  return '';
}
