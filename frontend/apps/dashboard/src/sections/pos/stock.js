// stock.js — la giacenza che il banco mostra e controlla (CartTab, ProductGrid).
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
