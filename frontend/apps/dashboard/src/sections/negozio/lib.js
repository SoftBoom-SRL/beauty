// lib.js — regole pure del Negozio online: stati e azioni degli ordini, prodotti
// che si possono mettere in vetrina, il segno «in vetrina» del Magazzino, il
// corpo delle impostazioni. Senza import da '@youty/shared': si provano con
// `npm test` (apps/dashboard/test/negozio.test.js).
import { centsToApi, toCents } from '../pos/money.js';

/** Stati in cui i soldi sono arrivati e l'ordine è ancora in piedi. */
export const PAID_STATUSES = ['paid', 'ready', 'shipped', 'completed'];

/** Etichetta e colori (variabili CSS) dello stato di un ordine. */
export function orderStatusMeta(status, t) {
  switch (status) {
    case 'pending_payment': return { label: t('In attesa di pagamento', 'Awaiting payment'), color: 'var(--muted)', tint: 'var(--surface-2)' };
    case 'paid': return { label: t('Pagato · da preparare', 'Paid · to prepare'), color: 'var(--clay-ink)', tint: 'var(--clay-tint)' };
    case 'ready': return { label: t('Pronto', 'Ready'), color: 'var(--ok)', tint: 'var(--ok-tint)' };
    case 'shipped': return { label: t('Spedito', 'Shipped'), color: 'var(--ok)', tint: 'var(--ok-tint)' };
    case 'completed': return { label: t('Completato', 'Completed'), color: 'var(--muted)', tint: 'var(--surface-2)' };
    case 'cancelled': return { label: t('Annullato', 'Cancelled'), color: 'var(--muted)', tint: 'var(--surface-2)' };
    case 'refunded': return { label: t('Rimborsato', 'Refunded'), color: 'var(--danger)', tint: 'var(--danger-tint)' };
    default: return { label: status || '—', color: 'var(--muted)', tint: 'var(--surface-2)' };
  }
}

/** Lo stato da mostrare per un ordine: come `orderStatusMeta`, ma un ordine in
 *  attesa col link di pagamento già scaduto (`checkout_url` vuoto) dice che
 *  non è stato pagato, invece di sembrare ancora in corso (succede se Stripe
 *  non manda l'evento della scadenza). */
export function orderBadge(order, t) {
  if (order?.status === 'pending_payment' && !order.checkout_url) {
    return { label: t('Non pagato · link scaduto', 'Unpaid · link expired'), color: 'var(--muted)', tint: 'var(--surface-2)' };
  }
  return orderStatusMeta(order?.status, t);
}

/** Perché un ordine è stato chiuso senza essere evaso ("" se non c'è niente da dire). */
export function cancelReasonLabel(reason, t) {
  switch (reason) {
    case 'expired': return t('Pagamento non completato in tempo', 'Payment not completed in time');
    // senza «rimborsato»: il rimborso può non essere riuscito, e lo dice lo stato
    case 'out_of_stock': return t('Prodotto esaurito al momento del pagamento', 'Out of stock when paid');
    case 'staff': return t('Annullato dal salone', 'Cancelled by the salon');
    case 'stripe': return t('Rimborso fatto dalla dashboard di Stripe', 'Refund made from the Stripe dashboard');
    case 'payment_failed': return t('Pagamento non riuscito', 'Payment failed');
    case 'checkout_failed': return t('Pagamento non avviato', 'Payment not started');
    // la cliente ha rifatto il carrello prima di pagare: vale l'ordine nuovo
    case 'replaced': return t('Sostituito da un nuovo ordine della cliente', 'Replaced by a newer order from the client');
    case 'stripe_disconnected': return t('Stripe scollegato prima del pagamento', 'Stripe disconnected before the payment');
    default: return '';
  }
}

/** I filtri della lista ordini: [valore di `status`, etichetta]. Il primo è quello di partenza. */
export function orderFilters(t) {
  return [
    ['open', t('Da evadere', 'To fulfil')],
    ['pending', t('In attesa di pagamento', 'Awaiting payment')],
    ['done', t('Completati', 'Completed')],
    ['closed', t('Annullati e rimborsati', 'Cancelled and refunded')],
    ['', t('Tutti', 'All')],
  ];
}

/** Le azioni possibili su un ordine, nell'ordine in cui si mostrano.
 *  { key, status?, label, tracking?, danger?, ownerOnly? }: `status` è il nuovo
 *  stato (POST /status); `cancel` e `refund` passano da POST /cancel. Il
 *  rimborso lo fa il titolare (`ownerOnly`): gli altri lo vedono spento. */
export function orderActions(order, t) {
  if (!order) return [];
  const pickup = order.fulfilment !== 'shipping';
  const s = order.status;
  const acts = [];
  if (s === 'paid') {
    acts.push({ key: 'ready', status: 'ready', label: pickup ? t('Pronto per il ritiro', 'Ready for pickup') : t('Pronto da spedire', 'Ready to ship') });
  }
  if (!pickup && (s === 'paid' || s === 'ready')) {
    acts.push({ key: 'shipped', status: 'shipped', label: t('Spedito', 'Shipped'), tracking: true });
  }
  if (s === 'paid' || s === 'ready' || s === 'shipped') {
    acts.push({ key: 'completed', status: 'completed', label: pickup ? t('Ritirato', 'Collected') : t('Consegnato', 'Delivered') });
  }
  if (s === 'pending_payment') {
    acts.push({ key: 'cancel', label: t('Annulla ordine', 'Cancel order'), danger: true });
  }
  if (PAID_STATUSES.includes(s) || order.refund_due) {
    acts.push({
      key: 'refund', danger: true, ownerOnly: true,
      label: order.refund_due ? t('Rimborsa', 'Refund') : t('Annulla e rimborsa', 'Cancel and refund'),
    });
  }
  return acts;
}

/** Quanto resta da restituire di un ordine: il totale meno quello che è già
 *  tornato alla cliente (un rimborso parziale si fa dalla dashboard di Stripe). */
export const refundLeft = (order) => centsToApi(Math.max(0, toCents(order?.total) - toCents(order?.refunded_amount || 0)));

/** L'ordine è stato rimborsato solo in parte: una parte è tornata, il resto no. */
export const partlyRefunded = (order) => toCents(order?.refunded_amount || 0) > 0 && toCents(refundLeft(order)) > 0;

/** Che cosa succede confermando il rimborso di un ordine, come lo registra il server
 *  (`shop.orders._close_refunded`). `paidToday`: oggi è il giorno del pagamento, sul
 *  calendario del salone. Il testo diceva sempre che la vendita si annulla in cassa,
 *  ma dal giorno dopo resta dov'è e il rimborso esce dalla cassa di oggi: a sera la
 *  cassa non tornava con quello che la conferma aveva annunciato (02-16 della
 *  revisione del 22/12/2026). */
export function refundDetail(order, paidToday, t) {
  if (order.refund_due || !order.sale_id) {
    return t('Il rimborso parte su Stripe. In cassa e in magazzino non cambia niente. Non si può tornare indietro.',
      'The refund starts on Stripe. Nothing changes at the register or in stock. This cannot be undone.');
  }
  if (paidToday) {
    return t('Il rimborso parte su Stripe, i prodotti tornano a magazzino e la vendita si annulla in cassa (con i punti fedeltà). Non si può tornare indietro.',
      'The refund starts on Stripe, products go back to stock and the sale is voided at the register (with loyalty points). This cannot be undone.');
  }
  return t('Il rimborso parte su Stripe, i prodotti tornano a magazzino e i punti fedeltà si tolgono. La vendita resta nel giorno in cui è stata pagata: il rimborso esce dalla cassa di oggi. Non si può tornare indietro.',
    'The refund starts on Stripe, products go back to stock and the loyalty points are removed. The sale stays on the day it was paid: the refund leaves today’s register. This cannot be undone.');
}

/** «Shampoo ×2, Maschera»: le righe dell'ordine in una riga. */
export function linesSummary(lines) {
  return (lines || []).map((l) => (Number(l.qty) > 1 ? `${l.name} ×${l.qty}` : l.name)).join(', ');
}

/** I prodotti del magazzino che si possono mettere in vetrina: attivi, non a uso
 *  interno, non già in vetrina, che contengono `q` (nome, marca o SKU); per nome. */
export function listingCandidates(products, listings, q = '') {
  const listed = new Set((listings || []).map((l) => l.product_id));
  const needle = String(q || '').trim().toLowerCase();
  return (products || [])
    .filter((p) => p.active !== false && p.usage !== 'internal' && !listed.has(p.id))
    .filter((p) => !needle || [p.name, p.brand, p.sku].some((v) => String(v || '').toLowerCase().includes(needle)))
    .sort((a, b) => String(a.name).localeCompare(String(b.name), 'it'));
}

/** Perché le clienti non vedono un prodotto che è in vetrina ("" se lo vedono, o se
 *  l'ha spento il salone con l'interruttore). Senza prezzo non si può ordinare. */
export function listingProblem(listing, t) {
  if (!listing.product_active || listing.usage === 'internal') return t('non vendibile in magazzino', 'not for sale in inventory');
  if (!(toCents(listing.price) > 0)) return t('senza prezzo: le clienti non lo vedono', 'no price: clients do not see it');
  return '';
}

/** Il segno «in vetrina online» di un prodotto del Magazzino, o null se non c'è.
 *  `showcase` è la risposta di GET /api/shop/showcase ({ enabled, product_ids }):
 *  con il negozio spento il segno resta, ma spento, e dice perché. */
export function showcaseBadge(productId, showcase, t) {
  if (!showcase || !(showcase.product_ids || []).includes(productId)) return null;
  return showcase.enabled
    ? { label: t('In vetrina online', 'In online shop'), muted: false, title: '' }
    : { label: t('In vetrina', 'In showcase'), muted: true, title: t('Il negozio online è spento', 'The online shop is off') };
}

/** Le impostazioni come le scrive il modulo → corpo del PUT /api/shop/settings.
 *  Gli importi passano dai centesimi (due decimali, mai un float); la soglia
 *  della spedizione gratuita vuota = null (mai gratuita). */
export function settingsBody(draft) {
  const amount = (v) => centsToApi(toCents(v));
  const threshold = String(draft.free_shipping_over ?? '').trim();
  return {
    pickup_enabled: !!draft.pickup_enabled,
    shipping_enabled: !!draft.shipping_enabled,
    shipping_cost: amount(draft.shipping_cost),
    free_shipping_over: threshold === '' ? null : amount(threshold),
    terms_it: String(draft.terms_it || '').trim(),
    terms_en: String(draft.terms_en || '').trim(),
    notify_email: String(draft.notify_email || '').trim(),
  };
}

/** Il prezzo online scritto nel modulo → valore per l'API: vuoto = null (il
 *  prezzo del prodotto), undefined = non valido (zero o non un numero). */
export function onlinePriceBody(value) {
  const s = String(value ?? '').trim();
  if (s === '') return null;
  const cents = toCents(s);
  return cents > 0 ? centsToApi(cents) : undefined;
}
