// OrderModal.jsx — la scheda di un ordine del negozio online: cliente, consegna,
// righe e importi, e le azioni del suo stato (pronto, spedito, ritirato,
// annulla, annulla e rimborsa). Il rimborso lo fa il titolare.
import React, { useState } from 'react';
import { fmtDateIt, fmtEur, fmtTime, Icon, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { DkConfirm, DkModal } from '../../ui/index.js';
import { shopApi } from '../../api/shop.js';
import { cancelReasonLabel, orderActions, orderBadge, orderStatusMeta, partlyRefunded, refundLeft } from './lib.js';

export default function OrderModal({ order, isOwner, onClose, onChanged }) {
  const { t, lang, fireToast } = useDash();
  const [busy, setBusy] = useState(false);
  const [tracking, setTracking] = useState(order.tracking || '');
  const [confirm, setConfirm] = useState(null); // azione da confermare: cancel | refund
  const meta = orderBadge(order, t);
  const actions = orderActions(order, t);
  const shipping = order.fulfilment === 'shipping';
  const reason = cancelReasonLabel(order.cancel_reason, t);

  const run = async (act) => {
    if (busy) return;
    if (act.ownerOnly && !isOwner) {
      fireToast({ msg: t('Il rimborso lo fa il titolare', 'Only the owner can refund'), icon: 'lock' });
      return;
    }
    setBusy(true);
    try {
      const updated = act.status
        ? await shopApi.setStatus(order.id, { status: act.status, tracking: act.tracking ? tracking.trim() : '' })
        : await shopApi.cancel(order.id);
      setConfirm(null);
      fireToast({ msg: t(`Ordine #${order.code}: ${orderStatusMeta(updated.status, t).label}`, `Order #${order.code}: ${orderStatusMeta(updated.status, t).label}`), icon: 'check' });
      onChanged(updated);
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally { setBusy(false); }
  };

  const ask = (act) => (act.status ? run(act) : setConfirm(act));

  return (
    <React.Fragment>
      <DkModal open onClose={onClose} width={620}
        title={t(`Ordine #${order.code}`, `Order #${order.code}`)}
        sub={`${fmtDateIt(order.created_at, { weekday: false, year: true })} · ${fmtTime(order.created_at)}`}
        foot={actions.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, justifyContent: 'flex-end', width: '100%' }}>
            {actions.map((act) => {
              const off = busy || (act.ownerOnly && !isOwner);
              return (
                <button key={act.key} aria-disabled={off}
                  className={act.danger ? 'dk-btn dk-btn--ghost' : 'dk-btn dk-btn--clay'}
                  style={{ ...(act.danger ? { color: 'var(--danger)' } : null), opacity: off ? 0.55 : 1 }}
                  title={act.ownerOnly && !isOwner ? t('Solo il titolare', 'Owner only') : ''}
                  onClick={() => ask(act)}>
                  {!act.danger && <Icon name="check" size={15} color="#fff" />}{act.label}
                </button>
              );
            })}
          </div>
        )}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 16, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12, fontWeight: 700, color: meta.color, background: meta.tint, padding: '4px 10px', borderRadius: 99 }}>{meta.label}</span>
          {order.refund_due && <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--danger)' }}>{t('Pagato ma da rimborsare', 'Paid, refund due')}</span>}
          {reason && <span className="t-sm" style={{ color: 'var(--muted)' }}>{reason}</span>}
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16, marginBottom: 18 }}>
          <div>
            <div className="t-meta" style={{ marginBottom: 5 }}>{t('Cliente', 'Client')}</div>
            <div style={{ fontWeight: 700 }}>{order.client_name || t('Cliente eliminata', 'Deleted client')}</div>
            {order.client_phone && <div className="t-sm">{order.client_phone}</div>}
            {order.client_email && <div className="t-sm" style={{ color: 'var(--muted)' }}>{order.client_email}</div>}
          </div>
          <div>
            <div className="t-meta" style={{ marginBottom: 5 }}>{shipping ? t('Spedizione', 'Shipping') : t('Ritiro in salone', 'Pickup at the salon')}</div>
            {shipping ? (
              <div className="t-sm" style={{ lineHeight: 1.5 }}>
                <b>{order.shipping_name}</b><br />
                {order.shipping_address}<br />
                {order.shipping_zip} {order.shipping_city} {order.shipping_province}
                {order.shipping_phone && <React.Fragment><br />{order.shipping_phone}</React.Fragment>}
              </div>
            ) : (
              <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('La cliente passa in salone.', 'The client collects at the salon.')}</div>
            )}
          </div>
        </div>

        <div className="dk-card" style={{ padding: 0, marginBottom: 14 }}>
          {order.lines.map((l) => (
            <div key={l.id} style={{ display: 'flex', gap: 12, padding: '10px 14px', borderTop: '1px solid var(--hair)' }}>
              <div style={{ flex: 1 }}>{l.name} <span style={{ color: 'var(--muted)' }}>× {l.qty}</span></div>
              <div className="t-num">{fmtEur(l.amount, lang)}</div>
            </div>
          ))}
          <div style={{ display: 'flex', gap: 12, padding: '8px 14px', borderTop: '1px solid var(--hair)', color: 'var(--muted)' }}>
            <div style={{ flex: 1 }}>{t('Spedizione', 'Shipping')}</div>
            <div className="t-num">{Number(order.shipping_cost) > 0 ? fmtEur(order.shipping_cost, lang) : '—'}</div>
          </div>
          <div style={{ display: 'flex', gap: 12, padding: '10px 14px', borderTop: '1px solid var(--hair)', fontWeight: 800 }}>
            <div style={{ flex: 1 }}>{t('Totale', 'Total')}</div>
            <div className="t-num">{fmtEur(order.total, lang)}</div>
          </div>
          {partlyRefunded(order) && (
            <div data-partly-refunded style={{ display: 'flex', gap: 12, padding: '8px 14px', borderTop: '1px solid var(--hair)', color: 'var(--danger)', fontWeight: 700 }}>
              <div style={{ flex: 1 }}>{t('Già rimborsato in parte su Stripe', 'Already partly refunded on Stripe')}</div>
              <div className="t-num">−{fmtEur(order.refunded_amount, lang)}</div>
            </div>
          )}
        </div>
        {partlyRefunded(order) && (
          <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 12 }}>
            {t('La parte rimborsata è già uscita dalla cassa. I prodotti resi vanno caricati a mano dal Magazzino.',
              'The refunded part has already left the register. Returned products must be loaded by hand from the Stock page.')}
          </div>
        )}

        {order.notes && (
          <div className="t-sm" style={{ marginBottom: 12 }}><b>{t('Note della cliente', 'Client notes')}:</b> {order.notes}</div>
        )}
        {order.sale_id && (
          <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 12 }}>
            {t(`Registrato in cassa come vendita #${order.sale_id} (carta, online).`, `Recorded at the register as sale #${order.sale_id} (card, online).`)}
          </div>
        )}
        {shipping && actions.some((a) => a.tracking) && (
          <div>
            <div className="t-meta" style={{ marginBottom: 5 }}>{t('Tracciamento (facoltativo)', 'Tracking (optional)')}</div>
            <input className="dk-input" value={tracking} maxLength={200} onChange={(e) => setTracking(e.target.value)}
              placeholder={t('es. corriere e numero di spedizione', 'e.g. carrier and tracking number')} />
          </div>
        )}
        {order.tracking && !actions.some((a) => a.tracking) && (
          <div className="t-sm"><b>{t('Tracciamento', 'Tracking')}:</b> {order.tracking}</div>
        )}
      </DkModal>

      <DkConfirm
        open={!!confirm}
        busy={busy}
        onClose={() => setConfirm(null)}
        onConfirm={() => confirm && run(confirm)}
        title={confirm?.label}
        message={confirm?.key === 'refund'
          ? t(`Rimborsare ${fmtEur(refundLeft(order), lang)} sulla carta della cliente?`, `Refund ${fmtEur(refundLeft(order), lang)} to the client's card?`)
          : t('Annullare l\'ordine non pagato?', 'Cancel the unpaid order?')}
        detail={confirm?.key === 'refund'
          ? t('Il rimborso parte su Stripe, i prodotti tornano a magazzino e la vendita si annulla in cassa (con i punti fedeltà). Non si può tornare indietro.',
            'The refund starts on Stripe, products go back to stock and the sale is voided at the register (with loyalty points). This cannot be undone.')
          : t('Il link di pagamento si chiude e i pezzi tornano disponibili.', 'The payment link closes and the items become available again.')}
        confirmLabel={confirm?.label}
        cancelLabel={t('Indietro', 'Back')}
      />
    </React.Fragment>
  );
}
