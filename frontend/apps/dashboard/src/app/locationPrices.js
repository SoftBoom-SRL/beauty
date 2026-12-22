// app/locationPrices.js — il listino per sede visto dalla dashboard: il
// servizio come lo vede una sede (prezzo, durata, se lì si prenota, cabina) e
// la tabella «Prezzi per sede» della scheda del servizio. Le regole sono quelle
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
    cabin_id: row.cabin_id ?? service.cabin_id ?? null,
  };
}

/** Tutto il listino come lo vede la sede. */
export const servicesAt = (services, locationId) => (services || []).map((s) => serviceAt(s, locationId));

/** Il listino della cassa: con più sedi (`siteCount`, chiuse comprese: la sede
 *  rimasta tiene i suoi prezzi), i prezzi della sede della vendita
 *  (quella attiva al banco, o quella della visita al check-out). Con una sede
 *  sola, o senza sede, il listino del salone com'era. Al banco una manicure a
 *  Nord (25 €) partiva col prezzo del salone (20 €) e si incassava meno. */
export function servicesForSale(services, locationCount, locationId) {
  return locationCount > 1 && locationId ? servicesAt(services, locationId) : services;
}

/** Falso solo per un servizio che in quella sede non si prenota. */
export const bookableAt = (service) => !!service && service.available !== false;

/** Le righe della tabella «Prezzi per sede»: una per sede, vuote dove vale il
 *  listino del salone. `saved` è `location_prices` del servizio. `cabin_id`
 *  null = la cabina del servizio. */
export function locationPriceRows(locations, saved) {
  return (locations || []).map((l) => {
    const row = (saved || []).find((r) => r.location_id === l.id);
    return {
      location_id: l.id,
      name: l.name,
      price: row?.price != null ? Number(row.price) : '',
      duration_min: row?.duration_min ?? '',
      available: row ? row.available !== false : true,
      cabin_id: row?.cabin_id ?? null,
    };
  });
}

/** La colonna «Cabina» della tabella serve solo se qualche cabina sta in una
 *  sede: con le cabine «di tutte le sedi» (il caso di sempre) la cabina del
 *  servizio vale ovunque e la tabella resta com'era. */
export const hasLocationCabins = (cabins) => (cabins || []).some((c) => c.location_id != null);

/** Le cabine che si possono scegliere per la sede: quelle di tutte le sedi e
 *  quelle della sede, attive (più quella già scelta, anche se spenta). Una
 *  cabina di un'altra sede lì non c'è: il server la rifiuta. */
export const cabinsForLocation = (cabins, locationId, chosenId = null) => (cabins || []).filter(
  (c) => (c.location_id == null || c.location_id === locationId) && (c.active !== false || c.id === chosenId),
);

/** Dalla tabella al corpo dell'API: solo le sedi che cambiano qualcosa (le
 *  altre tornano al listino del salone). Un campo vuoto è «quello del listino».
 *  Il server sostituisce l'elenco intero: le righe salvate (`saved`) di sedi
 *  che la tabella non mostra si rimandano com'erano, così chi vede solo
 *  alcune sedi non cancella il listino delle altre.
 *  La cabina: una sede assente dall'elenco tiene quella che aveva (il server
 *  la cambia solo con `cabin_id` nella riga), quindi una riga che torna alla
 *  cabina del servizio si manda lo stesso, con `cabin_id: null`. */
export function locationPricesPayload(rows, saved = []) {
  const price = (v) => (v === '' || v == null || !Number.isFinite(Number(v)) ? null : Number(v).toFixed(2));
  const minutes = (v) => {
    const n = parseInt(v, 10);
    return Number.isFinite(n) && n > 0 ? n : null;
  };
  const shown = new Set((rows || []).map((r) => r.location_id));
  const savedCabin = new Map((saved || []).map((r) => [r.location_id, r.cabin_id ?? null]));
  const kept = (saved || [])
    .filter((r) => !shown.has(r.location_id))
    .map((r) => ({ location_id: r.location_id, price: r.price ?? null, duration_min: r.duration_min ?? null, available: r.available !== false, cabin_id: r.cabin_id ?? null }));
  return [
    ...(rows || [])
      .map((r) => ({ location_id: r.location_id, price: price(r.price), duration_min: minutes(r.duration_min), available: r.available !== false, cabin_id: r.cabin_id ?? null }))
      .filter((r) => r.price != null || r.duration_min != null || !r.available || r.cabin_id != null || savedCabin.get(r.location_id) != null),
    ...kept,
  ];
}
