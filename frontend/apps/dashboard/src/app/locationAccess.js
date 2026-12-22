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

/** Le sedi aperte più quelle chiuse, segnate come tali: per le viste che leggono
 *  lo storico (Cassa, Storico, Analisi, Performance), dove una sede chiusa si
 *  può ancora guardare da sola. Tutto il resto sceglie fra `locations`. Senza
 *  sedi chiuse è lo stesso array. */
export function withClosedLocations(locations, closed, t) {
  if (!closed?.length) return locations;
  return [...locations, ...closed.map((l) => ({ ...l, name: `${l.name} ${t('(chiusa)', '(closed)')}` }))];
}

/** Quante sedi ha o ha avuto il salone, chiuse comprese. */
export function siteCount(salon) {
  return (salon?.locations?.length || 0) + (salon?.closed_locations?.length || 0);
}

/** Il nome di una sede del salone, anche chiusa o fuori da quelle della persona
 *  («» se non c'è più): per dire di dove è un conto o dove è entrato un saldo. */
export function locationName(salon, id) {
  return [...(salon?.locations || []), ...(salon?.closed_locations || [])].find((l) => l.id === id)?.name || '';
}

/** La sede da scrivere accanto a una visita o a una prenotazione: solo se il
 *  salone ne ha (o ne ha avute) più d'una, altrimenti «». */
export function placeName(salon, id) {
  return siteCount(salon) > 1 ? locationName(salon, id) : '';
}

/** Vero se la persona entra in più di un salone: solo allora c'è il selettore. */
export function hasManySalons(session) {
  return Number(session?.salons_count || 1) > 1;
}

/** La chiave con cui la dashboard si monta: cambia quando cambia la persona
 *  O il salone. Era il solo id dell'utente: la titolare di due saloni che
 *  passava a «Mare» in una scheda si ritrovava nelle altre la sessione (e i
 *  token) di Mare con davanti salone, sedi, operatrici e listino di «Centro»,
 *  e quello che salvava lì (impostazioni, clienti, coupon) finiva in Mare.
 *  Con il salone nella chiave ogni scheda riparte da capo sul salone nuovo;
 *  un rinnovo dei token (stessa persona, stesso salone) non la tocca. */
export function dashboardKey(session) {
  return `${session?.user?.id ?? ''}:${session?.salon?.id ?? ''}`;
}

/** Il corpo del passaggio a un altro salone: col refresh di adesso, che il
 *  server chiude (come in un rinnovo) invece di lasciarlo vivo trenta giorni. */
export function switchSalonBody(session, salonId) {
  return session?.refresh ? { salon_id: salonId, refresh: session.refresh } : { salon_id: salonId };
}

/** Un clic su una sede nel selettore del membro. `current` vuoto = tutte le
 *  sedi: scegliendone una si passa a quella sola. L'ultima sede non si toglie
 *  con un clic (resterebbe «tutte», cioè di più): per tornare a tutte c'è la
 *  voce apposta. `locations`, le sedi aperte: chi ha Nord e Mare, con Mare
 *  chiusa, non si lascia con la sola Mare, dove non lavora più nessuno. */
export function toggleMemberLocation(current, id, locations = null) {
  const ids = current || [];
  if (!ids.length) return [id];
  if (ids.includes(id)) {
    const left = ids.filter((x) => x !== id);
    const usable = locations ? left.filter((x) => locations.some((l) => l.id === x)) : left;
    return usable.length ? left : ids;
  }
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

/** Le sedi di un membro o di un invito che chi guarda non vede (vuoto per chi
 *  le vede tutte): il loro nome qui non c'è, ma che ci sono va detto. */
export function outsideMyLocations(session, ids) {
  if (!isLocationLimited(session)) return [];
  return (ids || []).filter((id) => !session.location_ids.includes(id));
}

/** «Tutte le sedi», o i nomi delle sedi del membro. Quelle chiuse si saltano;
 *  se lo sono tutte lo si dice: «Tutte le sedi» sarebbe il contrario. Con la
 *  `session` di chi guarda, le sedi che non vede si leggono «altra sede»: per la
 *  manager di Nord l'invito della receptionist di Centro diceva «Nessuna sede
 *  aperta» (nota dell'area 11, revisione del 22/12/2026). */
export function memberLocationsLabel(ids, locations, t, session = null) {
  if (!ids?.length) return t('Tutte le sedi', 'All locations');
  const names = ids.map((id) => locations.find((l) => l.id === id)?.name).filter(Boolean);
  const others = outsideMyLocations(session, ids).length;
  if (others && !names.length) return others > 1 ? t('Altre sedi', 'Other locations') : t('Altra sede', 'Another location');
  if (others) names.push(others > 1 ? t('altre sedi', 'other locations') : t('altra sede', 'another location'));
  return names.length ? names.join(', ') : t('Nessuna sede aperta', 'No open location');
}

/** Il parametro della sede per le chiamate delle analisi: niente se «tutte». */
export function locationParams(locationId) {
  return locationId ? { location_id: locationId } : {};
}

/** La sede di una vendita al banco: quella attiva, ma solo se il salone ha più
 *  di una sede. Con una sede sola la vendita resta senza sede, com'era: non
 *  serve a niente e non cambia i dati di chi non ha scelto le sedi. Vale per
 *  ogni incasso, anche fuori dal Banco (gift card, ricariche, Exclusive Card):
 *  una vendita senza sede entra nella cassa di tutte. Contano anche le sedi
 *  chiuse: rimasta aperta solo Centro, gli incassi di oggi senza sede
 *  comparirebbero anche nello storico di Mare. */
export function posLocationParams(salon, locationId) {
  return siteCount(salon) > 1 && locationId ? { location_id: locationId } : {};
}

/** Vero se la persona vede solo alcune sedi (profilo sede); il titolare mai. */
export function isLocationLimited(session) {
  return !session?.is_owner && Array.isArray(session?.location_ids);
}

/** Vero se la persona può toccare qualcosa che vede le sedi `ids` (vuoto o
 *  null = tutte): un membro, un invito, un'operatrice. Chi vede tutte le sedi
 *  tocca tutto, come prima; chi è limitata solo ciò che sta per intero nelle
 *  sue, e «tutte» non è mai dentro. È la regola del server
 *  (`within_my_locations`): qui si spegne prima quello che risponderebbe 403. */
export function withinMyLocations(session, ids) {
  if (!isLocationLimited(session)) return true;
  const list = ids || [];
  const mine = new Set(session.location_ids);
  return list.length > 0 && list.every((id) => mine.has(id));
}

/** La scheda dell'operatrice si modifica se è di una sede della persona: chi
 *  gira su tutte le sedi (senza sede) la gestisce chi le vede tutte. */
export function canEditOperator(session, operator) {
  return withinMyLocations(session, operator?.location_id ? [operator.location_id] : []);
}

/** Le sedi di partenza di un invito (vuoto = tutte, com'era). Con l'operatrice
 *  collegata e la sua sede fra quelle visibili, quella sede: la receptionist
 *  invitata dalla scheda di Monza vede Monza. Chi è limitata invita solo
 *  dentro le sue sedi: di partenza tutte le sue. */
export function defaultInviteLocations(session, operator, locations) {
  const visible = new Set((locations || []).map((l) => l.id));
  const own = operator?.location_id;
  if (own && visible.has(own) && withinMyLocations(session, [own])) return [own];
  if (isLocationLimited(session)) return [...session.location_ids].sort((a, b) => a - b);
  return [];
}

/** Il pezzo `location_ids` del corpo di un invito: solo con sedi scelte, così
 *  senza scelta il corpo è quello di prima (tutte le sedi). */
export function inviteLocationBody(ids) {
  return ids && ids.length ? { location_ids: ids } : {};
}
