// Ordini.jsx — «I miei ordini» del negozio online: stato, righe, totale, il
// tracciamento della spedizione e «Paga ora» per un ordine ancora da pagare
// (finché il link di Stripe è aperto). Data: GET /api/shop/client/orders.
import { Icon, fmtEur, toastApiError } from '@youty/shared';
import { useApp } from '../ctx.jsx';
import { getShopOrders } from '../api/client.js';
import { ClientSubHead } from '../components/ClientSubHead.jsx';
import { DashedEmpty } from '../components/DashedEmpty.jsx';
import { NotLoaded } from '../components/NotLoaded.jsx';
import { useApiData } from '../hooks/useApiData.js';
import { useSettling } from '../hooks/useSettling.js';
import { fmtDayMed } from '../lib/dates.js';
import { orderStatusLabel } from '../lib/shop.js';

export default function Ordini() {
  const { t, lang, brand, setView, viewParams, fireToast } = useApp();
  const { data: orders, error, reload } = useApiData(getShopOrders, [], { onError: (e) => toastApiError(e, fireToast, t) });
  const loading = !orders && !error;
  // Quello appena pagato, finché il server non lo sa.
  const justPaid = (o) => o.id === viewParams?.paid && o.status === 'pending_payment';
  useSettling(!!orders?.some(justPaid), orders, reload);

  return (
    <div style={{ paddingBottom: 30 }}>
      <ClientSubHead brand={brand} title={t('I miei ordini', 'My orders')} onBack={() => setView(viewParams?.from || 'negozio')} />
      <div style={{ padding: '4px 22px' }}>
        {loading ? (
          <div className="skel" style={{ height: 160, borderRadius: 'var(--r-md)' }} />
        ) : !orders ? (
          <NotLoaded what={t('i tuoi ordini', 'your orders')} onRetry={reload} t={t} />
        ) : !orders.length ? (
          <DashedEmpty>{t('Non hai ancora ordini.', 'You have no orders yet.')}</DashedEmpty>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }} className="stagger">
            {orders.map((o) => {
              const done = ['completed', 'cancelled', 'refunded'].includes(o.status);
              return (
                <div key={o.id} className="card" style={{ padding: 16, opacity: done ? 0.85 : 1 }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 6 }}>
                    <div style={{ fontWeight: 800, flex: 1 }}>{t('Ordine', 'Order')} #{o.code}</div>
                    <div className="t-sm" style={{ color: 'var(--muted)' }}>{fmtDayMed(o.created_at, lang)}</div>
                  </div>
                  <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '5px 11px', borderRadius: 99, background: 'var(--brand-tint)', color: 'var(--brand-ink)', fontWeight: 700, fontSize: 12.5, marginBottom: 10 }}>
                    <Icon name={o.fulfilment === 'shipping' ? 'send' : 'mapPin'} size={13} color="var(--brand-ink)" />
                    {justPaid(o) ? t('Pagamento in registrazione', 'Recording your payment') : orderStatusLabel(o, t)}
                  </div>
                  {o.lines.map((l) => (
                    <div key={l.id} className="t-sm" style={{ display: 'flex', gap: 8 }}>
                      <span style={{ flex: 1 }}>{l.name} × {l.qty}</span><span>{fmtEur(l.amount, lang)}</span>
                    </div>
                  ))}
                  {Number(o.shipping_cost) > 0 && (
                    <div className="t-sm" style={{ display: 'flex', gap: 8, color: 'var(--muted)' }}>
                      <span style={{ flex: 1 }}>{t('Spedizione', 'Shipping')}</span><span>{fmtEur(o.shipping_cost, lang)}</span>
                    </div>
                  )}
                  <div style={{ display: 'flex', gap: 8, fontWeight: 800, marginTop: 6 }}>
                    <span style={{ flex: 1 }}>{t('Totale', 'Total')}</span><span>{fmtEur(o.total, lang)}</span>
                  </div>
                  {o.tracking && <div className="t-sm" style={{ marginTop: 8 }}><b>{t('Spedizione:', 'Tracking:')}</b> {o.tracking}</div>}
                  {justPaid(o) ? (
                    <div className="t-sm" style={{ marginTop: 8 }}>{t('Ci vuole un attimo: non serve pagare di nuovo.', 'It takes a moment: no need to pay again.')}</div>
                  ) : o.checkout_url && (
                    <a className="btn btn--brand btn--block press" href={o.checkout_url} style={{ marginTop: 12, height: 46, textDecoration: 'none' }}>
                      <Icon name="lock" size={16} color="var(--brand-on)" />{t('Paga ora', 'Pay now')}
                    </a>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
