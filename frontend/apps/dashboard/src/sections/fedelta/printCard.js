// printCard.js — la gift card di carta: il salone, il valore o il trattamento,
// per chi e da chi, la scadenza, il codice e il suo QR. «Stampa QR» diceva
// «QR pronto per la stampa» e non stampava niente (nota dell'area 11, revisione
// del 22/12/2026).
import { fmtDate, fmtEurNoFree, todayStr } from '@youty/shared';
import { escHtml, openPrint } from '../../ui/print.js';
import { QR_SIZE, qrPath } from '../../ui/qr.js';
import { creditKind, creditOrigin, sessionsLeftText } from './credits.js';
import { effectiveStatus, isMaskedCode } from './meta.js';

/** Si stampa solo una carta che in cassa funziona: attiva, pagata e col codice in chiaro. */
export const canPrintCard = (g) => effectiveStatus(g) === 'active' && g.payment_status === 'paid' && !!g.code && !isMaskedCode(g.code);

const CSS = `
    @page { margin: 14mm; }
    body { font-family: Inter, -apple-system, system-ui, sans-serif; color: #1F1F21; margin: 0; }
    .card { width: 90mm; margin: 0 auto; padding: 9mm 8mm; border: 1px solid #1F1F21; border-radius: 4mm; text-align: center; box-sizing: border-box; }
    h1 { font-size: 15px; font-weight: 600; margin: 0 0 6mm; letter-spacing: .12em; text-transform: uppercase; }
    .kind { font-size: 11px; letter-spacing: .14em; text-transform: uppercase; color: #6F6E74; }
    .value { font-size: 30px; font-weight: 700; margin: 2mm 0; overflow-wrap: anywhere; }
    .line { font-size: 13px; margin: 1mm 0; }
    .line span { color: #6F6E74; }
    svg { width: 40mm; height: 40mm; display: block; margin: 5mm auto 3mm; }
    .code { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 17px; font-weight: 700; letter-spacing: .1em; }
    .foot { font-size: 11px; color: #6F6E74; margin-top: 4mm; }
  `;

/** Apre la carta e la stampa; se il browser ha bloccato la finestra lo dice. */
export function printCard({ card, salonName, t, lang, fireToast }) {
  const kind = creditKind(card);
  const service = card.gift_service_name;
  const total = Number(card.sessions_total) || 1;
  const sessions = total < 2 ? '' : Number(card.sessions_left) === total ? t(`${total} sedute`, `${total} sessions`) : sessionsLeftText(card, t);
  const used = !service && Number(card.balance) < Number(card.initial_value);
  const line = (label, value) => (value ? `<div class="line"><span>${escHtml(label)}</span> ${escHtml(value)}</div>` : '');
  const path = qrPath(card.code);
  const body = `<div class="card">
    <h1>${escHtml(salonName)}</h1>
    <div class="kind">${escHtml(kind === 'gift' ? 'Gift card' : service ? creditOrigin(card, t) : t('Credito prepagato', 'Prepaid credit'))}</div>
    <div class="value">${escHtml(service || fmtEurNoFree(card.balance, lang))}</div>
    ${service ? line('', sessions) : ''}${used ? line(t('residuo al', 'left on'), fmtDate(todayStr(), lang, { weekday: false, year: true })) : ''}
    ${kind === 'gift' ? line(t('Per', 'For'), card.recipient_name) + line(t('Da', 'From'), card.buyer_name) : line('', card.recipient_name || card.buyer_name)}
    ${path ? `<svg viewBox="-4 -4 ${QR_SIZE + 8} ${QR_SIZE + 8}" shape-rendering="crispEdges"><path d="${path}" fill="#000"/></svg>` : ''}
    <div class="code">${escHtml(card.code)}</div>
    ${card.expires_at ? line(t('Valida fino al', 'Valid until'), fmtDate(card.expires_at, lang, { weekday: false, year: true })) : ''}
    <div class="foot">${escHtml(t('In salone basta mostrare questo codice.', 'Just show this code at the salon.'))}</div>
  </div>`;
  if (!openPrint({ title: `Gift card ${card.code}`, css: CSS, body })) {
    fireToast({ msg: t('Consenti i popup per stampare la carta', 'Allow popups to print the card'), icon: 'alert' });
  }
}
