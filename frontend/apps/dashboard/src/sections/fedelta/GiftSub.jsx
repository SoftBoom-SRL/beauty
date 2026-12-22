import React, { useCallback, useEffect, useState } from 'react';
import { fmtEurNoFree, Icon, EmptyState, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { GroupedFilterMenu } from '../../ui/index.js';
import QrMini from './QrMini.jsx';
import Pager from './Pager.jsx';
import GiftCardModal from './modals/GiftCardModal.jsx';
import { ConfirmModal } from '../clienti/components.jsx';
import { GC_STATUS_META, effectiveStatus, isMaskedCode } from './meta.js';
import { shortDate } from './dates.js';
import { creditIcon, creditKind, creditOrigin, sessionsLabel } from './credits.js';
import { giftCardsApi } from '../../api/marketing.js';
import { posLocationParams } from '../../app/locationAccess.js';
import { useLatestRequest } from '../../hooks/useLatestRequest.js';

// L'elenco è paginato lato server. Prima si chiedevano le prime 200 carte e
// basta: un salone che ne ha vendute di più ne vedeva una parte senza che
// niente lo dicesse, e le mancanti erano semplicemente introvabili.
const LIMIT = 24;

const PAY_METHOD_LABELS = {
  cash: { it: 'Contanti', en: 'Cash' },
  card: { it: 'Carta', en: 'Card' },
  transfer: { it: 'Bonifico', en: 'Transfer' },
  other: { it: 'Altro', en: 'Other' },
  // nate già pagate ma senza un incasso: si leggeva «loyalty» e «import»
  loyalty: { it: 'Premio fedeltà', en: 'Loyalty reward' },
  import: { it: 'Credito del gestionale di prima', en: 'Credit from the previous system' },
};

// pagamento e scadenza sono istanti (giorno del salone), la consegna è una data
const dateLabel = shortDate;

export default function GiftSub() {
  const { t, lang, hasScope, fireToast, services, salon, locationId } = useDash();
  const cashLocation = posLocationParams(salon, locationId);   // la sede che incassa
  const canWrite = hasScope('marketing');
  // Incassare una carta è della cassa: «Segna pagata» e «Pagata ora» li usa
  // chi ha `sales`, come chiede il server. Prima servivano i permessi
  // marketing, che il Front desk non ha: la carta comprata dall'app restava
  // «da pagare» e al banco si vendeva una seconda carta (07-04). Una carta che
  // nasce da pagare resta invece del marketing.
  const canCash = hasScope('sales');
  const canCreate = canWrite || canCash;

  const [q, setQ] = useState('');
  const [query, setQuery] = useState('');
  const [statusF, setStatusF] = useState('all');
  const [payF, setPayF] = useState('all');
  const [kindF, setKindF] = useState('all');   // regali, già pagati, sedute dei pacchetti
  const [offset, setOffset] = useState(0);

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [kpi, setKpi] = useState(null);
  const [loading, setLoading] = useState(true);
  const [edit, setEdit] = useState(null);
  const [markingId, setMarkingId] = useState(null);
  const [cancelling, setCancelling] = useState(null);   // carta da annullare (conferma aperta)
  const [cancelReason, setCancelReason] = useState('');
  const [cancelBusy, setCancelBusy] = useState(false);

  // la ricerca si scrive in `query` con un ritardo, e riporta alla prima pagina
  useEffect(() => {
    const tm = setTimeout(() => { setQuery(q); setOffset(0); }, 300);
    return () => clearTimeout(tm);
  }, [q]);

  /* Come in CouponSub: un solo effetto con filtri e offset fra le dipendenze,
   * l'offset azzerato dallo stesso gestore che cambia il filtro, e `req`
   * (useLatestRequest) a scartare le risposte in ritardo (altrimenti si vede una pagina mentre il
   * pager ne annuncia un'altra). */
  const req = useLatestRequest();
  const setFilter = (setter) => (v) => { setter(v); setOffset(0); };

  const reload = useCallback(() => {
    const seq = req.begin();
    setLoading(true);
    giftCardsApi.list({
      status: statusF === 'all' ? undefined : statusF,
      payment_status: payF === 'all' ? undefined : payF,
      kind: kindF === 'all' ? undefined : kindF,
      q: query || undefined,
      limit: LIMIT, offset,
    }).then((res) => {
      if (!req.isLatest(seq)) return;
      setItems(res.items || []);
      setTotal(res.total || 0);
      setKpi(res.kpi || null);
    }).catch((err) => {
      if (!req.isLatest(seq)) return;
      setItems([]); setTotal(0); setKpi(null);
      toastApiError(err, fireToast, t);
    }).finally(() => { if (req.isLatest(seq)) setLoading(false); });
  }, [statusF, payF, kindF, query, offset, fireToast, t, req]);

  useEffect(() => { reload(); }, [reload]);

  const markPaid = async (card, method) => {
    setMarkingId(null);
    try {
      await giftCardsApi.markPaid(card.id, { method, ...cashLocation });
      fireToast({ msg: t('Gift card segnata come pagata', 'Gift card marked as paid'), icon: 'check' });
      reload();
    } catch (err) {
      toastApiError(err, fireToast, t);
    }
  };

  // Una carta pagata la annulla chi ha la cassa, una da pagare il marketing:
  // la stessa regola del server (cancel_gift_card_staff).
  const canCancel = (g) => (g.payment_status === 'paid' ? canCash : canWrite);

  const cancelCard = async () => {
    if (!cancelling || cancelBusy) return;
    setCancelBusy(true);
    try {
      await giftCardsApi.cancel(cancelling.id, { reason: cancelReason.trim() });
      fireToast({ msg: t('Gift card annullata', 'Gift card cancelled'), icon: 'check' });
      setCancelling(null);
      setCancelReason('');
      reload();
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally {
      setCancelBusy(false);
    }
  };

  // La carta della cliente che ne aveva già una è quella vecchia ricaricata:
  // codice e saldo dicono su quale carta è finito il credito.
  const handleSaved = (card) => {
    setEdit(null);
    fireToast({ msg: card?.code
      ? t(`Gift card ${card.code}: saldo ${fmtEurNoFree(card.balance, 'it')}`, `Gift card ${card.code}: balance ${fmtEurNoFree(card.balance, 'en')}`)
      : t('Gift card creata', 'Gift card created'), icon: 'check' });
    reload();
  };

  // `items` è una pagina, non tutte le carte: il numero è esatto solo quando la
  // pagina le contiene tutte, oppure quando il filtro è già «da pagare» e allora
  // il totale del server è proprio quello. Altrimenti si mostra l'etichetta
  // senza cifra, invece di un conteggio che parla solo della pagina a video.
  const pageUnpaid = items.filter((g) => g.payment_status === 'unpaid').length;
  const unpaidExact = payF === 'unpaid' ? total : (total <= items.length ? pageUnpaid : null);
  const showUnpaid = unpaidExact === null ? pageUnpaid > 0 : unpaidExact > 0;

  return (
    <React.Fragment>
      <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 16 }}>
        {t('Valore prepagato: il centro incassa subito e onora la card quando viene riscattata. Monitora qui il saldo ancora da onorare.', 'Prepaid value: the salon collects up front and honours the card when redeemed. Track the outstanding balance here.')}
        {' '}{t('Qui ci sono anche i trattamenti già pagati dalle clienti e le sedute dei pacchetti venduti in cassa.', 'Prepaid treatments and the sessions of packages sold at the till are here too.')}
      </div>

      {/* KPI header — sold / redeemed / outstanding from the API `kpi` envelope */}
      {loading && !kpi ? (
        <div className="skel" style={{ height: 104, borderRadius: 16, marginBottom: 18 }} />
      ) : (
        <div className="dk-card" style={{ display: 'flex', alignItems: 'stretch', gap: 0, padding: '16px 6px', marginBottom: 18, boxShadow: 'none', border: '1px solid var(--hair)' }}>
          {[
            [t('Valore venduto', 'Sold value'), fmtEurNoFree(kpi?.sold_total || 0, lang), 'var(--ink)', t('incassato, ricariche comprese', 'cashed in, top-ups included')],
            [t('Già riscattato', 'Already redeemed'), fmtEurNoFree(kpi?.redeemed_total || 0, lang), 'var(--muted)', t('valore consumato', 'value consumed')],
            [t('Da riscattare', 'Outstanding'), fmtEurNoFree(kpi?.outstanding || 0, lang), 'var(--clay-ink)', t('saldo da onorare', 'balance to honour')],
          ].map(([l, v, c, sub], i) => (
            <div key={i} style={{ flex: 1, padding: '2px 18px', borderLeft: i ? '1px solid var(--hair)' : 'none' }}>
              <div className="t-meta" style={{ marginBottom: 5 }}>{l}</div>
              <div className="t-num" style={{ fontSize: 24, color: c }}>{v}</div>
              <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 2 }}>{sub}</div>
            </div>
          ))}
          <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', alignItems: 'flex-end', gap: 8, padding: '0 14px 0 18px', borderLeft: '1px solid var(--hair)' }}>
            {showUnpaid && (
              <button onClick={() => { setPayF('unpaid'); setOffset(0); }} title={t('Mostra solo le gift card da pagare', 'Show only unpaid gift cards')}
                style={{ fontSize: 11.5, fontWeight: 700, color: 'var(--warn)', background: 'var(--warn-tint)', padding: '3px 10px', borderRadius: 99, whiteSpace: 'nowrap', border: 'none', cursor: 'pointer' }}>
                {unpaidExact === null ? t('da pagare', 'unpaid') : `${unpaidExact} ${t('da pagare', 'unpaid')}`}
              </button>
            )}
            {canCreate && <button className="dk-btn dk-btn--clay" onClick={() => setEdit({})} style={{ whiteSpace: 'nowrap' }}><Icon name="plus" size={17} color="#fff" />{t('Nuova gift card', 'New gift card')}</button>}
          </div>
        </div>
      )}

      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 18 }}>
        <div className="dk-search" style={{ flex: 1, minWidth: 0, width: 'auto' }}>
          <Icon name="search" size={18} color="var(--muted-2)" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={canCreate
            ? t('Cerca per codice, cliente, trattamento o pacchetto…', 'Search by code, client, treatment or package…')
            // codici mascherati (C21): il server non cerca per codice
            : t('Cerca per cliente, trattamento o pacchetto…', 'Search by client, treatment or package…')} />
          {q && <button onClick={() => setQ('')} style={{ cursor: 'pointer', display: 'grid', placeItems: 'center' }}><Icon name="x" size={15} color="var(--muted-2)" /></button>}
        </div>
        <GroupedFilterMenu t={t} groups={[
          { label: t('Tipo', 'Type'), value: kindF, set: setFilter(setKindF), opts: [['all', t('Tutte', 'All')], ['gift', t('Regali', 'Gifts')], ['prepaid', t('Già pagati', 'Prepaid')], ['package', t('Pacchetti', 'Packages')]] },
          { label: t('Stato', 'Status'), value: statusF, set: setFilter(setStatusF), opts: [['all', t('Tutte', 'All')], ['active', t('Attive', 'Active')], ['redeemed', t('Esaurite', 'Redeemed')], ['expired', t('Scadute', 'Expired')], ['cancelled', t('Annullate', 'Cancelled')]] },
          { label: t('Pagamento', 'Payment'), value: payF, set: setFilter(setPayF), opts: [['all', t('Tutti', 'All')], ['paid', t('Pagate', 'Paid')], ['unpaid', t('Da pagare', 'Unpaid')]] },
        ]} />
      </div>

      {loading && !items.length ? (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))', gap: 16 }}>
          {[...Array(4)].map((_, i) => <div key={i} className="skel" style={{ height: 180, borderRadius: 16 }} />)}
        </div>
      ) : items.length ? (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))', gap: 16 }}>
          {items.map((g) => {
            // scaduta si legge scaduta anche se la risposta dice ancora «attiva» (07-07)
            const status = effectiveStatus(g);
            const st = GC_STATUS_META[status] || GC_STATUS_META.active;
            // codice mascherato (chi non ha marketing né cassa, C21): niente QR da usare
            const masked = isMaskedCode(g.code);
            const due = g.payment_status === 'unpaid';
            const value = Number(g.initial_value);
            const balance = Number(g.balance);
            const used = value - balance;
            const methodLabel = PAY_METHOD_LABELS[g.paid_method] ? PAY_METHOD_LABELS[g.paid_method][lang] : g.paid_method;
            // regalo, già pagato dalla cliente, sedute di un pacchetto: le
            // ultime due sono di una cliente sola (chi paga è chi riceve)
            const kind = creditKind(g);
            const sessions = sessionsLabel(g, t, { always: kind === 'package' });
            const cancelled = status === 'cancelled';
            return (
              <div key={g.id} className="dk-card" style={{ padding: 18, opacity: status === 'redeemed' || status === 'expired' || cancelled ? 0.72 : 1, borderLeft: '3px solid ' + (due ? 'var(--warn)' : status === 'active' ? 'var(--clay)' : 'var(--faint)') }}>
                <div style={{ display: 'flex', gap: 14, alignItems: 'flex-start' }}>
                  {masked ? (
                    <div title={t('Codice visibile a chi ha i permessi marketing o vendite', 'Code visible with the marketing or sales permission')}
                      style={{ flexShrink: 0, width: 54, height: 54, padding: 7, border: '1px solid var(--hair)', borderRadius: 10, background: 'var(--surface-2)', display: 'grid', placeItems: 'center', boxSizing: 'content-box' }}>
                      <Icon name="lock" size={20} color="var(--muted-2)" />
                    </div>
                  ) : (
                    <div style={{ flexShrink: 0, padding: 7, border: '1px solid var(--hair)', borderRadius: 10, background: '#fff' }}><QrMini code={g.code} /></div>
                  )}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
                      <span className="t-num" style={{ fontSize: 24, color: 'var(--clay-ink)' }}>{fmtEurNoFree(value, lang)}</span>
                      {used > 0 && status === 'active' && <span className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600 }}>{t('residuo', 'left')} <strong style={{ color: 'var(--ink)' }}>{fmtEurNoFree(balance, lang)}</strong></span>}
                    </div>
                    <span style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11.5, fontWeight: 700, letterSpacing: '0.06em', color: 'var(--muted)', background: 'var(--paper-2)', padding: '2px 8px', borderRadius: 6, display: 'inline-block', marginTop: 5 }}>{g.code}</span>
                    {g.gift_service_name && (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '2px 9px', borderRadius: 99, marginTop: 5, marginLeft: 6 }}>
                        <Icon name={creditIcon(g)} size={12} color="var(--clay-ink)" />{t('Trattamento', 'Treatment')}: {g.gift_service_name}{sessions ? ' · ' + sessions : ''}
                      </span>
                    )}
                    {kind !== 'gift' && (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11, fontWeight: 700, color: 'var(--ink-2)', background: 'var(--surface-2)', padding: '2px 9px', borderRadius: 99, marginTop: 5, marginLeft: 6 }}>
                        {!g.gift_service_name && <Icon name={creditIcon(g)} size={12} color="var(--ink-2)" />}{creditOrigin(g, t)}
                      </span>
                    )}
                    {kind === 'gift' ? (
                      <div className="t-sm" style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 9, color: 'var(--ink-2)', flexWrap: 'wrap' }}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                          <Icon name="user" size={13} color="var(--muted-2)" />
                          <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('da', 'from')}</span> <strong>{g.buyer_name || '—'}</strong>
                        </span>
                        <Icon name="chevR" size={12} color="var(--muted-2)" />
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                          <Icon name="gift" size={13} color="var(--muted-2)" />
                          <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('a', 'to')}</span> <strong>{g.recipient_name || '—'}</strong>
                        </span>
                      </div>
                    ) : (
                      <div className="t-sm" style={{ display: 'flex', alignItems: 'center', gap: 5, marginTop: 9, color: 'var(--ink-2)' }}>
                        <Icon name="user" size={13} color="var(--muted-2)" />
                        <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('cliente', 'client')}</span> <strong>{g.recipient_name || g.buyer_name || '—'}</strong>
                      </div>
                    )}
                  </div>
                  <span style={{ flexShrink: 0, fontSize: 11, fontWeight: 700, padding: '4px 10px', borderRadius: 99, background: st.bg, color: st.color }}>{st[lang]}</span>
                </div>

                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 14 }}>
                  {due ? (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, fontWeight: 700, color: 'var(--warn)', background: 'var(--warn-tint)', padding: '5px 11px', borderRadius: 99 }}>
                      <Icon name="clock" size={13} color="var(--warn)" />{t('Da pagare', 'Payment due')}
                    </span>
                  ) : (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, fontWeight: 700, color: 'var(--ok)', background: 'var(--ok-tint)', padding: '5px 11px', borderRadius: 99, whiteSpace: 'nowrap' }}>
                      <Icon name="check" size={13} color="var(--ok)" stroke={2.4} />{t('Pagata', 'Paid')}{g.paid_at ? ' · ' + dateLabel(g.paid_at, lang) : ''}{methodLabel ? ' · ' + methodLabel : ''}
                    </span>
                  )}
                  {/* la consegna è di un regalo: già pagato e pacchetto restano alla cliente */}
                  {kind !== 'gift' ? null : g.delivery_date ? (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, fontWeight: 600, color: 'var(--ink-2)', background: 'var(--surface-2)', padding: '5px 11px', borderRadius: 99 }}>
                      <Icon name="send" size={13} color="var(--muted)" />{t('Consegna', 'Delivery')} · {dateLabel(g.delivery_date, lang)}
                    </span>
                  ) : (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, fontWeight: 600, color: 'var(--ink-2)', background: 'var(--surface-2)', padding: '5px 11px', borderRadius: 99 }}>
                      <Icon name="barcode" size={13} color="var(--muted)" />{t('Consegna a mano', 'Hand delivery')}
                    </span>
                  )}
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--hair)', position: 'relative' }}>
                  <span className="t-sm" style={{ color: 'var(--muted)', display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                    <Icon name="calendar" size={13} color="var(--muted-2)" />
                    {cancelled
                      ? t('Annullata', 'Cancelled') + (g.cancelled_at ? ' · ' + dateLabel(g.cancelled_at, lang) : '') + (g.cancel_reason ? ' · ' + g.cancel_reason : '')
                      : g.expires_at ? t('Scade: ', 'Expires: ') + dateLabel(g.expires_at, lang) : t('Nessuna scadenza', 'No expiry')}
                  </span>
                  {due && canCash && status === 'active' && (
                    <button className="dk-btn dk-btn--ghost" style={{ marginLeft: 'auto', height: 32, fontSize: 12.5 }} onClick={() => setMarkingId(markingId === g.id ? null : g.id)}>
                      <Icon name="check" size={14} />{t('Segna pagata', 'Mark paid')}
                    </button>
                  )}
                  {!cancelled && canCancel(g) && (
                    <button className="dk-btn dk-btn--ghost" style={{ marginLeft: due && canCash && status === 'active' ? 0 : 'auto', height: 32, fontSize: 12.5, color: 'var(--danger)' }}
                      onClick={() => { setCancelReason(''); setCancelling(g); }}>
                      <Icon name="x" size={14} color="var(--danger)" />{t('Annulla', 'Cancel')}
                    </button>
                  )}
                  {markingId === g.id && (
                    <React.Fragment>
                      <div onClick={() => setMarkingId(null)} style={{ position: 'fixed', inset: 0, zIndex: 60 }} />
                      <div className="dk-card" style={{ position: 'absolute', bottom: 'calc(100% + 6px)', right: 0, padding: 6, zIndex: 61, boxShadow: 'var(--sh-pop)', width: 170 }}>
                        <div className="t-meta" style={{ padding: '6px 10px 6px' }}>{t('Metodo', 'Method')}</div>
                        {Object.entries(PAY_METHOD_LABELS).map(([k, l]) => (
                          <button key={k} className="dk-row" onClick={() => markPaid(g, k)} style={{ display: 'block', width: '100%', padding: '8px 10px', borderRadius: 9, textAlign: 'left', fontWeight: 600, fontSize: 13.5 }}>{l[lang]}</button>
                        ))}
                      </div>
                    </React.Fragment>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <EmptyState icon="gift" title={t('Nessuna gift card', 'No gift cards')} sub={t('Vendi la prima gift card.', 'Sell your first gift card.')}
          action={canCreate ? t('Nuova gift card', 'New gift card') : null} onAction={() => setEdit({})} />
      )}

      <Pager count={total} limit={LIMIT} offset={offset} setOffset={setOffset} t={t} />

      {cancelling && (
        <ConfirmModal t={t}
          title={t('Annullare la gift card?', 'Cancel this gift card?')}
          sub={`${cancelling.code} · ${fmtEurNoFree(Number(cancelling.balance), lang)}`}
          body={<React.Fragment>
            {t('La carta resta nello storico ma il saldo va a zero e non si potrà più usare né ricaricare. Non rimborsa niente: se è stata pagata, il titolare annulla l’incasso da Punto Vendita, «Storico».', 'The card stays in the history but its balance goes to zero and it can no longer be used or topped up. Nothing is refunded: if it was paid, the owner voids the sale from Point of Sale, “History”.')}
            <input className="dk-input" value={cancelReason} maxLength={255} onChange={(e) => setCancelReason(e.target.value)}
              placeholder={t('Motivo (es. intestata alla cliente sbagliata)', 'Reason (e.g. issued to the wrong client)')}
              style={{ display: 'block', width: '100%', marginTop: 12, boxSizing: 'border-box' }} />
          </React.Fragment>}
          confirmLabel={t('Annulla gift card', 'Cancel gift card')}
          busy={cancelBusy}
          onConfirm={cancelCard}
          onClose={() => { if (!cancelBusy) setCancelling(null); }} />
      )}

      {edit && (
        <GiftCardModal onClose={() => setEdit(null)} onSaved={handleSaved} t={t} lang={lang} fireToast={fireToast} services={services}
          canCash={canCash} canPayLater={canWrite} cashLocation={cashLocation} />
      )}
    </React.Fragment>
  );
}
