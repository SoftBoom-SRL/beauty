// ui/locationFilter.js — il filtro «Tutte le sedi / sede» delle viste di soldi
// (Cassa del giorno, Storico, Performance dell'operatrice), come quello di
// Analisi. La parte che si prova senza DOM (test/sedi-filtro.test.js).
//
// Si vede solo con più di una sede fra quelle che la persona vede: con una
// sede sola (o un membro limitato a una) non c'è niente da scegliere e le
// chiamate restano quelle di prima, senza `location_id`.

/** Vero se c'è da scegliere: più di una sede visibile. */
export function hasLocationChoice(locations) {
  return (locations?.length || 0) > 1;
}

/** La sede del filtro: quella scelta se c'è ancora fra le visibili e se ce
 *  n'è più d'una, altrimenti null («Tutte le sedi»). */
export function chosenLocation(locations, value) {
  if (!hasLocationChoice(locations) || value == null) return null;
  return locations.some((l) => l.id === value) ? value : null;
}

/** I parametri della chiamata: `{ location_id }` con una sede scelta, `{}` per «Tutte». */
export function locationFilterParams(locations, value) {
  const id = chosenLocation(locations, value);
  return id ? { location_id: id } : {};
}
