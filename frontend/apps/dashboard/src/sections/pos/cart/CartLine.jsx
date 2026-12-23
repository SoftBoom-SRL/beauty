// cart/CartLine.jsx — una riga del carrello del banco (CartTab): nome, prezzo
// scontato, prezzo unitario (prodotti e trattamenti), sconto di riga, omaggio
// e quantità (o la X per una gift card e un trattamento già pagato). Un
// pacchetto o un trattamento si sconta, si regala e si moltiplica come un
// prodotto, senza giacenza.
// Il carrello è largo 340 px: i comandi vanno a capo sotto il nome, che accanto
// a loro si leggeva «C…» su ogni riga.
import { Icon, NumInput } from '@youty/shared';
import { money } from '../lib.js';
import { canEditPrice, discountPatch } from '../lines.js';

const lineIcon = (l) => (
  l.kind === 'prepaid' ? 'wallet' : l.line_type === 'gift_card' ? 'gift' : l.line_type === 'package' ? 'tag'
    : l.line_type === 'service' ? 'scissors' : 'box'
);

/* `val`: il valore della riga già scontato; `d`: lo sconto che vale per lei
 * (il suo o quello della vendita, counterDiscountPct). */
export default function CartLine({ l, val, d, onPatch, onStep, onRemove, t, lang }) {
  const countable = l.line_type === 'product' || l.line_type === 'package' || l.line_type === 'service';
  const priceLabel = l.line_type === 'service' ? t('Prezzo del servizio', 'Service price') : t('Prezzo del prodotto', 'Product price');
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, padding: '10px 12px', borderRadius: 12, background: 'var(--surface-2)', border: l.is_gift ? '1px solid var(--ok)' : '1px solid transparent' }}>
      <div style={{ width: 32, height: 32, borderRadius: 9, background: 'var(--surface)', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
        <Icon name={lineIcon(l)} size={16} color={l.is_gift ? 'var(--ok)' : 'var(--clay-ink)'} />
      </div>
      <div style={{ flex: '1 1 170px', minWidth: 0 }}>
        <div style={{ fontWeight: 600, fontSize: 13.5, lineHeight: 1.3, overflowWrap: 'anywhere' }}>
          {l.name}{l.line_type === 'gift_card' && l.recipient_name ? ' · ' + l.recipient_name : ''}
        </div>
        <div className="t-sm" style={{ color: l.is_gift ? 'var(--ok)' : 'var(--muted)', fontWeight: l.is_gift ? 700 : 400 }}>
          {l.is_gift ? t('Omaggio', 'Free gift') : money(val, lang)}
          {!l.is_gift && d > 0 ? ` · −${d}%` : ''}
          {!l.is_gift && l.qty > 1 ? ' × ' + l.qty : ''}
        </div>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginLeft: 'auto' }}>
        {canEditPrice(l) && (
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 2, border: '1px solid var(--hair)', borderRadius: 7, padding: '2px 5px', background: 'var(--surface)', flexShrink: 0 }} title={priceLabel}>
            <span style={{ color: 'var(--muted-2)', fontWeight: 700, fontSize: 11 }}>€</span>
            <NumInput money min={0} max={99999} value={l.unit_price} aria-label={priceLabel}
              onChange={(unit_price) => onPatch(l.key, { unit_price })}
              style={{ width: 46, textAlign: 'right', border: 'none', outline: 'none', background: 'transparent', fontSize: 12, fontWeight: 700, fontFamily: 'ui-monospace, monospace' }} />
          </div>
        )}
        {countable && !l.is_gift && (
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 1, border: '1px solid ' + (l.disc > 0 ? 'var(--clay)' : 'var(--hair)'), borderRadius: 7, padding: '2px 5px', background: 'var(--surface)', flexShrink: 0 }} title={t('Sconto riga', 'Line discount')}>
            <NumInput integer min={0} max={100} value={l.disc}
              onChange={(disc) => onPatch(l.key, discountPatch(l, 'disc', disc))}
              style={{ width: 24, textAlign: 'right', border: 'none', outline: 'none', background: 'transparent', fontSize: 12, fontWeight: 700, fontFamily: 'ui-monospace, monospace' }} />
            <span style={{ color: 'var(--muted-2)', fontWeight: 700, fontSize: 11 }}>%</span>
          </div>
        )}
        {countable && (
          <button onClick={() => onPatch(l.key, { is_gift: !l.is_gift })} title={t('Ometti pagamento', 'Comp this item')} className="dk-iconbtn"
            style={{ width: 26, height: 26, flexShrink: 0, background: l.is_gift ? 'var(--ok-tint)' : 'transparent', borderRadius: 7 }}>
            <Icon name="gift" size={14} color={l.is_gift ? 'var(--ok)' : 'var(--muted-2)'} />
          </button>
        )}
        {countable ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
            <button className="dk-iconbtn" aria-label={l.qty === 1 ? t('Togli', 'Remove') : t('Uno in meno', 'One less')} style={{ width: 26, height: 26, fontSize: 16, fontWeight: 700, lineHeight: 1, color: 'var(--ink-2)' }}
              onClick={() => (l.qty === 1 ? onRemove(l.key) : onStep(l, -1))}>
              {l.qty === 1 ? <Icon name="x" size={13} /> : '−'}
            </button>
            <span className="t-num" style={{ minWidth: 18, textAlign: 'center', fontWeight: 700, fontSize: 13.5 }}>{l.qty}</span>
            <button className="dk-iconbtn" aria-label={t('Uno in più', 'One more')} style={{ width: 26, height: 26 }} onClick={() => onStep(l, 1)}><Icon name="plus" size={13} /></button>
          </div>
        ) : (
          <button className="dk-iconbtn" aria-label={t('Togli', 'Remove')} style={{ width: 26, height: 26, flexShrink: 0 }} onClick={() => onRemove(l.key)}><Icon name="x" size={13} /></button>
        )}
      </div>
    </div>
  );
}
