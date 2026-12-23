// CorrectionsModal.jsx — il registro delle rettifiche di cassa (GET
// /api/sales/corrections), per il titolare: pagamenti rettificati e movimenti
// manuali, dal più recente, con chi, quando e perché. Si filtra per periodo e
// per tipo. Il registro si legge e basta: non si modifica né si cancella.
import React, { useEffect, useState } from 'react';
import { Icon, toastApiError } from '@youty/shared';
import { DateInput, DkModal, appendPage, counted } from '../../ui/index.js';
import { salesApi } from '../../api/sales.js';
import { useLatestRequest } from '../../hooks/useLatestRequest.js';
import { inputCss, methodLabel, money, saleDateLabel } from './lib.js';
import { correctionText, dayLabel } from './corrections.js';

const LIMIT = 50;

export default function CorrectionsModal({ onClose, fireToast, t, lang }) {
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [kind, setKind] = useState('');
  const [data, setData] = useState(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const req = useLatestRequest();
  const params = (offset) => ({ date_from: dateFrom || null, date_to: dateTo || null, kind: kind || null, limit: LIMIT, offset });

  useEffect(() => {
    const seq = req.begin();
    setData(null);
    salesApi.corrections(params(0))
      .then((r) => { if (req.isLatest(seq)) setData(r); })
      .catch((err) => { if (req.isLatest(seq)) { setData({ count: 0, items: [] }); toastApiError(err, fireToast, t); } });
  }, [dateFrom, dateTo, kind]); // eslint-disable-line react-hooks/exhaustive-deps

  const loadMore = async () => {
    const seq = req.begin();
    setLoadingMore(true);
    try {
      const r = await salesApi.corrections(params(data.items.length));
      if (req.isLatest(seq)) setData((d) => ({ ...d, items: appendPage(d.items, r.items) }));
    } catch (err) {
      if (req.isLatest(seq)) toastApiError(err, fireToast, t);
    } finally {
      setLoadingMore(false);
    }
  };

  const fmt = { t, methodLabel: (m) => methodLabel(m, t), money: (x) => money(x, lang) };

  return (
    <DkModal open onClose={onClose} title={t('Rettifiche di cassa', 'Register corrections')}
      sub={t('Pagamenti rettificati e movimenti manuali: chi, quando e perché.', 'Corrected payments and manual movements: who, when and why.')} width={640}>
      <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
        <select value={kind} onChange={(e) => setKind(e.target.value)} style={{ ...inputCss, cursor: 'pointer', minWidth: 170 }} aria-label={t('Tipo', 'Type')}>
          <option value="">{t('Tutte le rettifiche', 'All corrections')}</option>
          <option value="payments">{t('Pagamenti rettificati', 'Corrected payments')}</option>
          <option value="movement">{t('Movimenti di cassa', 'Cash movements')}</option>
        </select>
        <DateInput optional value={dateFrom} onPick={setDateFrom} style={inputCss} title={t('Dal', 'From')} aria-label={t('Dal', 'From')} />
        <DateInput optional value={dateTo} onPick={setDateTo} style={inputCss} title={t('Al', 'To')} aria-label={t('Al', 'To')} />
      </div>
      {!data ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {[...Array(3)].map((_, i) => <div key={i} className="skel" style={{ height: 58, borderRadius: 12 }} />)}
        </div>
      ) : !data.items.length ? (
        <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '28px 0', textAlign: 'center' }}>
          {t('Nessuna rettifica nel periodo.', 'No corrections in this period.')}
        </div>
      ) : (
        <React.Fragment>
          <div className="t-sm" style={{ color: 'var(--muted-2)', marginBottom: 8 }}>{counted(data.count, t, ['rettifica', 'correction'], ['rettifiche', 'corrections'])}</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            {data.items.map((item, i) => (
              <div key={item.id} style={{ display: 'flex', gap: 12, padding: '10px 4px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                <div style={{ width: 30, height: 30, borderRadius: 9, flexShrink: 0, display: 'grid', placeItems: 'center', background: 'var(--warn-tint)' }}>
                  <Icon name={item.kind === 'movement' ? 'wallet' : 'edit'} size={14} color="var(--warn)" />
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 13.5 }}>
                    {item.kind === 'movement' ? t('Movimento di cassa', 'Cash movement') : t(`Pagamenti della vendita #${item.sale_id}`, `Payments of sale #${item.sale_id}`)}
                    {item.day && <span className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600 }}> · {t('cassa del', 'register of')} {dayLabel(item.day)}</span>}
                  </div>
                  <div className="t-sm t-num" style={{ color: 'var(--ink-2)', marginTop: 2 }}>{correctionText(item, fmt)}</div>
                  <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>«{item.reason}»</div>
                  <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 2 }}>
                    {item.actor_name || t('Titolare', 'Owner')} · {saleDateLabel(item.created_at, lang)}
                  </div>
                </div>
              </div>
            ))}
          </div>
          {data.items.length < data.count && (
            <button className="dk-btn dk-btn--ghost" style={{ marginTop: 10, width: '100%' }} disabled={loadingMore} onClick={loadMore}>
              {loadingMore ? t('Caricamento…', 'Loading…') : t('Carica altre rettifiche', 'Load more corrections')}
            </button>
          )}
        </React.Fragment>
      )}
    </DkModal>
  );
}
