// lib.js — Magazzino: API-enum metadata + pure helpers shared by the sub-tabs.
import { amountText, fmtNumber, fmtTime, salonTzOpts } from '@youty/shared';
import { parseCsvLines } from '../clienti/importCsv.js';

/* ---- stock_state (server-computed: low / warning / ok) ---- */
export const STOCK_META = {
  low:     { color: '#D14343', tint: 'rgba(209,67,67,0.14)',  it: 'Sotto soglia',        en: 'Below threshold' },
  warning: { color: '#D98A3A', tint: 'rgba(217,138,58,0.16)', it: 'Vicino alla soglia',  en: 'Near threshold' },
  ok:      { color: '#3F9D6B', tint: 'rgba(63,157,107,0.14)', it: 'Nella norma',          en: 'In stock' },
};

/* ---- product usage enum ---- */
export const USAGE_META = {
  retail:   { it: 'Vendita',     en: 'Retail',   color: 'var(--ok)',       tint: 'var(--ok-tint)' },
  internal: { it: 'Uso interno', en: 'In-salon', color: 'var(--info)',     tint: 'var(--info-tint)' },
  mixed:    { it: 'Misto',       en: 'Mixed',    color: 'var(--clay-ink)', tint: 'var(--clay-tint)' },
};

/* ---- movement kind enum ---- */
export const MOVE_META = {
  load:            { icon: 'arrowDn', color: 'var(--ok)',    tint: 'var(--ok-tint)',    it: 'Carico',           en: 'Stock in' },
  sale:            { icon: 'arrowUp', color: 'var(--muted)', tint: 'var(--surface-2)',  it: 'Vendita',          en: 'Sale' },
  internal_use:    { icon: 'arrowUp', color: 'var(--info)',  tint: 'var(--info-tint)',  it: 'Uso interno',      en: 'Internal use' },
  adjustment:      { icon: 'edit',    color: 'var(--warn)',  tint: 'var(--warn-tint)',  it: 'Rettifica',        en: 'Adjustment' },
  transfer:        { icon: 'refresh', color: 'var(--info)',  tint: 'var(--surface-2)',  it: 'Trasferimento',    en: 'Transfer' },
  return_supplier: { icon: 'undo',    color: 'var(--warn)',  tint: 'var(--warn-tint)',  it: 'Reso a fornitore', en: 'Supplier return' },
};

/* ---- supplier order methods ---- */
export const ORDER_METHODS = {
  email:    { it: 'Email',    en: 'Email',    icon: 'mail' },
  whatsapp: { it: 'WhatsApp', en: 'WhatsApp', icon: 'whatsapp' },
  pdf:      { it: 'PDF',      en: 'PDF',      icon: 'arrowDn' },
};

/* ---- purchase-order status enum ---- */
export const ORDER_STATUS_META = {
  draft:    { it: 'Bozza',    en: 'Draft',    color: 'var(--muted)', tint: 'var(--surface-2)' },
  sent:     { it: 'Inviato',  en: 'Sent',     color: 'var(--ok)',    tint: 'var(--ok-tint)' },
  received: { it: 'Ricevuto', en: 'Received', color: 'var(--ok)',    tint: 'var(--ok-tint)' },
  partial:  { it: 'Parziale', en: 'Partial',  color: 'var(--warn)',  tint: 'var(--warn-tint)' },
};

export const UNIT_OPTIONS = ['pz', 'flaconi', 'tubi', 'ml', 'g', 'vasetti', 'confezioni'];

/* ---- numbers: the API sends decimals as strings ("3.00") ---- */
export const num = (x) => { const n = Number(x); return Number.isFinite(n) ? n : 0; };
/** arrotondamento commerciale ai centesimi (l'EPSILON evita 8.414999…) */
export const round2 = (x) => Math.round((num(x) + Number.EPSILON) * 100) / 100;
export const fmtQty = (x, lang) => fmtNumber(num(x), lang);
/** fmtEur renders 0 as "Gratis" — for stock values we want €0 */
export const eur0 = (n, lang, fmtEur) => (num(n) === 0 ? '€0' : fmtEur(num(n), lang));

/** unit purchase cost net of the supplier discount */
export const unitCost = (p) => (p ? num(p.purchase_price) * (1 - num(p.purchase_discount_pct) / 100) : 0);

/** Imponibile / IVA / totale di una riga d'ordine.
 *  Ogni importo è arrotondato ai centesimi: uno sconto fornitore del 15% su
 *  9,90 € dà 8,415 €, e senza arrotondare il totale a video non coincideva con
 *  la somma delle righe stampate sul PDF mandato al fornitore. */
export function orderLineMath(qty, cost, vatRate) {
  const unit = round2(cost);
  const net = round2(num(qty) * unit);
  const vat = round2((net * num(vatRate)) / 100);
  return { unit, net, vat, total: round2(net + vat) };
}

/** ISO datetime → "3 lug · 14:30" */
export function fmtWhen(iso, lang) {
  if (!iso) return '';
  const d = new Date(iso);
  // Giorno e ora del salone: un movimento di magazzino delle 23:40 non deve
  // comparire il giorno dopo su una postazione con un altro fuso.
  const day = d.toLocaleDateString(lang === 'en' ? 'en-GB' : 'it-IT', salonTzOpts({ day: 'numeric', month: 'short' }));
  return `${day} · ${fmtTime(iso)}`;
}

/* ---- carico merce incollato ----
 * Una riga per prodotto: nome o SKU, quantità (l'ultima colonna); la riga dei
 * titoli si salta. Il separatore è uno per tutto il testo: tabulazione, se no
 * «;», se no «,». Cercati tutti insieme in ogni riga, la virgola dei decimali
 * divideva la quantità, e «Shampoo;2,5» caricava 5 pezzi (08-04 della revisione
 * del 22/12/2026). */

/** La quantità scritta nella riga («12», «2,5», «1.000», «12 pz»), o null. */
function restockQty(cells, delim) {
  const [prev, last] = cells.slice(-2);
  if (!/^\+?\d[\d.,]*\s*\p{L}*\.?$/u.test(last)) return null;
  // «Shampoo, 2,5» separato con le virgole: due pezzi e mezzo, o due colonne?
  if (delim === ',' && cells.length > 2 && /^\d+$/.test(prev) && /^\d+$/.test(last)) return null;
  const qty = round2(amountText(last));
  return qty > 0 ? qty : null;
}

/** Testo incollato → `rows` [{ key, cells, qty }] (`key` = nome o SKU, `cells` =
 *  le colonne prima della quantità) e `bad`, le righe che non si leggono com'erano
 *  scritte: si correggono, invece di sparire senza dirlo. */
export function parseRestockCsv(text) {
  const src = String(text || '');
  const delim = src.includes('\t') ? '\t' : src.includes(';') ? ';' : ',';
  const rows = [], bad = [];
  src.split(/\r\n|\r|\n/).filter((r) => r.trim()).forEach((line, i) => {
    if (i === 0 && /nome|name|prodotto|product|sku|quant|qty/i.test(line) && !/\d/.test(line)) return;
    const cells = [...(parseCsvLines(line, delim)[0]?.cells || [])];
    while (cells.length && !cells[cells.length - 1]) cells.pop();   // «Lacca;3;;»
    const qty = cells.length > 1 ? restockQty(cells, delim) : null;
    const texts = cells.slice(0, -1).filter(Boolean);
    // separate con le virgole, le colonne in più sono un nome con la virgola
    if (qty && texts.length) rows.push({ key: delim === ',' ? texts.join(', ') : texts[0], cells: texts, qty });
    else bad.push(line.trim());
  });
  return { rows, bad };
}

/* ---- carico merce: a quale prodotto va ogni riga ----
 * Il modale sa quale prodotto è stato scelto, ma mandava solo nome o SKU e il
 * server rifaceva l'abbinamento con `.first()` su tutti i prodotti, disattivati
 * compresi: i dodici pezzi del Kerastase finivano sul Davines omonimo, o sul
 * vecchio articolo spento con lo stesso codice, e l'esito diceva «caricato»
 * (15-04, 09-02). Ora ogni riga abbinata porta `product_id` (contratto C7). */

/** Chiave CSV (SKU o nome) → prodotto attivo. Uno SKU vince sul nome; più
 *  prodotti con la stessa chiave non si indovinano: `candidates` > 1 e
 *  `product` null, e la riga chiede di scegliere. */
export function matchRestockKey(key, activeProds) {
  const k = String(key || '').trim().toLowerCase();
  if (!k) return { product: null, candidates: [] };
  const bySku = (activeProds || []).filter((p) => String(p.sku || '').trim().toLowerCase() === k);
  const pool = bySku.length ? bySku : (activeProds || []).filter((p) => String(p.name || '').trim().toLowerCase() === k);
  return { product: pool.length === 1 ? pool[0] : null, candidates: pool };
}

/** Riga incollata → prodotto: il testo intero, poi le colonne una per una («nome;
 *  SKU; quantità»). Prima chi ne indica uno solo, poi chi ne indica più d'uno. */
export function matchRestockRow({ key, cells }, activeProds) {
  const tries = [key, ...cells].map((k) => matchRestockKey(k, activeProds));
  return tries.find((m) => m.product) || tries.find((m) => m.candidates.length) || tries[0];
}

/** Righe del modale → `rows` di POST /api/inventory/load-csv. Con un prodotto
 *  noto: `product_id` più nome e SKU (il nome sempre, anche con lo SKU: 17-16);
 *  una riga nuova porta il nome con cui creare il prodotto. */
export function restockRowsBody(lines) {
  return (lines || []).map((l) => {
    const qty = round2(l.qty);
    if (l.product) {
      return { product_id: l.product.id, name: String(l.product.name || l.name || '').trim(), sku: l.product.sku || '', qty };
    }
    return { name: String(l.name || '').trim(), sku: l.sku || '', qty };
  });
}

/* ---- Order PDF export ----
 * Reimplemented WITHOUT dependencies: opens a print-friendly HTML window
 * (window.open + @page print CSS) — the browser's print dialog saves it as PDF.
 * Returns false when the popup was blocked. */
export function openOrderPrint({ salonName, order, supplier, lines, lang }) {
  const tt = (it, en) => (lang === 'en' ? en : it);
  const loc = lang === 'en' ? 'en-GB' : 'it-IT';
  const eur = (n) => '€' + fmtNumber(num(n), lang, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  // la data del buono è quella del salone, non del dispositivo che stampa
  const today = new Date().toLocaleDateString(loc, salonTzOpts({ day: '2-digit', month: 'long', year: 'numeric' }));
  const esc = (s) => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  let net = 0;
  let vat = 0;
  let unknown = 0;
  // Le righe d'ordine dell'API portano `product_name`: leggendo solo `l.name`
  // la colonna Prodotto del PDF partiva vuota, e il fornitore riceveva un
  // buono d'ordine con quantità e prezzi ma senza dire di cosa.
  const lineName = (l) => l.product_name || l.name || '';
  const rows = lines.map((l) => {
    // riga senza prezzo noto (prodotto non più a catalogo): meglio un trattino
    // che uno 0,00 € spedito al fornitore come se fosse un omaggio
    if (l.cost == null) {
      unknown++;
      return `<tr><td>${esc(lineName(l))}${l.sku ? ' <span class="sku">· ' + esc(l.sku) + '</span>' : ''}</td>` +
        `<td class="r">${fmtQty(l.qty, lang)}${l.unit ? ' ' + esc(l.unit) : ''}</td>` +
        '<td class="r">—</td><td class="r">—</td><td class="r">—</td></tr>';
    }
    const m = orderLineMath(l.qty, l.cost, l.vat);
    net = round2(net + m.net); vat = round2(vat + m.vat);
    return `<tr><td>${esc(lineName(l))}${l.sku ? ' <span class="sku">· ' + esc(l.sku) + '</span>' : ''}</td>` +
      `<td class="r">${fmtQty(l.qty, lang)}${l.unit ? ' ' + esc(l.unit) : ''}</td>` +
      `<td class="r">${eur(m.unit)}</td><td class="r">${num(l.vat)}%</td><td class="r">${eur(m.total)}</td></tr>`;
  }).join('');
  const contact = supplier
    ? (supplier.order_method === 'whatsapp' ? (supplier.phone || supplier.email) : (supplier.email || supplier.phone))
    : '';
  const html = `<!doctype html><html><head><meta charset="utf-8"><title>${tt('Ordine', 'Order')} — ${esc(order.supplier_name)}</title><style>
    @page { size: A4; margin: 22mm; }
    body { font-family: Inter, -apple-system, system-ui, sans-serif; color: #2C2C2F; font-size: 13px; }
    h1 { font-size: 22px; font-weight: 600; margin: 0; letter-spacing: .04em; text-transform: uppercase; }
    .muted { color: #6F6E74; }
    .head { display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #1F1F21; padding-bottom: 14px; margin-bottom: 22px; }
    .to { margin-bottom: 22px; }
    .to .lbl { text-transform: uppercase; letter-spacing: .12em; font-size: 10px; color: #6F6E74; margin-bottom: 4px; }
    .to .name { font-size: 16px; font-weight: 700; }
    table { width: 100%; border-collapse: collapse; margin-top: 8px; }
    th { text-align: left; text-transform: uppercase; letter-spacing: .08em; font-size: 10px; color: #6F6E74; border-bottom: 1px solid #D8D6DC; padding: 8px 6px; }
    td { padding: 9px 6px; border-bottom: 1px solid #ECEAEE; }
    .r { text-align: right; }
    .sku { color: #93919A; font-size: 11px; }
    .tot { margin-top: 18px; margin-left: auto; width: 240px; }
    .tot .row { display: flex; justify-content: space-between; padding: 5px 0; }
    .tot .grand { border-top: 2px solid #1F1F21; margin-top: 4px; padding-top: 8px; font-size: 17px; font-weight: 800; }
  </style></head><body>
    <div class="head"><div><h1>${esc(salonName || '')}</h1><div class="muted">${tt("Buono d'ordine", 'Purchase order')} · ${today}</div></div><div class="muted r">${tt('Rif.', 'Ref.')} PO-${order.id}</div></div>
    <div class="to"><div class="lbl">${tt('Fornitore', 'Supplier')}</div><div class="name">${esc(order.supplier_name)}</div>${contact ? '<div class="muted">' + esc(contact) + '</div>' : ''}</div>
    <table><thead><tr><th>${tt('Prodotto', 'Product')}</th><th class="r">${tt('Quantità', 'Qty')}</th><th class="r">${tt('Prezzo un.', 'Unit price')}</th><th class="r">IVA</th><th class="r">${tt('Totale', 'Total')}</th></tr></thead><tbody>${rows}</tbody></table>
    ${unknown ? '<div class="muted" style="margin-top:10px">' + esc(tt(`${unknown} righe senza prezzo a catalogo: da concordare con il fornitore, non incluse nei totali.`, `${unknown} lines with no catalogue price: to be agreed with the supplier, not included in the totals.`)) + '</div>' : ''}
    <div class="tot"><div class="row"><span class="muted">${tt('Imponibile', 'Net')}</span><span>${eur(net)}</span></div><div class="row"><span class="muted">IVA</span><span>${eur(vat)}</span></div><div class="row grand"><span>${tt('Totale', 'Total')}</span><span>${eur(round2(net + vat))}</span></div></div>
    <script>window.onload = function () { setTimeout(function () { window.print(); }, 250); };</script>
  </body></html>`;
  const w = window.open('', '_blank');
  if (w) {
    w.document.write(html);
    w.document.close();
  }
  return !!w;
}
