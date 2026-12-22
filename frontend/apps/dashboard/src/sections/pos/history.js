// history.js — le righe dello storico vendite (HistoryTab) e dello storico della
// cliente (clienti/tabs/StoricoTab). Regole pure, provate da `npm test`
// (apps/dashboard/test/pos-history.test.js).
import { nameIn, toDateStr } from '@youty/shared';
import { locationName } from '../../app/locationAccess.js';
import { toCents } from './money.js';

/** Vero se il pagamento è arrivato in un giorno diverso da quello della
 *  vendita: un saldo di un conto lasciato da pagare. Giorni del salone. */
export const paidLater = (p, sale) => !!(p?.created_at && sale?.created_at) && toDateStr(p.created_at) !== toDateStr(sale.created_at);

/** Le altre sedi in cui la cliente ha lasciato dei conti da saldare, per nome e
 *  una volta sola; [] se sono tutti della sede che incassa (o di nessuna). Il
 *  debito è col salone: si paga dove ci si trova, ma chi è in cassa deve sapere
 *  che quel conto non lo trova nel suo storico. */
export function dueLocationNames(sales, salon, cashLocationId) {
  const ids = (sales || []).map((s) => s.location_id).filter((id) => id && id !== cashLocationId);
  return [...new Set(ids)].map((id) => locationName(salon, id)).filter(Boolean);
}

/** I rimborsi della vendita fatti in un giorno successivo (ordini online
 *  rimborsati dopo il pagamento), dal primo; [] senza, anche da un server di
 *  prima che non manda il campo. La vendita resta nel suo giorno: senza questa
 *  riga nello Storico sembrava ancora pagata e basta. */
export const saleRefunds = (sale) => (Array.isArray(sale?.refunds) ? sale.refunds : []);

/** Che cosa smette di valere annullando l'incasso: gift card, sedute dei
 *  pacchetti ed Exclusive Card emesse da quel conto (`_undo_issued` del server),
 *  una frase per tipo; [] se non ne ha. La conferma parlava solo di storico e
 *  magazzino, e la carta già in mano alla cliente non funzionava più senza che
 *  nessuno l'avesse letto (10-10 della revisione del 22/12/2026). */
export function voidedCards(sale, t) {
  const of = (type) => (sale?.lines || []).filter((l) => l.line_type === type);
  const gifts = of('gift_card').map((l) => l.gift_card_code).filter(Boolean);
  const packages = of('package');
  const names = [...new Set(packages.map((l) => l.package_name).filter(Boolean))].join(', ');
  return [
    gifts.length === 1 && t(`La gift card ${gifts[0]} non varrà più, anche se è già stata consegnata.`, `Gift card ${gifts[0]} will stop working, even if it was already handed over.`),
    gifts.length > 1 && t(`Le gift card ${gifts.join(', ')} non varranno più, anche se sono già state consegnate.`, `Gift cards ${gifts.join(', ')} will stop working, even if they were already handed over.`),
    packages.length > 0 && t(`Le sedute prepagate${names && ` (${names})`} non varranno più.`, `The prepaid sessions${names && ` (${names})`} will stop working.`),
    of('membership').length > 0 && t('L’Exclusive Card torna com’era prima di questo conto.', 'The Exclusive Card goes back to how it was before this sale.'),
  ].filter(Boolean);
}

/** Importo della riga PRIMA del buono sconto, come su uno scontrino: righe,
 *  poi «Buono −X», poi il totale. Il server ora scrive `amount` al netto della
 *  quota di buono della riga (`coupon_share`), così le righe sommano il totale
 *  (per il fatturato per operatrice); senza il campo `amount` è già il lordo. */
export const lineGrossCents = (l) => toCents(l.amount) + toCents(l.coupon_share || 0);

/** L'icona di una riga di vendita, dal suo tipo. */
export const saleLineIcon = (lineType) => (
  { gift_card: 'gift', service: 'scissors', package: 'tag', membership: 'star' }[lineType] || 'box');

/** Nome da mostrare per una riga di vendita.
 *  I servizi si leggevano «Servizio #12» (05-17, 14-11): ora vale il nome del
 *  listino (nella lingua della dashboard) o `service_name` della risposta
 *  (contratto C14). Una riga servizio SENZA servizio è la vendita-caparra o
 *  l'addebito di un no-show, che prima comparivano come «Servizio #», oppure la
 *  spedizione di un ordine online. Quella e la quota dell'Exclusive Card si
 *  leggevano «Caparra», e chi controllava la cassa cercava un appuntamento che
 *  non c'era (10-05 della revisione del 22/12/2026). */
export function saleLineLabel(l, sale, { services = [], lang = 'it', t }) {
  if (l.line_type === 'gift_card') return 'Gift card' + (l.gift_card_code ? ' · ' + l.gift_card_code : '');
  if (l.line_type === 'package') return t('Pacchetto', 'Package') + (l.package_name ? ' · ' + l.package_name : '');
  if (l.line_type === 'membership') return 'Exclusive Card';
  if (l.line_type === 'product') return l.product_name || t('Prodotto', 'Product') + (l.product_id != null ? ' #' + l.product_id : '');
  const svc = l.service_id != null ? services.find((s) => s.id === l.service_id) : null;
  if (svc) return nameIn(svc, lang);
  if (l.service_name) return l.service_name;
  if (l.service_id == null && sale?.kind === 'pos') {
    // la spedizione sta sempre accanto ai suoi prodotti; caparra e no-show sono
    // vendite di una riga sola, agganciate a `deposit_appointment_id` e a `appointment_id`
    if (sale.lines?.some((x) => x.line_type === 'product')) return t('Spedizione', 'Shipping');
    if (sale.deposit_appointment_id != null || sale.appointment_id == null) return t('Caparra', 'Deposit');
    return t('Addebito mancata presentazione', 'No-show charge');
  }
  return t('Servizio', 'Service') + (l.service_id != null ? ' #' + l.service_id : '');
}
