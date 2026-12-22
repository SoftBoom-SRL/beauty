// client.js — la cliente della sessione aperta.
// Logica pura, senza React: la caricano anche i test con `node --test`.

/** «Nome Cognome» da proporre alla firma e per la spedizione; '' se il cognome non si
 *  sa, cioè con una sessione aperta prima che il server lo mandasse. Il nome da solo
 *  restava sulla prova della firma e sul pacco (12-06 della revisione del 22/12/2026). */
export function sessionName(client) {
  if (!client || client.last_name === undefined) return '';
  return [client.first_name, client.last_name].filter(Boolean).join(' ');
}
