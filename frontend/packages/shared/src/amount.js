// amount.js — gli importi (e gli altri numeri con i decimali) scritti a mano.
//
// Ogni campo leggeva il testo per conto suo, e per tutti il punto era quello dei
// decimali: «1.250», scritto come lo scrive la dashboard stessa, valeva 1,25 €. La
// soglia del bonus carta VIP a «1.000» si salvava a 1 €, e ogni ricarica regalava
// il bonus (10-11 e 11-01 della revisione del 22/12/2026).
//
// Nessun importo ha tre decimali: tre cifre esatte dopo un separatore sono
// migliaia. Chi scrive vede subito che cosa ha capito il campo: dopo il
// separatore dei decimali della sua lingua la terza cifra non entra, dopo quello
// delle migliaia sì. Logica pura, senza JSX: la caricano anche i test.

const decimalMark = (lang) => (lang === 'en' ? '.' : ',');

// «1.250», «12.500.000»; non «0.285» né «1250.000»: lì le migliaia non ci sono
const GROUPED = /^[1-9]\d{0,2}([.,])\d{3}(?:\1\d{3})*$/;

/** L'importo scritto a mano → lo stesso col punto dei decimali e senza migliaia,
 *  come lo vogliono Number, i centesimi e il server: «1.250,50» → «1250.50»,
 *  «1.250» → «1250», «12,5» → «12.5». '' se non c'è nessuna cifra. */
export function amountText(text) {
  const s = String(text ?? '').replace(/[^\d.,]/g, '').replace(/[.,]+$/, '');
  // con più separatori quello dei decimali è l'ultimo: «1.250,50» e «1,250.50»
  const at = GROUPED.test(s) ? -1 : Math.max(s.lastIndexOf('.'), s.lastIndexOf(','));
  const units = (at < 0 ? s : s.slice(0, at)).replace(/[.,]/g, '');
  return at < 0 ? units : `${units || '0'}.${s.slice(at + 1)}`;
}

/** Il testo che resta nel campo mentre si scrive o si incolla: cifre, i separatori
 *  delle migliaia al loro posto e al più due decimali. */
export function cleanAmount(text, lang) {
  let out = '';
  for (const ch of String(text ?? '')) {
    const at = Math.max(out.lastIndexOf('.'), out.lastIndexOf(','));
    const after = out.length - at - 1;   // quante cifre dopo l'ultimo separatore
    if (/\d/.test(ch)) {
      const thousands = out[at] !== decimalMark(lang) && /^[1-9]\d{0,2}([.,]\d{3})*$/.test(out.slice(0, at));
      if (at < 0 || after < 2 || (after === 2 && thousands)) out += ch;
    } else if ((ch === '.' || ch === ',') && (at < 0 || after === 3)) {
      out += ch;   // un secondo separatore solo dopo un gruppo di migliaia intero
    }
  }
  return out;
}

/** Un numero (o una stringa dell'API, «12.50») come lo si scrive nel campo: con la
 *  virgola, o col punto in inglese. Col punto, aggiungere una cifra a «12.50» ne
 *  faceva dodicimila. */
export const numberField = (value, lang) => String(value ?? '').replace('.', decimalMark(lang));
