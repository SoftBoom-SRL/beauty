// locations.js — Magazzino: le giacenze per sede (inventory.locations sul server).
// Regole pure, provate da `npm test` (apps/dashboard/test/magazzino-sedi.test.js).
//
// Spente (di serie) il magazzino è quello di sempre: nessun selettore, nessuna
// colonna, e i corpi delle chiamate sono identici a prima (`withLocation`).
// Accese dal titolare, ogni sede ha la sua giacenza (`product.stock_levels`,
// solo le sedi che chi guarda vede) e `stock_qty` resta il totale del salone.
import { amountText } from '@youty/shared';

/** Sopra la soglia ma entro questo multiplo la sede è «vicino alla soglia»:
 *  come `inventory.models.STOCK_WARNING_FACTOR` sul server. */
export const STOCK_WARNING_FACTOR = 1.5;

/** Vero se le giacenze per sede sono accese (`GET /api/inventory/location-stock`). */
export const byLocationOn = (settings) => !!settings?.enabled;

/** Il pulsante «Sedi» del magazzino: solo il titolare, e solo se serve — con più
 *  sedi, oppure se l'interruttore è acceso (per poterlo spegnere). */
export function showLocationSwitch({ isOwner, salonLocations, settings }) {
  return !!isOwner && ((salonLocations?.length || 0) > 1 || byLocationOn(settings));
}

/** low / warning / ok come `locations.level_state` del server. */
export function levelState(qty, threshold) {
  const q = Number(qty) || 0;
  const min = Number(threshold) || 0;
  if (q <= min) return 'low';
  if (q <= min * STOCK_WARNING_FACTOR) return 'warning';
  return 'ok';
}

/** La giacenza del prodotto nella sede: la riga del server, o zero se la sede
 *  non ne ha (il server non manda le sedi vuote). `min` è la scorta minima che
 *  vale per la sede: la sua se scritta, altrimenti quella del prodotto. */
export function levelAt(product, locationId) {
  const row = (product?.stock_levels || []).find((l) => l.location_id === locationId);
  const own = row && row.min_threshold != null ? row.min_threshold : null;
  const min = own != null ? Number(own) : Number(product?.min_threshold) || 0;
  const qty = row ? Number(row.qty) || 0 : 0;
  return { qty, min, ownMin: own != null ? Number(own) : null, state: row?.stock_state || levelState(qty, min) };
}

/** Il prodotto visto da una sede: giacenza, scorta minima e stato sono i suoi.
 *  Senza sede (null) il prodotto com'è, coi totali del salone. */
export function atLocation(product, locationId) {
  if (locationId == null) return product;
  const { qty, min, state } = levelAt(product, locationId);
  return { ...product, stock_qty: qty, min_threshold: min, stock_state: state };
}

/** Le scorte che mancano in una sede mentre nel totale del salone bastano: non
 *  sono da riordinare, sono da spostare. Contano solo le sedi che quel prodotto
 *  l'hanno tenuto (il server ne manda la riga, anche a zero): una sede che non
 *  l'ha mai avuto non è scoperta. Le più scoperte prima, poi per nome.
 *  → [{ product, location, qty, min }] */
export function locationShortages(products, locations) {
  const out = [];
  for (const product of products || []) {
    if (!product.active || product.stock_state === 'low') continue;
    for (const location of locations || []) {
      if (!(product.stock_levels || []).some((l) => l.location_id === location.id)) continue;
      const { qty, min, state } = levelAt(product, location.id);
      if (state === 'low') out.push({ product, location, qty, min });
    }
  }
  return out.sort((a, b) => (b.min - b.qty) - (a.min - a.qty) || String(a.product.name).localeCompare(String(b.product.name)));
}

/** «Centro 3 · Mare 0»: la giacenza di ogni sede, nell'ordine delle sedi. */
export function levelsLine(product, locations, fmt = String) {
  return (locations || []).map((loc) => `${loc.name} ${fmt(levelAt(product, loc.id).qty)}`).join(' · ');
}

/** La sede proposta per un movimento: quella scelta nel filtro, poi la sede
 *  attiva della postazione, poi l'unica che la persona vede. null = da scegliere. */
export function defaultMoveLocation({ selected, activeId, locations }) {
  const ids = (locations || []).map((l) => l.id);
  if (selected != null && selected !== 'all' && ids.includes(selected)) return selected;
  if (activeId != null && ids.includes(activeId)) return activeId;
  return ids.length === 1 ? ids[0] : null;
}

/** Le sedi verso cui trasferire: quelle che la persona vede, tranne la partenza. */
export const transferTargets = (locations, fromId) => (locations || []).filter((l) => l.id !== fromId);

/** Il corpo di un movimento con la sede: spente le giacenze per sede, è il corpo
 *  di prima, tale e quale; accese, porta `location_id` (e `to_location_id` per il
 *  trasferimento). */
export function withLocation(body, { on, locationId, toLocationId } = {}) {
  if (!on) return body;
  const out = { ...body, location_id: locationId };
  if (toLocationId != null) out.to_location_id = toLocationId;
  return out;
}

/** Cosa manca per confermare un movimento con le giacenze per sede ('' = niente). */
export function locationMissing({ on, locationId, transfer, toLocationId }, t) {
  if (!on) return '';
  if (locationId == null) return t('Scegli la sede', 'Choose the location');
  if (transfer && toLocationId == null) return t('Scegli la sede di arrivo', 'Choose the destination');
  return '';
}

/** La scorta minima scritta in un campo → il valore per il server: vuoto = quella del prodotto (null). */
export function thresholdValue(text) {
  const s = String(text ?? '').trim();
  if (!s) return null;
  if (!/^[\d.,]+$/.test(s) || !amountText(s)) return undefined; // non valido
  return Number(amountText(s));
}
