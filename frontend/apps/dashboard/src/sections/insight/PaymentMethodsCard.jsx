// insight/PaymentMethodsCard.jsx — «Incassi per metodo»: contanti, carta,
// bonifico, altro (e gift card a parte) del periodo e della sede scelti in
// Analisi (GET /api/insights/payment-methods). I conti stanno in paymentMethods.js.
import { methodDetail, methodRows, methodsEmpty } from './paymentMethods.js';

export default function PaymentMethodsCard({ data, eur, t }) {
  const rows = methodRows(data, t);
  return (
    <div data-payment-methods className="dk-card" style={{ padding: 22 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 14, gap: 12 }}>
        <div>
          <div className="t-meta">{t('Incassi per metodo di pagamento', 'Takings by payment method')}</div>
          <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 4 }}>
            {t('Come nella Cassa del giorno: pagamenti arrivati, rettifiche e rimborsi.', 'As in the day register: payments received, adjustments and refunds.')}
          </div>
        </div>
        <div style={{ textAlign: 'right' }}>
          <div className="t-meta" style={{ fontSize: 10 }}>{t('Incassato', 'Cashed in')}</div>
          <div className="t-num" style={{ fontSize: 22, fontWeight: 800 }}>{eur(Number(data?.cash_in || 0))}</div>
        </div>
      </div>
      {methodsEmpty(data) ? (
        <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Nessun incasso nel periodo.', 'No takings in this period.')}</div>
      ) : rows.map((r) => {
        const detail = methodDetail(r, eur, t);
        return (
          <div key={r.key} data-method-row={r.key} style={{ padding: '9px 0', borderTop: '1px solid var(--hair)' }}>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 10 }}>
              <span style={{ fontWeight: 700, fontSize: 13.5, flex: 1, color: r.giftCard ? 'var(--muted)' : 'var(--ink)' }}>{r.label}</span>
              <span className="t-num" style={{ fontWeight: 800, fontSize: 14, color: r.net < 0 ? 'var(--danger)' : r.giftCard ? 'var(--muted)' : 'var(--ink)' }}>
                {r.net < 0 ? '−' + eur(Math.abs(r.net)) : eur(r.net)}
              </span>
            </div>
            {!r.giftCard && (
              <div style={{ height: 4, borderRadius: 99, background: 'var(--surface-2)', marginTop: 6 }}>
                <div style={{ width: r.share + '%', height: '100%', borderRadius: 99, background: 'var(--clay)' }} />
              </div>
            )}
            {r.giftCard && (
              <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 3 }}>
                {t('già incassate alla vendita della carta: fuori dall’incassato', 'already cashed when the card was sold: not in the total')}
              </div>
            )}
            {detail && <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 4 }}>{detail}</div>}
          </div>
        );
      })}
    </div>
  );
}
