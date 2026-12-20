// stock.js — la giacenza che il banco (CartTab, ProductGrid) e il check-out di
// una visita (SellModal, LinePicker) mostrano e controllano.
// Regole pure, provate da `npm test` (apps/dashboard/test/pos-giacenza.test.js).
//
// Con le giacenze per sede accese la vendita scarica dalla SUA sede, ma il
// banco mostrava e controllava `stock_qty`, il totale del salone: a Mare,
// con tutta la merce al Centro, si leggeva «5 pz», si incassava e solo alla
// conferma arrivava «Giacenza insufficiente a Mare». Spente (di serie), è il
// banco di sempre.
import { posLocationParams } from '../../app/locationAccess.js';
import { byLocationOn, levelAt } from '../magazzino/locations.js';

/** La sede da cui la vendita al banco scarica la merce, con le giacenze per sede
 *  accese: quella della vendita (`posLocationParams`), altrimenti la predefinita,
 *  come `inventory.locations.resolve_location` sul server. null = spente. */
export function saleStockLocation(settings, salon, activeLocationId) {
  if (!byLocationOn(settings)) return null;
  return posLocationParams(salon, activeLocationId).location_id ?? settings.default_location_id ?? null;
}

/** { qty, state } del prodotto al banco: senza sede (giacenze per sede spente) il
 *  totale di sempre, `stock_qty` e `stock_state`; con la sede, la sua giacenza
 *  (zero se la sede non ne ha). `qty` null = giacenza non nota, nessun controllo. */
export function saleStock(product, stockLocationId) {
  if (stockLocationId == null) {
    return { qty: product?.stock_qty != null ? Number(product.stock_qty) : null, state: product?.stock_state };
  }
  const level = levelAt(product, stockLocationId);
  return { qty: level.qty, state: level.state };
}

/* ---- check-out di una visita (SellModal) ----
 * La vendita del check-out ha la sede della visita (`sales.checkout`), e con le
 * giacenze per sede accese scarica da lì (o dalla predefinita, se la visita non
 * ha sede). Il check-out non mostrava né controllava niente: si aggiungeva il
 * terzo shampoo con due soli pezzi a Mare e il 422 «Giacenza insufficiente a
 * Mare» arrivava solo alla conferma. Spente, il check-out è quello di sempre:
 * nessuna cifra, nessun controllo. */

/** La sede da cui il check-out della visita scarica la merce; null = nessuna
 *  cifra e nessun controllo: giacenze per sede spente, oppure una sede che chi
 *  incassa non vede (le sue righe non arrivano, e lo zero sarebbe inventato). */
export function visitStockLocation(settings, appt, visibleLocations) {
  if (!byLocationOn(settings)) return null;
  const id = appt?.location_id ?? settings.default_location_id ?? null;
  if (id == null) return null;
  if (Array.isArray(visibleLocations) && !visibleLocations.some((l) => l.id === id)) return null;
  return id;
}

/** { qty, state } della giacenza al check-out, o null senza sede (nessuna cifra). */
export const visitStock = (product, stockLocationId) => (
  stockLocationId == null ? null : saleStock(product, stockLocationId)
);

/** I pezzi del prodotto già nel conto, in tutti i blocchi: anche gli omaggi
 *  scaricano il magazzino (`deduct_stock_for_sale`). */
export const qtyInLines = (lines, productId) => (lines || [])
  .filter((l) => l.line_type === 'product' && l.product_id === productId)
  .reduce((s, l) => s + (Number(l.qty) || 0), 0);

/** Vero se un pezzo in più del prodotto supera la giacenza della sede (`stock`
 *  di `visitStock`; null = giacenza non nota, nessun controllo). */
export function overStock(lines, product, stock, add = 1) {
  if (stock == null || stock.qty == null) return false;
  return qtyInLines(lines, product?.id) + add > stock.qty;
}
