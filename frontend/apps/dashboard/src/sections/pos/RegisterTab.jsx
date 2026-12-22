// RegisterTab — «Cassa»: la cassa di un giorno da GET /api/sales/register.
// Ogni pagamento arrivato quel giorno (anche saldi di conti vecchi e caparre),
// i totali per metodo e la divisione con/senza scontrino. Il denaro si conta
// quando arriva, con la stessa regola del riepilogo in agenda (`cash_in`).
// I movimenti di cassa manuali del titolare (± «Rettifiche») stanno a parte,
// già dentro «Incassato»; solo il titolare li registra («Movimento di cassa»)
// e legge il registro delle rettifiche («Rettifiche»). Anche i rimborsi fatti
// quel giorno su vendite di giorni prima (un ordine online pagato il 28 e
// rimborsato il 10: la vendita resta il 28, il denaro esce il 10) stanno a
// parte, già tolti da «Incassato».
import { useEffect, useState } from 'react';
import { EmptyState, Icon, fmtTime, todayStr, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { inputCss, methodLabel, money, payMethods } from './lib.js';
import { salesApi } from '../../api/sales.js';
import { useLatestRequest } from '../../hooks/useLatestRequest.js';
import NoReceiptBadge from './NoReceiptBadge.jsx';
import CashMovementModal from './CashMovementModal.jsx';
import CorrectionsModal from './CorrectionsModal.jsx';
import DateInput from '../../ui/DateInput.jsx';
import LocationSelect from '../../ui/LocationSelect.jsx';
import { chosenLocation, locationFilterParams } from '../../ui/locationFilter.js';

export default function RegisterTab() {
  const { t, lang, fireToast, hasScope, session, locations, allLocations, locationId } = useDash();
  const isOwner = !!session?.is_owner;
  const [day, setDay] = useState(todayStr());
  /* Con più sedi la cassa si legge sede per sede (rilievo 33): la receptionist
   * di Nord confronta il cassetto con la cassa di Nord, non con la somma delle
   * sedi. «Tutte le sedi» di serie, come in Analisi; con una sede nulla cambia.
   * Fra le scelte anche le sedi chiuse (`allLocations`): la cassa di un giorno
   * passato si rilegge ancora da sola. */
  const [locId, setLocId] = useState(null);
  const filterLoc = chosenLocation(allLocations, locId);
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);   // non si è caricata: senza, restavano i riquadri grigi per sempre
  const [movementOpen, setMovementOpen] = useState(false);
  const [correctionsOpen, setCorrectionsOpen] = useState(false);
  // Cambia dopo un movimento registrato: la cassa del giorno si rilegge.
  const [reloadKey, setReloadKey] = useState(0);
  const req = useLatestRequest();

  useEffect(() => {
    if (!hasScope('sales')) return;
    const seq = req.begin();
    setData(null);
    setFailed(false);
    salesApi.register(day, locationFilterParams(allLocations, filterLoc))
      .then((r) => { if (req.isLatest(seq)) setData(r); })
      .catch((err) => { if (req.isLatest(seq)) { setFailed(true); toastApiError(err, fireToast, t); } });
  }, [day, reloadKey, filterLoc]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!hasScope('sales')) {
    return (
      <div className="dk-card" style={{ padding: '36px 24px', textAlign: 'center', maxWidth: 900 }}>
        <Icon name="alert" size={26} color="var(--muted-2)" />
        <div className="t-body" style={{ color: 'var(--muted)', marginTop: 10 }}>
          {t('Serve il permesso "vendite" per vedere la cassa.', 'The "sales" permission is required to view the register.')}
        </div>
      </div>
    );
  }

  const kpis = data ? [
    [t('Incassato', 'Cashed in'), money(data.cash_in, lang), t('denaro entrato nel giorno', 'money received that day'), 'wallet'],
    [t('Venduto', 'Sold'), money(data.sold, lang), Number(data.due_left) > 0 ? t(`di cui ${money(data.due_left, 'it')} da saldare`, `${money(data.due_left, 'en')} left to pay`) : t('conti del giorno', 'bills of the day'), 'box'],
    [t('Con scontrino', 'With receipt'), money(data.receipt, lang), t('pagamenti del giorno', 'payments of the day'), 'check'],
    [t('Senza scontrino', 'Without receipt'), money(data.no_receipt, lang), t('pagamenti del giorno', 'payments of the day'), 'alert'],
  ] : [];
  const methods = data ? payMethods(t).filter(([k]) => Number(data.by_method[k] || 0) !== 0) : [];
  // Movimenti manuali del titolare: un server di prima non manda il campo (0).
  const adjustments = data ? Number(data.adjustments || 0) : 0;
  const movements = data?.movements || [];
  // Rimborsi di vendite di altri giorni: un server di prima non manda i campi (0, []).
  const saleRefunded = data ? Number(data.sale_refunded || 0) : 0;
  const refunds = data?.refunds || [];

  return (
    <div style={{ maxWidth: 900 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16, flexWrap: 'wrap' }}>
        <div className="t-sm" style={{ color: 'var(--muted)', flex: 1, minWidth: 220 }}>
          {t('Tutti i pagamenti arrivati nel giorno: conti, vendite da banco, saldi e caparre.', 'Every payment received that day: bills, counter sales, balances and deposits.')}
        </div>
        <LocationSelect locations={allLocations} value={filterLoc} onChange={setLocId} t={t} />
        <DateInput value={day} max={todayStr()} onPick={setDay} style={inputCss} aria-label={t('Giorno', 'Day')} />
        {isOwner && (
          <button className="dk-btn dk-btn--ghost" style={{ height: 36, fontSize: 12.5 }} onClick={() => setMovementOpen(true)}>
            <Icon name="wallet" size={14} />{t('Movimento di cassa', 'Cash movement')}
          </button>
        )}
        {isOwner && (
          <button className="dk-btn dk-btn--ghost" style={{ height: 36, fontSize: 12.5 }} onClick={() => setCorrectionsOpen(true)}>
            <Icon name="list" size={14} />{t('Rettifiche', 'Corrections')}
          </button>
        )}
      </div>

      {failed && (
        <EmptyState icon="alert" title={t('Errore di caricamento', 'Loading error')} sub={t('La cassa di questo giorno non si è caricata.', 'This day’s register could not be loaded.')}
          action={t('Riprova', 'Retry')} onAction={() => setReloadKey((k) => k + 1)} />
      )}
      <div style={{ display: failed ? 'none' : 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12, marginBottom: 14 }}>
        {!data ? [...Array(4)].map((_, i) => <div key={i} className="skel" style={{ height: 92, borderRadius: 16 }} />) : kpis.map(([l, v, cap, ic]) => (
          <div key={l} className="dk-card" style={{ padding: '14px 16px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7, marginBottom: 6 }}>
              <Icon name={ic} size={15} color="var(--clay-ink)" /><span className="t-meta">{l}</span>
            </div>
            <div className="t-num" style={{ fontSize: 20, fontWeight: 800 }}>{v}</div>
            <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 2 }}>{cap}</div>
          </div>
        ))}
      </div>

      {data && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 18 }}>
          {methods.map(([k, label]) => (
            <span key={k} className="dk-pill" data-method={k} style={{ padding: '6px 12px', fontSize: 13, cursor: 'default' }}>
              {label} <b className="t-num">{money(data.by_method[k], lang)}</b>
            </span>
          ))}
          {Number(data.refunded) > 0 && (
            <span className="dk-pill" style={{ padding: '6px 12px', fontSize: 13, cursor: 'default', color: 'var(--danger)' }}>
              {t('Caparre restituite', 'Deposits refunded')} <b className="t-num">−{money(data.refunded, lang)}</b>
            </span>
          )}
          {adjustments !== 0 && (
            <span className="dk-pill" style={{ padding: '6px 12px', fontSize: 13, cursor: 'default', color: adjustments < 0 ? 'var(--danger)' : 'var(--ink)' }}
              title={Object.entries(data.adjustments_by_method || {}).map(([k, v]) => `${methodLabel(k, t)} ${money(v, lang)}`).join(' · ')}>
              {t('Rettifiche', 'Adjustments')} <b className="t-num">{adjustments > 0 ? '+' : '−'}{money(Math.abs(adjustments), lang)}</b>
            </span>
          )}
          {saleRefunded > 0 && (
            <span data-sale-refunded className="dk-pill" style={{ padding: '6px 12px', fontSize: 13, cursor: 'default', color: 'var(--danger)' }}
              title={Object.entries(data.sale_refunds_by_method || {}).map(([k, v]) => `${methodLabel(k, t)} ${money(v, lang)}`).join(' · ')}>
              {t('Rimborsi', 'Refunds')} <b className="t-num">−{money(saleRefunded, lang)}</b>
            </span>
          )}
          {!methods.length && adjustments === 0 && saleRefunded === 0 && <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Nessun incasso in questo giorno.', 'No payments on this day.')}</span>}
        </div>
      )}

      {data && data.payments.length > 0 && (
        <div className="dk-card" style={{ overflow: 'hidden' }}>
          {data.payments.map((p, i) => (
            <div key={p.id} style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '12px 18px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
              <span className="t-num t-sm" style={{ color: 'var(--muted)', width: 44, flexShrink: 0 }}>{fmtTime(p.created_at)}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 700, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {p.client_name || t('Da banco', 'Walk-in')}
                </div>
                <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span style={{ fontWeight: 600, color: 'var(--clay-ink)' }}>
                    {p.is_deposit ? t('Caparra', 'Deposit') : p.is_settlement ? t('Saldo conto precedente', 'Earlier bill balance') : p.kind === 'checkout' ? t('Check-out', 'Check-out') : t('Da banco', 'Counter sale')}
                  </span>
                  <span>· #{p.sale_id}</span>
                  {!p.receipt_issued && <NoReceiptBadge t={t} />}
                </div>
              </div>
              <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--ink-2)', background: 'var(--surface-2)', padding: '4px 10px', borderRadius: 99, flexShrink: 0 }}>
                {methodLabel(p.method, t)}{p.gift_card_code ? ' · ' + p.gift_card_code : ''}
              </span>
              <span className="t-num" style={{ fontSize: 15, fontWeight: 800, width: 80, textAlign: 'right', flexShrink: 0 }}>{money(p.amount, lang)}</span>
            </div>
          ))}
        </div>
      )}

      {/* rimborsi di vendite di altri giorni: la vendita resta nel suo giorno, il denaro esce oggi */}
      {refunds.length > 0 && (
        <div data-register-refunds style={{ marginTop: 18 }}>
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Rimborsi', 'Refunds')}</div>
          <div className="dk-card" style={{ overflow: 'hidden' }}>
            {refunds.map((r, i) => (
              <div key={r.id} style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '12px 18px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                <span className="t-num t-sm" style={{ color: 'var(--muted)', width: 44, flexShrink: 0 }}>{fmtTime(r.created_at)}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {r.client_name || r.reason || t('Rimborso', 'Refund')}
                  </div>
                  <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>
                    <span style={{ fontWeight: 600, color: 'var(--danger)' }}>{r.reason || t('Rimborso', 'Refund')}</span>
                    {r.sale_id ? ' · #' + r.sale_id : ''}
                  </div>
                </div>
                <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--ink-2)', background: 'var(--surface-2)', padding: '4px 10px', borderRadius: 99, flexShrink: 0 }}>
                  {methodLabel(r.method, t)}
                </span>
                <span className="t-num" style={{ fontSize: 15, fontWeight: 800, width: 80, textAlign: 'right', flexShrink: 0, color: 'var(--danger)' }}>
                  −{money(Math.abs(Number(r.amount)), lang)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* movimenti di cassa manuali del titolare: entrate e uscite fuori dalle vendite */}
      {movements.length > 0 && (
        <div style={{ marginTop: 18 }}>
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Movimenti di cassa', 'Cash movements')}</div>
          <div className="dk-card" style={{ overflow: 'hidden' }}>
            {movements.map((m, i) => (
              <div key={m.id} style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '12px 18px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                <span className="t-num t-sm" style={{ color: 'var(--muted)', width: 44, flexShrink: 0 }}>{fmtTime(m.created_at)}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{m.reason}</div>
                  <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>
                    <span style={{ fontWeight: 600, color: 'var(--warn)' }}>{t('Rettifica', 'Adjustment')}</span>
                    {m.created_by_name ? ' · ' + m.created_by_name : ''}
                  </div>
                </div>
                <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--ink-2)', background: 'var(--surface-2)', padding: '4px 10px', borderRadius: 99, flexShrink: 0 }}>
                  {methodLabel(m.method, t)}
                </span>
                <span className="t-num" style={{ fontSize: 15, fontWeight: 800, width: 80, textAlign: 'right', flexShrink: 0, color: Number(m.amount) < 0 ? 'var(--danger)' : 'var(--ink)' }}>
                  {Number(m.amount) < 0 ? '−' : '+'}{money(Math.abs(Number(m.amount)), lang)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {movementOpen && (
        <CashMovementModal day={day} locations={locations} defaultLocationId={chosenLocation(locations, filterLoc) || locationId} fireToast={fireToast} t={t} lang={lang}
          onClose={() => setMovementOpen(false)} onDone={() => setReloadKey((k) => k + 1)} />
      )}
      {correctionsOpen && <CorrectionsModal onClose={() => setCorrectionsOpen(false)} fireToast={fireToast} t={t} lang={lang} />}
    </div>
  );
}
