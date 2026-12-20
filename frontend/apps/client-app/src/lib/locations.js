// locations.js — le sedi del salone nella prenotazione: quale proporre, come
// ricordare la scelta per la volta dopo, come passarla alle chiamate.
// Con una sede sola (o finché le sedi non sono arrivate) la sede non si passa
// mai: le chiamate restano quelle di prima e il backend usa la principale.

const KEY = 'yt.location.';

/** Il magazzino del browser, se c'è e si può usare (navigazione privata,
 *  cookie bloccati: leggerlo può lanciare). `null` se no. */
function browserStorage() {
  try { return globalThis.localStorage || null; } catch { return null; }
}

/** La sede scelta l'ultima volta in questo salone (id), o null. */
export function recallLocation(slug, storage = browserStorage()) {
  try {
    const raw = storage?.getItem(KEY + slug);
    const id = raw == null ? NaN : Number(raw);
    return Number.isInteger(id) && id > 0 ? id : null;
  } catch { return null; }
}

/** Ricorda la sede scelta per la prossima prenotazione in questo salone. */
export function rememberLocation(slug, id, storage = browserStorage()) {
  try { storage?.setItem(KEY + slug, String(id)); } catch { /* senza memoria si propone la principale */ }
}

/** Più di una sede: solo allora la cliente sceglie. */
export const hasLocationChoice = (locations) => Array.isArray(locations) && locations.length > 1;

/** La sede da proporre: quella dell'ultima volta se c'è ancora, altrimenti la
 *  principale, altrimenti la prima. null senza sedi. */
export function pickLocation(locations, rememberedId = null) {
  if (!Array.isArray(locations) || !locations.length) return null;
  const remembered = locations.find((l) => l.id === rememberedId);
  return (remembered || locations.find((l) => l.is_default) || locations[0]).id;
}

/** I parametri (o il corpo) di una chiamata con la sede, solo se è scelta:
 *  senza, l'oggetto torna com'è e la chiamata è quella di prima. */
export function withLocation(params, locationId) {
  return locationId ? { ...params, location_id: locationId } : params;
}
