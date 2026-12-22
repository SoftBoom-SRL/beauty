// print.js — le pagine da stampare (l'ordine al fornitore, la gift card): una
// finestra con l'HTML già pronto che apre da sola la stampa del browser, da cui
// si salva anche il PDF. Senza librerie.

/** Un testo scritto da qualcuno (un nome, un prodotto) dentro l'HTML. */
export const escHtml = (s) => String(s == null ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

/** Apre la pagina e ne lancia la stampa. `body` e `css` sono HTML già pronto,
 *  `title` un testo. false se il browser ha bloccato la finestra. */
export function openPrint({ title, css, body }) {
  const w = window.open('', '_blank');
  if (!w) return false;
  w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${escHtml(title)}</title><style>${css}</style></head><body>${body}
    <script>window.onload = function () { setTimeout(function () { window.print(); }, 250); };</script>
  </body></html>`);
  w.document.close();
  return true;
}
