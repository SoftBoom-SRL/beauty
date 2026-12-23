// shop.js — regole del negozio online nella web app: il carrello (righe
// {listing_id, qty}), i totali in centesimi interi come li calcola il server,
// la spedizione, il corpo del checkout e le parole degli stati degli ordini.
// Logica pura, senza React: la provano i test con `node --test`.
//
// Il carrello è solo una proposta: prezzi e disponibilità veri li decide il
// server al checkout (409 se un prodotto è finito nel frattempo). Qui si
// conta in centesimi perché sommando i decimali 0,10 + 0,20 non fa 0,30.

/** Importo decimale dell'API ("18.50") → centesimi interi. */
export const cents = (x) => Math.round(Number(x || 0) * 100);

export const EMPTY_CART = Object.freeze({ lines: [] });

/** Il carrello letto da dove era salvato (localStorage): righe valide o vuoto. */
export function parseCart(raw) {
  const lines = Array.isArray(raw?.lines) ? raw.lines : [];
  const merged = new Map();
  for (const l of lines) {
    const id = Number(l?.listing_id);
    const qty = Math.floor(Number(l?.qty));
    if (!Number.isInteger(id) || id <= 0 || !(qty > 0)) continue;
    merged.set(id, (merged.get(id) || 0) + qty);
  }
  return { lines: [...merged].map(([listing_id, qty]) => ({ listing_id, qty })) };
}

/** Pezzi nel carrello (per il numerino). */
export function cartCount(cart) {
  return (cart?.lines || []).reduce((s, l) => s + l.qty, 0);
}

/** Pezzi di quel prodotto già nel carrello. */
export function qtyInCart(cart, listingId) {
  return (cart?.lines || []).find((l) => l.listing_id === listingId)?.qty || 0;
}

/** Imposta la quantità di un prodotto (0 o meno lo toglie), mai oltre `maxQty`. */
export function setLineQty(cart, listingId, qty, maxQty = Infinity) {
  const n = Math.min(Math.floor(Number(qty) || 0), maxQty);
  const lines = (cart?.lines || []).filter((l) => l.listing_id !== listingId);
  if (n <= 0) return { lines };
  const at = (cart?.lines || []).findIndex((l) => l.listing_id === listingId);
  const line = { listing_id: listingId, qty: n };
  if (at < 0) return { lines: [...lines, line] };
  lines.splice(at, 0, line);   // la riga resta dov'era
  return { lines };
}

/** Aggiunge `qty` pezzi (di solito uno), fino a `maxQty`. */
export function addToCart(cart, listingId, qty = 1, maxQty = Infinity) {
  return setLineQty(cart, listingId, qtyInCart(cart, listingId) + qty, maxQty);
}

/** Le righe del carrello con il prodotto della vetrina e gli importi in centesimi.
 *  `missing`: il prodotto non è più in vetrina; `short`: ce ne sono meno di quanti ne chiede. */
export function cartLines(cart, products) {
  const byId = new Map((products || []).map((p) => [p.id, p]));
  return (cart?.lines || []).map((l) => {
    const product = byId.get(l.listing_id) || null;
    const unitCents = product ? cents(product.price) : 0;
    const maxQty = product ? Number(product.max_qty) || 0 : 0;
    return {
      listingId: l.listing_id,
      qty: l.qty,
      product,
      unitCents,
      amountCents: unitCents * l.qty,
      maxQty,
      missing: !product,
      short: !!product && l.qty > maxQty,
    };
  });
}

/** Il carrello ridotto a quello che si può ordinare adesso: via i prodotti spariti o esauriti,
 *  quantità entro la disponibilità. */
export function fitCart(cart, products) {
  return {
    lines: cartLines(cart, products)
      .filter((l) => !l.missing && l.maxQty > 0)
      .map((l) => ({ listing_id: l.listingId, qty: Math.min(l.qty, l.maxQty) })),
  };
}

/** Spedizione in centesimi, come `shop.orders.shipping_cost_for` del server: zero col
 *  ritiro, zero dalla soglia della spedizione gratuita in su. */
export function shippingCentsFor(shop, fulfilment, subtotalCents) {
  if (fulfilment !== 'shipping' || !shop) return 0;
  if (shop.free_shipping_over != null && subtotalCents >= cents(shop.free_shipping_over)) return 0;
  return cents(shop.shipping_cost);
}

/** { subtotalCents, shippingCents, totalCents, count } dei prodotti ordinabili del carrello. */
export function cartTotals(cart, products, shop, fulfilment) {
  const lines = cartLines(cart, products).filter((l) => !l.missing);
  const subtotalCents = lines.reduce((s, l) => s + l.amountCents, 0);
  const shippingCents = shippingCentsFor(shop, fulfilment, subtotalCents);
  return {
    subtotalCents,
    shippingCents,
    totalCents: subtotalCents + shippingCents,
    count: lines.reduce((s, l) => s + l.qty, 0),
  };
}

/** Al posto della vetrina e del carrello, se il salone ha chiuso il negozio (404). */
export const shopClosedText = (t) => t('Il negozio online non è disponibile in questo momento.', 'The online shop is not available right now.');

/** Il modo di consegna di partenza: il ritiro se c'è, altrimenti la spedizione. */
export function defaultFulfilment(shop) {
  return shop && !shop.pickup_enabled && shop.shipping_enabled ? 'shipping' : 'pickup';
}

const SHIPPING_REQUIRED = ['name', 'address', 'zip', 'city'];

/** I campi dell'indirizzo che mancano per spedire ([] se c'è tutto o se è un ritiro). */
export function shippingMissing(fulfilment, shipping) {
  if (fulfilment !== 'shipping') return [];
  return SHIPPING_REQUIRED.filter((k) => !String(shipping?.[k] || '').trim());
}

/** Il corpo di POST /api/shop/client/checkout: righe, consegna e (solo per la spedizione) l'indirizzo. */
export function checkoutBody(cart, { fulfilment, shipping, notes } = {}) {
  const body = {
    lines: (cart?.lines || []).map((l) => ({ listing_id: l.listing_id, qty: l.qty })),
    fulfilment: fulfilment === 'shipping' ? 'shipping' : 'pickup',
    notes: String(notes || '').trim(),
  };
  if (body.fulfilment === 'shipping') {
    const s = shipping || {};
    body.shipping = {
      name: String(s.name || '').trim(),
      address: String(s.address || '').trim(),
      zip: String(s.zip || '').trim(),
      city: String(s.city || '').trim(),
      province: String(s.province || '').trim(),
      phone: String(s.phone || '').trim(),
    };
  }
  return body;
}

/** Lo stato di un ordine come lo legge la cliente. */
export function orderStatusLabel(order, t) {
  const pickup = order?.fulfilment !== 'shipping';
  switch (order?.status) {
    case 'pending_payment': return order.checkout_url ? t('Da pagare', 'Awaiting payment') : t('Pagamento non completato', 'Payment not completed');
    case 'paid': return t('Pagato · in preparazione', 'Paid · being prepared');
    case 'ready': return pickup ? t('Pronto da ritirare in salone', 'Ready for pickup at the salon') : t('Pronto per la spedizione', 'Ready to ship');
    case 'shipped': return t('Spedito', 'Shipped');
    case 'completed': return pickup ? t('Ritirato', 'Collected') : t('Consegnato', 'Delivered');
    case 'refunded': return order.cancel_reason === 'out_of_stock'
      ? t('Rimborsato: prodotto esaurito', 'Refunded: out of stock')
      : t('Annullato e rimborsato', 'Cancelled and refunded');
    case 'cancelled': return t('Annullato', 'Cancelled');
    default: return order?.status || '';
  }
}

/** Il titolo e la descrizione del prodotto nella lingua della cliente. */
export function productText(product, lang) {
  if (!product) return { title: '', description: '' };
  return lang === 'en'
    ? { title: product.title_en || product.title_it, description: product.description_en || product.description_it }
    : { title: product.title_it, description: product.description_it };
}
