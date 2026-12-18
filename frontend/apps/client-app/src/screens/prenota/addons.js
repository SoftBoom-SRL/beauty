// addons.js — gli aggiuntivi nella prenotazione della cliente: servizi che si
// fanno durante un altro (la nail art durante la manicure). Da soli non si
// prenotano (il server risponde 422): il listino non li mostra fra i servizi,
// e sotto ogni servizio scelto c'è «Aggiungi» con i suoi. Non allungano la
// visita e vanno, nella richiesta, subito dopo il servizio a cui si
// appoggiano — gli id scelti stanno in quella fila.
// Logica pura, senza React: la caricano anche i test con `node --test`.

/** Fine (esclusa) del gruppo che comincia a `at`: il servizio e gli
 *  aggiuntivi subito dietro. */
function groupEnd(ids, at, isAddon) {
  let end = at + 1;
  while (end < ids.length && isAddon(ids[end])) end += 1;
  return end;
}

/** Gli aggiuntivi da proporre sotto il servizio `mainId`: quelli legati a
 *  lui (`addon_for`) e quelli senza servizi legati, che vanno sotto tutti.
 *  «Capelli lunghi +15'» compariva anche sotto la manicure, e scelto lì il
 *  server dava a una parrucchiera un quarto d'ora dopo la manicure. */
export function addonsFor(addons, mainId) {
  return (addons || []).filter((a) => !(a.addon_for || []).length || a.addon_for.includes(mainId));
}

/** Sceglie o toglie il servizio `id`; togliendolo se ne vanno anche i suoi
 *  aggiuntivi, che senza di lui resterebbero da soli o appoggiati a un altro. */
export function toggleMain(ids, id, isAddon) {
  const at = ids.indexOf(id);
  if (at < 0) return [...ids, id];
  return [...ids.slice(0, at), ...ids.slice(groupEnd(ids, at, isAddon))];
}

/** Gli aggiuntivi scelti per il servizio `mainId`. */
export function addonsOf(ids, mainId, isAddon) {
  const at = ids.indexOf(mainId);
  return at < 0 ? [] : ids.slice(at + 1, groupEnd(ids, at, isAddon));
}

/** Aggiunge o toglie l'aggiuntivo `addonId` sotto il servizio `mainId`. Una
 *  volta sola per visita: scelto sotto un altro servizio, si sposta qui. */
export function toggleAddon(ids, mainId, addonId, isAddon) {
  if (addonsOf(ids, mainId, isAddon).includes(addonId)) return ids.filter((x) => x !== addonId);
  const rest = ids.filter((x) => x !== addonId);
  const at = rest.indexOf(mainId);
  if (at < 0) return ids;
  const end = groupEnd(rest, at, isAddon);
  return [...rest.slice(0, end), addonId, ...rest.slice(end)];
}

/** Le voci della richiesta: l'operatrice scelta vale per i servizi; un
 *  aggiuntivo va «a chi fa il servizio, se lo sa fare» — lo decide il server
 *  —, così chi non fa la nail art resta prenotabile per la manicure. */
export function bookingItems(ids, operatorId, isAddon) {
  return ids.map((id) => ({ service_id: id, operator_id: isAddon(id) ? null : operatorId }));
}

/** La fila tenuta ai soli servizi che il listino arrivato offre (`offered`).
 *  Cambiando sede, un servizio che lì non si prenota spariva dal listino ma
 *  restava scelto: non si poteva più togliere e gli orari rispondevano 400.
 *  Se ne va con i suoi aggiuntivi, come togliendolo a mano. */
export function keepOffered(ids, offered, isAddon) {
  const kept = [];
  let mainKept = false;
  for (const id of ids) {
    if (!isAddon(id)) {
      mainKept = offered(id);
      if (mainKept) kept.push(id);
    } else if (mainKept && offered(id)) kept.push(id);
  }
  return kept;
}
