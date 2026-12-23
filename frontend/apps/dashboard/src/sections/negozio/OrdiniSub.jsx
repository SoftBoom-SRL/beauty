// OrdiniSub.jsx — gli ordini del negozio online (GET /api/shop/orders), filtrati
// per gruppo di stati, con la scheda dell'ordine e le sue azioni.
import React, { useState } from 'react';
import { EmptyState, fmtDate, fmtEur, fmtTime, Icon, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import SearchToolbar from '../../ui/SearchToolbar.jsx';
import { useDebounced } from '../../hooks/useDebounced.js';
import { useResource } from '../../hooks/useResource.js';
import { shopApi } from '../../api/shop.js';
import { linesSummary, orderBadge, orderFilters } from './lib.js';
import OrderModal from './OrderModal.jsx';

const PAGE = 30;

export default function OrdiniSub({ isOwner, liveTick }) {
  const { t, lang, fireToast } = useDash();
  const [filter, setFilter] = useState('open');
  const [q, setQ] = useState('');
  const qDeb = useDebounced(q, 300);
  const [offset, setOffset] = useState(0);
  const [tick, setTick] = useState(0);
  const [sel, setSel] = useState(null);

  const { data, loading } = useResource(() => shopApi.orders({
    status: filter || undefined, q: qDeb || undefined, limit: PAGE, offset,
  }), [filter, qDeb, offset, tick, liveTick], {
    fallback: { items: [], count: 0, open_count: 0 },
    onError: (err) => toastApiError(err, fireToast, t),
  });
  const items = data?.items || [];
  const count = data?.count || 0;

  const pick = (f) => { setFilter(f); setOffset(0); };

  return (
    <React.Fragment>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 14 }}>
        {orderFilters(t).map(([k, label]) => (
          <button key={k || 'all'} className={'dk-pill' + (filter === k ? ' dk-pill--on' : '')} onClick={() => pick(k)}>
            {filter === k && <Icon name="check" size={13} color="#fff" stroke={2.4} />}
            {label}
            {k === 'open' && data?.open_count > 0 ? ` · ${data.open_count}` : ''}
          </button>
        ))}
      </div>
      <SearchToolbar q={q} setQ={(v) => { setQ(v); setOffset(0); }}
        placeholder={t('Cerca per cliente o numero d\'ordine', 'Search by client or order number')} />

      <div className="dk-card" style={{ padding: 0, overflow: 'hidden' }}>
        {data === null && loading ? (
          <div style={{ padding: 18 }}>{[...Array(4)].map((_, i) => <div key={i} className="skel" style={{ height: 44, borderRadius: 10, marginBottom: 8 }} />)}</div>
        ) : items.length === 0 ? (
          <EmptyState icon="box" title={t('Nessun ordine', 'No orders')}
            sub={filter === 'open'
              ? t('Gli ordini pagati dalle clienti compaiono qui, da preparare.', 'Orders paid by clients appear here, ready to prepare.')
              : t('Nessun ordine con questo filtro.', 'No orders with this filter.')} />
        ) : (
          <div style={{ opacity: loading ? 0.55 : 1, transition: 'opacity 120ms' }}>
            {items.map((o) => {
              const meta = orderBadge(o, t);
              return (
                <div key={o.id} className="dk-row" onClick={() => setSel(o)}
                  style={{ display: 'grid', gridTemplateColumns: '90px 1.4fr 2fr 110px 170px', gap: 12, padding: '12px 20px', alignItems: 'center', borderTop: '1px solid var(--hair)', cursor: 'pointer' }}>
                  <div>
                    <div className="t-num" style={{ fontWeight: 700 }}>#{o.code}</div>
                    <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{fmtDate(o.created_at, lang, { weekday: false })} · {fmtTime(o.created_at)}</div>
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{o.client_name || t('Cliente eliminata', 'Deleted client')}</div>
                    <div className="t-sm" style={{ color: 'var(--muted-2)' }}>
                      <Icon name={o.fulfilment === 'shipping' ? 'send' : 'mapPin'} size={12} />{' '}
                      {o.fulfilment === 'shipping' ? t('Spedizione', 'Shipping') : t('Ritiro in salone', 'Pickup')}
                    </div>
                  </div>
                  <div className="t-sm" style={{ color: 'var(--ink-2)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{linesSummary(o.lines)}</div>
                  <div className="t-num" style={{ fontWeight: 700 }}>{fmtEur(o.total, lang)}</div>
                  <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}>
                    <span style={{ fontSize: 11.5, fontWeight: 700, color: meta.color, background: meta.tint, padding: '3px 9px', borderRadius: 99, whiteSpace: 'nowrap' }}>{meta.label}</span>
                    {o.refund_due && <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--danger)' }}>{t('Da rimborsare', 'Refund due')}</span>}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {count > PAGE && (
        <div style={{ display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: 10, marginTop: 12 }}>
          <span className="t-sm" style={{ color: 'var(--muted)' }}>{offset + 1}–{Math.min(offset + PAGE, count)} / {count}</span>
          <button className="dk-btn dk-btn--ghost" aria-label={t('Pagina precedente', 'Previous page')} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}><Icon name="chevL" size={15} /></button>
          <button className="dk-btn dk-btn--ghost" aria-label={t('Pagina successiva', 'Next page')} disabled={offset + PAGE >= count} onClick={() => setOffset(offset + PAGE)}><Icon name="chevR" size={15} /></button>
        </div>
      )}

      {sel && (
        <OrderModal order={sel} isOwner={isOwner} onClose={() => setSel(null)}
          onChanged={(o) => { setSel(o); setTick((n) => n + 1); }} />
      )}
    </React.Fragment>
  );
}
