/** Una pagina in più in fondo a un elenco letto a blocchi («Carica altre»), senza
 *  le righe che ci sono già. La pagina si chiede per posizione (`offset`): se
 *  intanto è arrivata una riga nuova in cima, comincia da una già mostrata, che si
 *  leggeva due volte. */
export function appendPage(list, page) {
  const shown = new Set(list.map((row) => row.id));
  return [...list, ...(page || []).filter((row) => !shown.has(row.id))];
}
