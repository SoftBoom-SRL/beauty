// app/locationAccess.js — profili sede e profilo Master, la parte che si prova
// senza DOM (test/sedi-accessi.test.js).
//
// La sessione porta `location_ids` (null = tutte le sedi: il titolare e chi
// non ne ha di assegnate, cioè tutti finché il titolare non sceglie) e
// `salons_count` (in quanti saloni entra la persona). Il server filtra comunque
// da sé: qui si decide solo cosa mostrare, così il selettore della sede non
// propone sedi che risponderebbero 403. Una sessione salvata prima di questi
// campi non li ha: vale «tutte» e «un salone», cioè com'era.

/** Le sedi che la persona vede: tutte, o le sue se ne ha di assegnate.
 *  Senza limiti restituisce lo stesso array, così chi ne dipende non si ricalcola. */
export function visibleLocations(locations, session) {
  const ids = session?.location_ids;
  if (!Array.isArray(ids) || session?.is_owner) return locations;
  const allowed = new Set(ids);
  return locations.filter((l) => allowed.has(l.id));
}

/** Vero se la persona entra in più di un salone: solo allora c'è il selettore. */
export function hasManySalons(session) {
  return Number(session?.salons_count || 1) > 1;
}

/** Il corpo del passaggio a un altro salone: col refresh di adesso, che il
 *  server chiude (come in un rinnovo) invece di lasciarlo vivo trenta giorni. */
export function switchSalonBody(session, salonId) {
  return session?.refresh ? { salon_id: salonId, refresh: session.refresh } : { salon_id: salonId };
}

/** Un clic su una sede nel selettore del membro. `current` vuoto = tutte le
 *  sedi: scegliendone una si passa a quella sola. L'ultima sede non si toglie
 *  con un clic (resterebbe «tutte», cioè di più): per tornare a tutte c'è la
 *  voce apposta. */
export function toggleMemberLocation(current, id) {
  const ids = current || [];
  if (!ids.length) return [id];
  if (ids.includes(id)) return ids.length === 1 ? ids : ids.filter((x) => x !== id);
  return [...ids, id].sort((a, b) => a - b);
}

/** Le sedi che il membro smette di vedere passando da `current` a `next`
 *  (vuoto = tutte). Un solo clic su una sede, partendo da «Tutte le sedi»,
 *  limita il membro a quella: le altre spariscono dalla sua agenda a metà
 *  giornata. Il pannello lo chiede prima, con i nomi di quello che perde. */
export function lostLocations(current, next, locations) {
  const all = (locations || []).map((l) => l.id);
  const before = current && current.length ? current : all;
  const after = new Set(next && next.length ? next : all);
  return (locations || []).filter((l) => before.includes(l.id) && !after.has(l.id));
}

/** «Tutte le sedi», o i nomi delle sedi del membro (quelle che non esistono più si saltano). */
export function memberLocationsLabel(ids, locations, t) {
  const names = (ids || []).map((id) => locations.find((l) => l.id === id)?.name).filter(Boolean);
  return names.length ? names.join(', ') : t('Tutte le sedi', 'All locations');
}

/** Il parametro della sede per le chiamate delle analisi: niente se «tutte». */
export function locationParams(locationId) {
  return locationId ? { location_id: locationId } : {};
}

/** La sede di una vendita al banco: quella attiva, ma solo se il salone ha più
 *  di una sede. Con una sede sola la vendita resta senza sede, com'era: non
 *  serve a niente e non cambia i dati di chi non ha scelto le sedi. */
export function posLocationParams(salon, locationId) {
  return (salon?.locations?.length || 0) > 1 && locationId ? { location_id: locationId } : {};
}
