// exportCsv.js — logica pura dell'esportazione dei contatti in CSV (nessun
// React): le colonne sono quelle che l'import riconosce, così il file scaricato
// si può reimportare così com'è.
import { formatBirthday } from './helpers.js';

export const EXPORT_PAGE = 100;   // il massimo che l'elenco concede per richiesta

const HEADER = ['Nome', 'Cognome', 'Telefono', 'Email', 'Genere', 'Data di nascita', 'Origine', 'Lingua', 'Etichette', 'Cliente dal'];

/* Una cella che inizia con = + - @ Excel la legge come formula: nome o origine
 * scritti da una cliente («=HYPERLINK(...)») la eseguirebbero all'apertura.
 * L'apostrofo lo toglie l'import (`unguard` in importCsv.js).
 * Il telefono comincia con «+» per davvero e resta com'è. */
function cell(value, { raw = false } = {}) {
  let s = value == null ? '' : String(value);
  if (!raw && /^[=+\-@\t\r]/.test(s)) s = "'" + s;
  return /[";\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

/* Il compleanno senza anno («--03-15» sul server) usciva come «'--03-15»: non
 * lo leggeva nessuno, nemmeno l'import (07-10 e 11-14 della revisione del
 * 22/12/2026). Col nome del mese il giorno non si scambia col mese nemmeno in
 * un Excel americano, dove «03/04» è il 4 marzo. */
const birthdayCell = (b) => (String(b || '').startsWith('--') ? formatBirthday(b, 'it') : b);

/** Schede dell'elenco → testo CSV (separatore «;», come lo vuole Excel in
 *  italiano; BOM iniziale per gli accenti). Il telefono è quello della scheda:
 *  chi si contatta tramite un'altra resta senza numero, come nel gestionale. */
export function clientsToCsv(clients) {
  const lines = [HEADER.map((h) => cell(h, { raw: true })).join(';')];
  (clients || []).forEach((c) => {
    lines.push([
      cell(c.first_name), cell(c.last_name), cell(c.phone, { raw: true }), cell(c.email),
      cell(c.gender), cell(birthdayCell(c.birthday)), cell(c.origin), cell(c.lang),
      cell((c.categories || []).map((x) => x.name).join(', ')), cell(c.since),
    ].join(';'));
  });
  return '﻿' + lines.join('\r\n') + '\r\n';
}

/** Scarica tutte le pagine dell'elenco (`fetchPage({ limit, offset })` →
 *  { items, count }) e le mette in fila. */
export async function fetchAllClients(fetchPage) {
  const all = [];
  for (;;) {
    const res = await fetchPage({ limit: EXPORT_PAGE, offset: all.length });
    const items = res?.items || [];
    all.push(...items);
    if (!items.length || all.length >= (res?.count ?? 0)) return all;
  }
}
