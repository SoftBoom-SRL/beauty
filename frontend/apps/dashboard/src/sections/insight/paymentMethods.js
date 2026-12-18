// insight/paymentMethods.js — il riquadro «Incassi per metodo» di Analisi dati,
// la parte che si prova senza DOM (test/insight.test.js).
//
// GET /api/insights/payment-methods dà, metodo per metodo, i pagamenti arrivati
// nel periodo, le rettifiche del titolare e i rimborsi (caparre e vendite di
// prima), con la regola della Cassa del giorno: `cash_in` è lo stesso
// «Incassato». Le gift card sono pagamenti ma non denaro nuovo (entrato quando
// la carta fu venduta): stanno in fondo, fuori dal totale.
import { methodLabel } from '../pos/lib.js';

const num = (v) => Number(v || 0);
const cents = (v) => Math.round(num(v) * 100);

/** Le righe del riquadro: un metodo per riga (prima quelli che fanno l'incassato,
 *  poi le gift card), con la quota sull'incassato per la barretta (0–100). */
export function methodRows(data, t) {
  const rows = (data?.methods || []).map((r) => ({
    key: r.method,
    label: methodLabel(r.method, t),
    payments: num(r.payments),
    adjustments: num(r.adjustments),
    refunds: num(r.refunds),
    net: num(r.net),
    giftCard: r.method === 'gift_card',
  }));
  const top = Math.max(0, ...rows.filter((r) => !r.giftCard).map((r) => r.net));
  return [...rows.filter((r) => !r.giftCard), ...rows.filter((r) => r.giftCard)].map((r) => ({
    ...r,
    share: !r.giftCard && top > 0 ? Math.max(0, Math.round((r.net / top) * 100)) : 0,
  }));
}

/** Il dettaglio sotto l'importo di una riga: rettifiche e rimborsi, se ci sono
 *  ("" altrimenti). `eur` formatta gli euro. */
export function methodDetail(row, eur, t) {
  const parts = [];
  if (cents(row.adjustments) !== 0) {
    parts.push(t(`rettifiche ${cents(row.adjustments) > 0 ? '+' : '−'}${eur(Math.abs(row.adjustments))}`,
      `adjustments ${cents(row.adjustments) > 0 ? '+' : '−'}${eur(Math.abs(row.adjustments))}`));
  }
  if (cents(row.refunds) !== 0) parts.push(t(`rimborsi −${eur(row.refunds)}`, `refunds −${eur(row.refunds)}`));
  if (!parts.length) return '';
  return t(`pagamenti ${eur(row.payments)}`, `payments ${eur(row.payments)}`) + ' · ' + parts.join(' · ');
}

/** Vero se nel periodo non c'è niente da mostrare. */
export function methodsEmpty(data) {
  return !(data?.methods || []).length;
}
