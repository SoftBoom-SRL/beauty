// catalog.js — il listino pubblico visto dalla cliente: nomi nella sua
// lingua, icona della categoria, durata di un servizio.
// Logica pura, senza React: la caricano anche i test con `node --test`.
import { nameIn } from '@youty/shared';

/** Bilingual name for public catalog objects ({name_it, name_en}); '' senza
 *  oggetto (nameIn da solo, con null, sarebbe un TypeError). */
export function svcLangName(obj, lang) {
  return obj ? nameIn(obj, lang) : '';
}

/** Lo stesso per le visite, la lista d'attesa e il portafoglio, che dicono il servizio
 *  in due campi (`name` e `name_en`, `service_name` e `service_name_en`…): l'inglese se
 *  l'app è in inglese e il salone l'ha scritto. Prenotava «Gel manicure» e nelle sue
 *  prenotazioni leggeva «Manicure gel» (12-07 della revisione del 22/12/2026). */
export function inLang(it, en, lang) {
  return (lang === 'en' && en ? en : it) || '';
}

/** Icona della categoria dal nome: unghie, capelli, viso, il resto. */
export function catIcon(name = '') {
  const n = String(name).toLowerCase();
  if (/(unghi|nail|mani|pedic)/.test(n)) return 'sparkle';
  if (/(capell|hair|piega|taglio)/.test(n)) return 'scissors';
  if (/(viso|face|skin|pelle)/.test(n)) return 'drop';
  return 'star';
}

/** Minuti di un servizio del listino pubblico: lavoro + posa (contratto C4).
 *  L'app chiamava «Durata» il solo lavoro: colore 60' + 40' di posa si
 *  leggeva «1h», e l'agenda la teneva 1h 40' (09-07). Senza `soak_min` (backend
 *  vecchio) resta la sola durata. */
export function svcMinutes(sv) {
  return (Number(sv?.duration_min) || 0) + (Number(sv?.soak_min) || 0);
}

/** Minuti che un servizio aggiunge alla visita: un aggiuntivo si fa durante il
 *  suo servizio e non ne aggiunge, tranne quello che la allunga
 *  (`addon_adds_time`, «Capelli lunghi +15'»): l'app scriveva «Durata 45 min»
 *  e il server ne riservava 60. */
export function visitMinutes(sv) {
  if (sv?.is_addon && !sv?.addon_adds_time) return 0;
  return svcMinutes(sv);
}
