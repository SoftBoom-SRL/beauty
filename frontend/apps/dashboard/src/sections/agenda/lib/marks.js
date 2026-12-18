// lib/marks.js — i segni della cliente e dell'operatrice su un appuntamento:
// lista nera, «Nuova», operatrice «Richiesta» o «Assegnata», nota della
// cliente. Li leggono il blocco in giornata e in settimana, l'anteprima e il
// dettaglio, sia dalla forma del giorno (`client.blacklisted`) sia da quella
// compatta della settimana (`client_blacklisted`).
// I campi arrivano dal server solo dopo l'aggiornamento: un payload di prima
// (o un salone che non ha mai segnato nessuno) non porta segni.
// Logica pura: la caricano anche i test con `node --test`.

/** La cliente è in lista nera (clients.blacklist). */
export const isBlacklisted = (a) => !!(a?.client?.blacklisted || a?.client_blacklisted);

/** Una scheda cliente (elenco, scheda, picker) in lista nera. */
export const clientBlacklisted = (c) => !!(c?.blacklisted || c?.blacklisted_at);

/** «Nuova»: prima del giorno di questa visita in salone non c'era mai stata. */
export const isNewClient = (a) => a?.client_is_new === true;

/** La nota scritta dalla cliente prenotando (app, assistente vocale). */
export const clientNoteOf = (a) => String(a?.client_note || '').trim();

/** Il testo che il segno della nota mostra al passaggio del mouse: la nota
 *  interna e quella della cliente, ognuna col suo nome se ci sono entrambe. */
export function noteTitle(a, t) {
  const staff = String(a?.note || '').trim();
  const client = clientNoteOf(a);
  if (staff && client) return `${staff}\n${t('Nota della cliente', 'Client note')}: ${client}`;
  return staff || (client ? `${t('Nota della cliente', 'Client note')}: ${client}` : '');
}

/** Operatrice di un servizio: 'requested' (scelta da chi prenota), 'assigned'
 *  («prima disponibile»), null (visita di prima o canale che non lo dice). */
export function operatorMark(item) {
  if (item?.operator_requested === true) return 'requested';
  if (item?.operator_requested === false) return 'assigned';
  return null;
}

/** Il segno dell'operatrice per chi la guarda: etichetta, spiegazione, icona. */
export function operatorMarkMeta(mark, t) {
  if (mark === 'requested') {
    return { label: t('Richiesta', 'Requested'), title: t('Operatrice scelta da chi ha prenotato', 'Stylist chosen when booking'), icon: 'heart' };
  }
  if (mark === 'assigned') {
    return { label: t('Assegnata', 'Assigned'), title: t('Operatrice assegnata in automatico («prima disponibile»)', 'Stylist assigned automatically (“first available”)'), icon: 'sparkle' };
  }
  return null;
}

/** Il segno di un gruppo di servizi (un blocco della settimana): 'requested'
 *  se almeno uno è richiesto, 'assigned' se tutti quelli noti sono assegnati. */
export function groupOperatorMark(items) {
  const marks = (items || []).map(operatorMark).filter(Boolean);
  if (!marks.length) return null;
  return marks.includes('requested') ? 'requested' : 'assigned';
}

/* ---- storico della visita ------------------------------------------------ */

const HISTORY_ICONS = [
  [/^appointment\.created$/, 'plus'],
  [/^appointment\.(moved|split)$/, 'drag'],
  [/^appointment\.updated$/, 'edit'],
  [/^appointment\.(cancelled|released)$/, 'x'],
  [/^appointment\.no_show$/, 'alert'],
  [/^appointment\.(checked_in|started)$/, 'play'],
  [/^appointment\.(closed|reopened)$/, 'check'],
  [/^appointment\.undone$/, 'undo'],
  [/^(deposit|sale)\./, 'wallet'],
];

/** Le righe dello storico pronte da disegnare: icona, frase, chi (o da dove). */
export function historyRows(rows, t) {
  return (rows || []).map((r) => ({
    id: r.id,
    icon: (HISTORY_ICONS.find(([re]) => re.test(r.type)) || [null, 'clock'])[1],
    summary: r.summary,
    at: r.created_at,
    who: r.actor_name
      || (r.source === 'treatwell' ? t('Gestionale esterno', 'External system')
        : r.source === 'yourang' ? 'Yourang'
          : t('Automatico o cliente', 'Automatic or client')),
  }));
}
