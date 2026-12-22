// corrections.js — le rettifiche di cassa del titolare (CorrectPayments,
// CashMovementForm, CorrectionsList). Regole pure, provate da `npm test`
// (apps/dashboard/test/pos-rettifiche.test.js).
//
// Un conto battuto in contanti e pagato con la carta restava sbagliato per
// sempre nei totali per metodo; un fondo cassa mancante non aveva un posto.
// Il server (sales.corrections) ha l'ultima parola: qui si prepara il corpo e
// si dice PRIMA del clic quello che rifiuterebbe (totale diverso, motivo
// mancante, nessuna modifica).
import { fmtEurNoFree, toDateStr } from '@youty/shared';
import { centsToApi, centsToEur, toCents } from './money.js';

/** I metodi che una rettifica tocca: denaro contato dalla cassa. Le gift card
 *  restano come sono (hanno scalato il saldo di una carta). */
export const CORRECTABLE_METHODS = ['cash', 'card', 'transfer', 'other'];
/** Come sales.corrections.MIN_REASON. */
export const MIN_REASON = 3;

/** I pagamenti rettificabili della vendita, divisi per giorno del salone
 *  (dal più vecchio) e per cassa: una rettifica ne tocca una alla volta, perché
 *  la cassa di ogni giorno e di ogni sede deve restare quella che era.
 *  `locationId` c'è solo per un saldo incassato in un'altra sede.
 *  → [{ key, day, locationId, ids, cents, payments }] */
export function correctionGroups(payments) {
  const byDay = new Map();
  for (const p of payments || []) {
    if (!CORRECTABLE_METHODS.includes(p.method)) continue;
    const day = p.created_at ? toDateStr(p.created_at) : '';
    const locationId = p.location_id || null;
    const key = `${day}@${locationId || ''}`;
    if (!byDay.has(key)) byDay.set(key, { key, day, locationId, ids: [], cents: 0, payments: [] });
    const g = byDay.get(key);
    g.ids.push(p.id);
    g.cents += toCents(p.amount);
    g.payments.push(p);
  }
  return [...byDay.values()].sort((a, b) => (a.day < b.day ? -1 : a.day > b.day ? 1 : 0));
}

/** «03/11/2026» da «2026-11-03»: il giorno di cassa, uguale nelle due lingue. */
export function dayLabel(day) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(day || ''));
  return m ? `${m[3]}/${m[2]}/${m[1]}` : '';
}

/** Le righe di partenza del modulo: i pagamenti del giorno, un metodo per riga. */
export function initialRows(group) {
  const cents = new Map();
  for (const p of group?.payments || []) cents.set(p.method, (cents.get(p.method) || 0) + toCents(p.amount));
  return [...cents.entries()].map(([method, c], i) => ({ key: 'r' + i, method, amount: centsToEur(c) }));
}

/** {metodo: centesimi} di righe {method, amount}, senza gli zeri. */
function splitOf(rows) {
  const out = {};
  for (const r of rows || []) {
    const c = toCents(r.amount);
    if (!c) continue;
    out[r.method] = (out[r.method] || 0) + c;
  }
  return out;
}

const sameSplit = (a, b) => {
  const ka = Object.keys(a).sort();
  const kb = Object.keys(b).sort();
  return ka.length === kb.length && ka.every((k, i) => k === kb[i] && a[k] === b[k]);
};

/** Cosa manca perché la rettifica passi, in una frase; '' se va bene. */
export function correctionError(rows, group, reason, t) {
  const filled = (rows || []).filter((r) => toCents(r.amount) > 0);
  if (!filled.length) return t('Indica i pagamenti corretti', 'Enter the corrected payments');
  if (filled.some((r) => !CORRECTABLE_METHODS.includes(r.method))) {
    return t('Metodo non ammesso: contanti, carta, bonifico o altro', 'Method not allowed: cash, card, transfer or other');
  }
  const total = filled.reduce((s, r) => s + toCents(r.amount), 0);
  if (total !== group.cents) {
    const amount = centsToEur(group.cents);
    return t(`Il totale deve restare ${fmtEurNoFree(amount, 'it')}`, `The total must stay ${fmtEurNoFree(amount, 'en')}`);
  }
  if (sameSplit(splitOf(filled), splitOf(group.payments))) {
    return t('I pagamenti sono già così', 'Payments are already like this');
  }
  if (String(reason || '').trim().length < MIN_REASON) return t('Scrivi il motivo della rettifica', 'Write the reason for the correction');
  return '';
}

/** Il corpo di POST /api/sales/{id}/correct-payments. */
export function correctionBody(rows, group, reason) {
  return {
    payments: (rows || []).filter((r) => toCents(r.amount) > 0).map((r) => ({ method: r.method, amount: centsToApi(toCents(r.amount)) })),
    payment_ids: [...group.ids],
    reason: String(reason || '').trim(),
  };
}

/** Quanto manca (o avanza) rispetto al totale da tenere, in centesimi. */
export const correctionGap = (rows, group) => group.cents - (rows || []).reduce((s, r) => s + toCents(r.amount), 0);

/* ---- movimento di cassa manuale ---- */

/** Cosa manca per registrare il movimento; '' se va bene. `amount` è il testo
 *  digitato (sempre positivo: il verso lo dice `direction`). */
export function movementError({ amount, method, reason, day, today }, t) {
  if (!toCents(amount)) return t("Indica l'importo", 'Enter the amount');
  if (!CORRECTABLE_METHODS.includes(method)) return t('Scegli il metodo', 'Choose the method');
  if (day && today && day > today) return t('Il giorno non può essere nel futuro', 'The day cannot be in the future');
  if (String(reason || '').trim().length < MIN_REASON) return t('Scrivi il motivo del movimento', 'Write the reason for the movement');
  return '';
}

/** Il corpo di POST /api/sales/cash-movements: entrata positiva, uscita negativa. */
export function movementBody({ amount, direction, method, reason, day, locationId }) {
  const cents = toCents(amount);
  const body = { amount: centsToApi(direction === 'out' ? -cents : cents), method, reason: String(reason || '').trim(), day };
  if (locationId) body.location_id = locationId;
  return body;
}

/* ---- registro delle rettifiche ---- */

/** «Contanti € 60,00 + Carta € 40,00» di una fotografia {payments:[{method, amount}]}. */
export function paymentsText(snapshot, methodLabel, money) {
  return (snapshot?.payments || []).map((p) => `${methodLabel(p.method)} ${money(p.amount)}`).join(' + ');
}

/** Il testo di una riga del registro: per i pagamenti «prima → dopo», per un
 *  movimento il verso, l'importo e il metodo. */
export function correctionText(item, { t, methodLabel, money }) {
  if (item.kind === 'movement') {
    const amount = Number(item.after?.amount || 0);
    const verse = amount < 0 ? t('Uscita', 'Out') : t('Entrata', 'In');
    return `${verse} ${money(Math.abs(amount))} · ${methodLabel(item.after?.method)}`;
  }
  return `${paymentsText(item.before, methodLabel, money)} → ${paymentsText(item.after, methodLabel, money)}`;
}
