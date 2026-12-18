// app/locationPrices.js — il listino per sede visto dalla dashboard: il
// servizio come lo vede una sede (prezzo, durata, se lì si prenota) e la
// tabella «Prezzi per sede» della scheda del servizio. Le regole sono quelle
// del server (catalog.services.terms_for): nessuna riga per la sede = il
// listino del salone, prezzo o durata vuoti = quelli del listino. Senza, la
// nuova prenotazione in una sede con un prezzo suo mostrava il prezzo del
// centro e la visita nasceva con quello della sede.
// Logica pura, senza import: la caricano i test con `node --test`.

/** La riga di `location_prices` del servizio per quella sede, o null. */
const rowFor = (service, locationId) => (
  locationId == null ? null : (service?.location_prices || []).find((r) => r.location_id === locationId) || null
);

/** Il servizio come lo vede la sede `locationId`: prezzo e durata della sede,
 *  `available` falso se lì non si prenota. Senza sede o senza riga, il
 *  servizio così com'è (lo stesso oggetto). */
export function serviceAt(service, locationId) {
  const row = rowFor(service, locationId);
  if (!row) return service;
  return {
    ...service,
    price: row.price ?? service.price,
    duration_min: row.duration_min ?? service.duration_min,
    available: row.available !== false,
  };
}

/** Tutto il listino come lo vede la sede. */
export const servicesAt = (services, locationId) => (services || []).map((s) => serviceAt(s, locationId));

/** Il listino della cassa: con più sedi, i prezzi della sede della vendita
 *  (quella attiva al banco, o quella della visita al check-out). Con una sede
 *  sola, o senza sede, il listino del salone com'era. Al banco una manicure a
 *  Nord (25 €) partiva col prezzo del salone (20 €) e si incassava meno. */
export function servicesForSale(services, locationCount, locationId) {
  return locationCount > 1 && locationId ? servicesAt(services, locationId) : services;
}

/** Falso solo per un servizio che in quella sede non si prenota. */
export const bookableAt = (service) => !!service && service.available !== false;

/** Le righe della tabella «Prezzi per sede»: una per sede, vuote dove vale il
 *  listino del salone. `saved` è `location_prices` del servizio. */
export function locationPriceRows(locations, saved) {
  return (locations || []).map((l) => {
    const row = (saved || []).find((r) => r.location_id === l.id);
    return {
      location_id: l.id,
      name: l.name,
      price: row?.price != null ? Number(row.price) : '',
      duration_min: row?.duration_min ?? '',
      available: row ? row.available !== false : true,
    };
  });
}

/** Dalla tabella al corpo dell'API: solo le sedi che cambiano qualcosa (le
 *  altre tornano al listino del salone). Un campo vuoto è «quello del listino».
 *  Il server sostituisce l'elenco intero: le righe salvate (`saved`) di sedi
 *  che la tabella non mostra si rimandano com'erano, così chi vede solo
 *  alcune sedi non cancella il listino delle altre. */
export function locationPricesPayload(rows, saved = []) {
  const price = (v) => (v === '' || v == null || !Number.isFinite(Number(v)) ? null : Number(v).toFixed(2));
  const minutes = (v) => {
    const n = parseInt(v, 10);
    return Number.isFinite(n) && n > 0 ? n : null;
  };
  const shown = new Set((rows || []).map((r) => r.location_id));
  const kept = (saved || [])
    .filter((r) => !shown.has(r.location_id))
    .map((r) => ({ location_id: r.location_id, price: r.price ?? null, duration_min: r.duration_min ?? null, available: r.available !== false }));
  return [
    ...(rows || [])
      .map((r) => ({ location_id: r.location_id, price: price(r.price), duration_min: minutes(r.duration_min), available: r.available !== false }))
      .filter((r) => r.price != null || r.duration_min != null || !r.available),
    ...kept,
  ];
}
