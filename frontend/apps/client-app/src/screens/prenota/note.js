// note.js — «Note per il salone»: due righe che la cliente lascia prenotando
// («arrivo con il passeggino», «ho le unghie rovinate»). Le legge lo staff nel
// dettaglio della visita, separate dalla sua nota interna.
// Logica pura, senza React: la caricano anche i test con `node --test`.

/** Lunghezza massima della nota: la stessa che accetta il server. */
export const CLIENT_NOTE_MAX = 500;

/** Il corpo del POST della prenotazione. La nota c'è solo se scritta: senza,
 *  la richiesta resta identica a quella di sempre. */
export function bookingBody(items, start, note) {
  const text = String(note || '').trim().slice(0, CLIENT_NOTE_MAX);
  return text ? { items, start, client_note: text } : { items, start };
}
