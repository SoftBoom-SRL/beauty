// WalletTab.jsx — staff view of the client's wallet: trattamenti già pagati,
// coupons, loyalty points, gift cards. Tutto si filtra lato server per
// `client_id`, anche il conto fedeltà: scorrere le pagine dell'elenco iscritte
// ordinato per punti (a pari merito in ordine non garantito su PostgreSQL)
// poteva non trovarla mai, e la cliente a 9 timbri su 10 risultava «non
// iscritta» (14-06, 07-06).
// I trattamenti che la cliente ha già pagato e deve ancora fare (regali,
// pagamenti in anticipo, sedute dei pacchetti) stanno in cima: è la prima cosa
// da sapere quando chiama o arriva.
import React, { useEffect, useRef, useState } from 'react';
import { cleanAmount, Icon, numberField, ProgressBar, fmtEurNoFree, toastApiError } from '@youty/shared';
import { DkModal } from '../../../ui/index.js';
import { useDash, useLive } from '../../../ctx.jsx';
import { QrGlyph } from '../components.jsx';
import { dateLabel, rewardLabel } from '../helpers.js';
import { couponsApi, giftCardsApi, loyaltyApi } from '../../../api/marketing.js';
import { vipBonusCents } from '../../fedelta/vipBonus.js';
import {
  canTopUpCard, creditIcon, creditKind, creditOrigin, giverName, isOwnCredit, isRewardCard, ownsCredit, sessionsLabel, sessionsLeftText,
  splitClientCredits,
} from '../../fedelta/credits.js';
import { effectiveStatus, loyaltyProgress } from '../../fedelta/meta.js';
import { posLocationParams } from '../../../app/locationAccess.js';
import { centsToApi, payMethods, toCents } from '../../pos/lib.js';
import ReceiptToggle from '../../pos/ReceiptToggle.jsx';
import CardMovements from './CardMovements.jsx';
import ExclusiveCardBox from './ExclusiveCardBox.jsx';

/** Carta a importo intestata alla cliente stessa: il suo credito prepagato («carta VIP»). */
const isCredit = (g) => g.kind === 'prepaid' && g.gift_service_id == null;

/* Caricamento fallito: non è «nessun coupon». Prima un errore di rete si
 * leggeva come elenco vuoto, e alla cliente si diceva che non aveva buoni. */
const FAILED = 'failed';

/** → { points } se la cliente è iscritta, { points: null } se non lo è. */
async function loyaltyPointsOf(programId, clientId) {
  const res = await loyaltyApi.accounts(programId, { client_id: clientId });
  const mine = (res.items || []).find((a) => a.client_id === clientId);
  return { points: mine ? mine.points : null };
}

/** Un trattamento già pagato della cliente: servizio, da dove viene (regalo
 *  da…, pagato in anticipo, pacchetto «…»), scadenza, sedute rimaste su
 *  totali e valore residuo. Esaurito o scaduto: sbiadito, con lo stato. */
function CreditRow({ g, clientId, closed, onOpen, t, lang }) {
  const total = Math.max(1, Number(g.sessions_total) || 1);
  const left = Math.max(0, Number(g.sessions_left ?? total) || 0);
  const status = effectiveStatus(g);
  const expiry = g.expires_at
    ? (status === 'expired' ? t(`Scaduto il ${dateLabel(g.expires_at, lang)}`, `Expired ${dateLabel(g.expires_at, lang)}`)
      : t(`Scade il ${dateLabel(g.expires_at, lang)}`, `Expires ${dateLabel(g.expires_at, lang)}`))
    : t('Nessuna scadenza', 'No expiry');
  return (
    <div className="dk-card dk-row" onClick={() => onOpen(g)} style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '13px 16px', boxShadow: 'none', border: '1px solid var(--hair)', borderLeft: '3px solid ' + (closed ? 'var(--faint)' : 'var(--clay)'), opacity: closed ? 0.62 : 1, cursor: 'pointer' }}>
      <div style={{ width: 40, height: 40, borderRadius: 11, background: closed ? 'var(--paper-2)' : 'var(--clay-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
        <Icon name={creditIcon(g)} size={20} color={closed ? 'var(--muted-2)' : 'var(--clay-ink)'} />
      </div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontWeight: 700, fontSize: 15 }}>{g.gift_service_name || '—'}</span>
          {g.payment_status === 'unpaid' && <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--warn)', background: 'var(--warn-tint)', padding: '2px 8px', borderRadius: 99 }}>{t('Da pagare', 'Unpaid')}</span>}
        </div>
        <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 4, display: 'flex', gap: 14, flexWrap: 'wrap' }}>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <Icon name={creditIcon(g)} size={13} color="var(--muted-2)" />{creditOrigin(g, t, { from: giverName(g, clientId) })}
          </span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <Icon name="calendar" size={13} color="var(--muted-2)" />{expiry}
          </span>
        </div>
      </div>
      <div style={{ textAlign: 'right', flexShrink: 0 }}>
        <div className="t-num" style={{ fontSize: 19, color: closed ? 'var(--muted-2)' : 'var(--clay-ink)' }}>{left}/{total}</div>
        <div className="t-sm" style={{ color: 'var(--muted)', fontSize: 11.5, fontWeight: 600 }}>
          {closed
            ? (status === 'expired' ? t('Scaduto', 'Expired') : t('Esaurito', 'Used up'))
            : [total === 1 ? t('seduta', 'session') : t('sedute', 'sessions'), t('residuo', 'left') + ' ' + fmtEurNoFree(g.balance, lang)].join(' · ')}
        </div>
      </div>
      <Icon name="chevR" size={16} color="var(--faint)" />
    </div>
  );
}

/** «Trattamenti già pagati»: quelli ancora da fare in vista, gli esauriti e
 *  gli scaduti a parte, dietro un clic. */
function PaidTreatments({ open, closed, clientId, onOpen, t, lang }) {
  const [showClosed, setShowClosed] = useState(false);
  return (
    <div style={{ marginBottom: 26, paddingBottom: 20, borderBottom: '1px solid var(--hair)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <Icon name="wallet" size={15} color="var(--clay-ink)" />
        <span className="t-meta">{t('Trattamenti già pagati', 'Prepaid treatments')}</span>
        {open.length > 0 && <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '2px 8px', borderRadius: 99 }}>{open.length} {t('da fare', 'to do')}</span>}
      </div>
      {open.length ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {open.map((g) => <CreditRow key={g.id} g={g} clientId={clientId} onOpen={onOpen} t={t} lang={lang} />)}
        </div>
      ) : (
        <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '2px 2px' }}>{t('Nessun trattamento da fare: quelli pagati sono già stati fatti o sono scaduti.', 'No treatment to do: the paid ones are used up or expired.')}</div>
      )}
      {closed.length > 0 && (
        <button type="button" onClick={() => setShowClosed((v) => !v)} style={{ marginTop: 10, fontSize: 12.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'transparent', border: 'none', cursor: 'pointer', padding: 0, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <Icon name={showClosed ? 'chevU' : 'chevD'} size={13} color="var(--clay-ink)" />
          {showClosed ? t('Nascondi esauriti e scaduti', 'Hide used up and expired') : t(`Esauriti e scaduti (${closed.length})`, `Used up and expired (${closed.length})`)}
        </button>
      )}
      {showClosed && closed.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 10 }}>
          {closed.map((g) => <CreditRow key={g.id} g={g} clientId={clientId} closed onOpen={onOpen} t={t} lang={lang} />)}
        </div>
      )}
    </div>
  );
}

function LoadFailed({ msg, onRetry, t }) {
  return (
    <div className="t-sm" style={{ color: 'var(--danger)', display: 'flex', alignItems: 'center', gap: 8, padding: '6px 2px 2px', fontWeight: 600 }}>
      <Icon name="alert" size={13} color="var(--danger)" />{msg}
      <button type="button" onClick={onRetry} style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'transparent', border: 'none', cursor: 'pointer' }}>{t('Riprova', 'Retry')}</button>
    </div>
  );
}

export default function WalletTab({ c }) {
  const { t, lang, services, fireToast, hasScope, settings, salon, locationId } = useDash();
  // Ricarica della carta a importo («carta VIP»): importo, metodo, scontrino.
  const [topUp, setTopUp] = useState({ amt: '', method: 'card', receipt: true, busy: false });
  const [coupons, setCoupons] = useState(null);   // null = in caricamento · FAILED · []
  const [gifts, setGifts] = useState(null);
  const [loyalty, setLoyalty] = useState(null);   // [{ program, points } | { program, failed }]
  const [giftView, setGiftView] = useState(null);
  const [rev, setRev] = useState(0);
  const retry = () => setRev((n) => n + 1);

  // Saldo gift card riscattata a un'altra cassa, coupon emesso, punti del
  // premio: la scheda aperta si aggiorna da sola (14-20). Le vendite di altre
  // clienti non la riguardano.
  useLive(/^(coupon|giftcard|loyalty|sale)[._]/, (events) => {
    if (events.some((e) => e.payload?.client_id == null || e.payload.client_id === c.id)) retry();
  });

  const shownFor = useRef(null);
  useEffect(() => {
    let dead = false;
    // Scheda nuova: scheletri. Ricarica della stessa: i dati restano a video
    // finché arrivano quelli nuovi, e se la ricarica fallisce restano quelli.
    if (shownFor.current !== c.id) { setCoupons(null); setGifts(null); setLoyalty(null); shownFor.current = c.id; }
    const keepOr = (cur) => (Array.isArray(cur) ? cur : FAILED);

    // filtro lato server: cercare per nome e scremare qui lasciava fuori i
    // coupon oltre il centesimo risultato, e la scheda diceva «nessun coupon»
    couponsApi.list({ client_id: c.id })
      .then((res) => { if (!dead) setCoupons(res.items || []); })
      .catch(() => { if (!dead) setCoupons(keepOr); });

    // filtro lato server: la cliente come acquirente o destinataria
    giftCardsApi.list({ client_id: c.id })
      .then((res) => { if (!dead) setGifts(res.items || []); })
      .catch(() => { if (!dead) setGifts(keepOr); });

    loyaltyApi.list({ active: true })
      .then(async (programs) => {
        const active = (programs || []).filter((p) => p.active);
        const rows = await Promise.all(active.map(async (p) => {
          try { return { program: p, ...(await loyaltyPointsOf(p.id, c.id)) }; }
          catch { return { program: p, failed: true }; }
        }));
        if (!dead) setLoyalty(rows);
      })
      .catch(() => { if (!dead) setLoyalty(keepOr); });

    return () => { dead = true; };
  }, [c.id, rev]);

  const couponValue = (cp) => cp.kind === 'percent' ? `-${Number(cp.value)}%` : '-' + fmtEurNoFree(cp.value, lang);

  const couponList = Array.isArray(coupons) ? coupons : [];
  const available = couponList.filter((x) => x.status === 'active').length;
  const used = couponList.length - available;
  // I trattamenti già pagati della cliente in una sezione loro, in cima; fra
  // le gift card resta il resto (carte a importo, regali comprati per altri).
  const credits = splitClientCredits(Array.isArray(gifts) ? gifts : [], c.id);
  const hasCredits = credits.open.length + credits.closed.length > 0;
  const activeGifts = credits.others.filter((g) => g.status === 'active').length;
  const viewKind = giftView ? creditKind(giftView) : 'gift';
  const viewTreatment = !!giftView && giftView.gift_service_id != null;
  const canTopUp = (g) => hasScope('sales') && canTopUpCard(g, c.id);
  // Modifica manuale del saldo: è della cassa come la ricarica, ma senza incasso.
  const canAdjust = (g) => hasScope('sales') && isOwnCredit(g, c.id);
  const doTopUp = async (g) => {
    const cents = toCents(topUp.amt);
    if (!(cents > 0)) { fireToast({ msg: t('Indica quanto ricaricare', 'Enter the top-up amount'), icon: 'alert' }); return; }
    setTopUp((s) => ({ ...s, busy: true }));
    try {
      const card = await giftCardsApi.topUp(g.id, {
        amount: centsToApi(cents), method: topUp.method, receipt_issued: topUp.receipt, ...posLocationParams(salon, locationId),
      });
      fireToast({ msg: t(`Ricaricata: saldo ${fmtEurNoFree(card.balance, 'it')}`, `Topped up: balance ${fmtEurNoFree(card.balance, 'en')}`), icon: 'check' });
      setGiftView(card);
      setTopUp({ amt: '', method: topUp.method, receipt: true, busy: false });
      retry();
    } catch (err) {
      toastApiError(err, fireToast, t);
      setTopUp((s) => ({ ...s, busy: false }));
    }
  };

  return (
    <div style={{ maxWidth: 660 }}>
      {/* Exclusive Card (fidelity annuale): stato, iscrizione e rinnovo */}
      <ExclusiveCardBox clientId={c.id} />
      {/* —— 0 · TRATTAMENTI GIÀ PAGATI —— la prima cosa da sapere */}
      {hasCredits && (
        <PaidTreatments open={credits.open} closed={credits.closed} clientId={c.id} onOpen={setGiftView} t={t} lang={lang} />
      )}

      {/* —— 1 · COUPON —— */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <Icon name="coupon" size={15} color="var(--clay-ink)" />
        <span className="t-meta">{t('Coupon · sconti', 'Coupons · discounts')}</span>
      </div>
      {coupons == null ? <div className="skel" style={{ height: 70, borderRadius: 12, marginBottom: 16 }} /> : coupons === FAILED ? (
        <LoadFailed t={t} onRetry={retry} msg={t('Coupon non caricati: non è detto che non ce ne siano.', 'Coupons not loaded: there may be some.')} />
      ) : (
        <React.Fragment>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
            <div className="dk-card" style={{ flex: 1, display: 'flex', alignItems: 'center', gap: 12, padding: '14px 16px', boxShadow: 'none', border: '1px solid var(--hair)' }}>
              <div style={{ width: 38, height: 38, borderRadius: 11, background: 'var(--clay-tint)', display: 'grid', placeItems: 'center' }}><Icon name="clock" size={19} color="var(--clay-ink)" /></div>
              <div><div className="t-num" style={{ fontSize: 22, lineHeight: 1 }}>{available}</div><div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>{t('da usare', 'available')}</div></div>
            </div>
            <div className="dk-card" style={{ flex: 1, display: 'flex', alignItems: 'center', gap: 12, padding: '14px 16px', boxShadow: 'none', border: '1px solid var(--hair)' }}>
              <div style={{ width: 38, height: 38, borderRadius: 11, background: 'var(--paper-2)', display: 'grid', placeItems: 'center' }}><Icon name="check" size={19} color="var(--muted)" /></div>
              <div><div className="t-num" style={{ fontSize: 22, lineHeight: 1, color: 'var(--muted)' }}>{used}</div><div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>{t('usati / scaduti', 'used / expired')}</div></div>
            </div>
          </div>
          {coupons.length ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {coupons.map((cp) => {
                const spent = cp.status !== 'active';
                return (
                  <div key={cp.id} className="dk-card" style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '14px 16px 14px 18px', boxShadow: 'none', border: '1px solid var(--hair)', borderLeft: '3px solid ' + (spent ? 'var(--faint)' : 'var(--clay)'), opacity: spent ? 0.62 : 1 }}>
                    <div style={{ width: 40, height: 40, borderRadius: 11, background: spent ? 'var(--paper-2)' : 'var(--clay-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
                      <Icon name="coupon" size={20} color={spent ? 'var(--muted-2)' : 'var(--clay-ink)'} />
                    </div>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span style={{ fontWeight: 700, fontSize: 15 }}>{cp.kind === 'percent' ? t('Sconto percentuale', 'Percentage discount') : t('Sconto a importo', 'Amount discount')}</span>
                        <span style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11.5, fontWeight: 700, letterSpacing: '0.06em', color: 'var(--muted)', background: 'var(--paper-2)', padding: '2px 8px', borderRadius: 6 }}>{cp.code}</span>
                        {cp.origin === 'loyalty' && <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 10.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '2px 8px', borderRadius: 99 }}><Icon name="star" size={11} color="var(--clay-ink)" />{t('Fedeltà · premio punti', 'Loyalty · points reward')}</span>}
                        {cp.origin !== 'loyalty' && cp.origin !== 'manual' && <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 10.5, fontWeight: 700, color: 'var(--ok)', background: 'var(--ok-tint)', padding: '2px 8px', borderRadius: 99 }}><Icon name="bolt" size={11} color="var(--ok)" />{t('Automatico', 'Automatic')}</span>}
                      </div>
                      <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 4, display: 'flex', gap: 14, flexWrap: 'wrap' }}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                          <Icon name="calendar" size={13} color="var(--muted-2)" />
                          {cp.redeemed_at ? t(`Usato il ${dateLabel(cp.redeemed_at, lang)}`, `Used ${dateLabel(cp.redeemed_at, lang)}`)
                            : cp.expires_at ? t(`Scade ${dateLabel(cp.expires_at, lang)}`, `Expires ${dateLabel(cp.expires_at, lang)}`)
                            : t('Nessuna scadenza', 'No expiry')}
                        </span>
                      </div>
                    </div>
                    <div style={{ textAlign: 'right', flexShrink: 0 }}>
                      <div className="t-num" style={{ fontSize: 18, color: spent ? 'var(--muted-2)' : 'var(--clay-ink)' }}>{couponValue(cp)}</div>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11.5, fontWeight: 700, marginTop: 3, color: spent ? 'var(--muted-2)' : 'var(--ok)' }}>
                        <Icon name={spent ? 'check' : 'clock'} size={12} color={spent ? 'var(--muted-2)' : 'var(--ok)'} />
                        {cp.status === 'active' ? t('Da usare', 'Available') : cp.status === 'redeemed' ? t('Usato', 'Used') : t('Scaduto', 'Expired')}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '2px 2px' }}>{t('Nessun coupon per questo cliente. Si assegnano da Promozioni → Coupon.', 'No coupons for this client. Assign them from Promotions → Coupons.')}</div>
          )}
        </React.Fragment>
      )}

      {/* —— 2 · FEDELTÀ —— */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '26px 0 10px', paddingTop: 20, borderTop: '1px solid var(--hair)' }}>
        <Icon name="star" size={15} color="var(--clay-ink)" />
        <span className="t-meta">{t('Fedeltà · raccolta punti', 'Loyalty · points balance')}</span>
      </div>
      {loyalty == null ? <div className="skel" style={{ height: 90, borderRadius: 12 }} /> : loyalty === FAILED ? (
        <LoadFailed t={t} onRetry={retry} msg={t('Programmi fedeltà non caricati.', 'Loyalty programs not loaded.')} />
      ) : loyalty.length ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {loyalty.map(({ program: p, points, failed }) => {
            const val = points != null ? points : 0;
            const { pct: pctDone, reached, left } = loyaltyProgress(val, p.threshold);
            const u = p.type === 'stamps' ? t('timbri', 'stamps') : t('pt', 'pt');
            return (
              <div key={p.id} className="dk-card" style={{ padding: 16, boxShadow: 'none', border: '1px solid var(--hair)' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
                  <div style={{ width: 32, height: 32, borderRadius: 9, background: 'var(--clay-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}><Icon name="star" size={16} color={p.color || 'var(--clay-ink)'} /></div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 700, fontSize: 14 }}>{p.name}</div>
                    <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Premio: ', 'Reward: ')}{rewardLabel(p, services, lang)}</div>
                  </div>
                  <div className="t-num" style={{ fontSize: 16 }}>{failed ? '—' : val}<span style={{ color: 'var(--muted-2)', fontSize: 13 }}>/{p.threshold}</span></div>
                </div>
                <ProgressBar value={pctDone} color={reached ? 'var(--ok)' : (p.color || 'var(--clay)')} />
                {/* «non caricato» non è «non iscritta»: senza questa
                    distinzione una cliente con 9 timbri su 10 risultava fuori
                    dal programma e nessuno le riconosceva il premio */}
                {failed
                  ? <LoadFailed t={t} onRetry={retry} msg={t('Saldo non caricato.', 'Balance not loaded.')} />
                  : points == null
                  ? <div className="t-sm" style={{ marginTop: 8, color: 'var(--muted-2)' }}>{t('Non ancora iscritta al programma', 'Not enrolled yet')}</div>
                  : reached
                    ? <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5, marginTop: 8, fontSize: 12, fontWeight: 700, color: 'var(--ok)' }}><Icon name="check" size={13} color="var(--ok)" stroke={2.4} />{t('Premio raggiunto → il coupon compare qui sopra con origine Fedeltà', 'Reward reached → the coupon appears above with Loyalty origin')}</div>
                    : <div className="t-sm" style={{ marginTop: 8, color: 'var(--muted)' }}>
                        {t(`Mancano ${left} ${u} al premio`, `${left} ${u} to the reward`)}
                        {/* il premio di un conto annullato resta alla cliente (marketing.loyalty.reverse_loyalty) */}
                        {val < 0 && t('. È sotto zero perché le è rimasto il premio di un conto annullato.', '. Below zero because the client kept the reward from a voided sale.')}
                      </div>}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '6px 2px 2px' }}>{t('Nessun programma fedeltà attivo.', 'No active loyalty program.')}</div>
      )}

      {/* —— 3 · GIFT CARD —— */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '26px 0 10px', paddingTop: 20, borderTop: '1px solid var(--hair)' }}>
        <Icon name="gift" size={15} color="var(--clay-ink)" />
        <span className="t-meta">{t('Gift card · buoni regalo', 'Gift cards')}</span>
        {activeGifts > 0 && <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--ok)', background: 'var(--ok-tint)', padding: '2px 8px', borderRadius: 99 }}>{activeGifts} {t('attive', 'active')}</span>}
      </div>
      {gifts == null ? <div className="skel" style={{ height: 76, borderRadius: 12 }} /> : gifts === FAILED ? (
        <LoadFailed t={t} onRetry={retry} msg={t('Gift card non caricate: non è detto che non ce ne siano.', 'Gift cards not loaded: there may be some.')} />
      ) : credits.others.length ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {credits.others.map((g) => {
            const spent = g.status !== 'active';
            const isBuyer = g.buyer_client_id === c.id;
            return (
              <div key={g.id} className="dk-card dk-row" onClick={() => setGiftView(g)} style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '14px 16px', boxShadow: 'none', border: '1px solid var(--hair)', borderLeft: '3px solid ' + (spent ? 'var(--faint)' : 'var(--ok)'), opacity: spent ? 0.62 : 1, cursor: 'pointer' }}>
                <QrGlyph code={g.code} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <span style={{ fontWeight: 700, fontSize: 15 }}>{isCredit(g) ? t('Credito prepagato', 'Prepaid credit') : isBuyer ? t('Acquistata · da regalare', 'Bought · to gift') : t('Ricevuta in regalo', 'Received as a gift')}</span>
                    <span style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11.5, fontWeight: 700, letterSpacing: '0.06em', color: 'var(--muted)', background: 'var(--paper-2)', padding: '2px 8px', borderRadius: 6 }}>{g.code}</span>
                    {g.payment_status === 'unpaid' && <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--warn)', background: 'var(--warn-tint)', padding: '2px 8px', borderRadius: 99 }}>{t('Da pagare', 'Unpaid')}</span>}
                    {/* un trattamento comprato per un'altra persona: quale, e quante sedute */}
                    {g.gift_service_name && <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 10.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '2px 8px', borderRadius: 99 }}><Icon name={creditIcon(g)} size={11} color="var(--clay-ink)" />{[g.gift_service_name, sessionsLabel(g, t)].filter(Boolean).join(' · ')}</span>}
                  </div>
                  <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 4, display: 'flex', gap: 14, flexWrap: 'wrap' }}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                      <Icon name="user" size={13} color="var(--muted-2)" />
                      {isBuyer ? t('Destinataria: ', 'For ') : t('Regalata da ', 'From ')}{(isBuyer ? g.recipient_name : g.buyer_name) || '—'}
                    </span>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                      <Icon name="calendar" size={13} color="var(--muted-2)" />
                      {g.expires_at ? t(`Scade ${dateLabel(g.expires_at, lang)}`, `Expires ${dateLabel(g.expires_at, lang)}`) : t('Nessuna scadenza', 'No expiry')}
                    </span>
                  </div>
                </div>
                <div style={{ textAlign: 'right', flexShrink: 0 }}>
                  <div className="t-num" style={{ fontSize: 19, color: spent ? 'var(--muted-2)' : 'var(--ok)' }}>{fmtEurNoFree(g.balance, lang)}</div>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11.5, fontWeight: 700, marginTop: 3, color: spent ? 'var(--muted-2)' : 'var(--ok)' }}>
                    <Icon name={spent ? 'check' : 'clock'} size={12} color={spent ? 'var(--muted-2)' : 'var(--ok)'} />{spent ? t('Esaurita', 'Spent') : t('Attiva', 'Active')}
                  </span>
                </div>
                <Icon name="chevR" size={16} color="var(--faint)" />
              </div>
            );
          })}
        </div>
      ) : (
        <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '6px 2px 2px' }}>
          {hasCredits
            ? t('Nessun’altra gift card collegata a questo cliente.', 'No other gift cards linked to this client.')
            : t('Nessuna gift card collegata a questo cliente.', 'No gift cards linked to this client.')}
        </div>
      )}

      {giftView && (
        <DkModal open onClose={() => setGiftView(null)} title={viewTreatment && viewKind !== 'gift' ? creditOrigin(giftView, t) : 'Gift card'} sub={giftView.code} width={420}
          foot={<React.Fragment>
            <button className="dk-btn dk-btn--ghost" onClick={() => setGiftView(null)}>{t('Chiudi', 'Close')}</button>
            {giftView.status === 'active' && <button className="dk-btn dk-btn--clay" onClick={() => fireToast({ msg: t('QR pronto per la stampa', 'QR ready to print'), icon: 'check' })}><Icon name="barcode" size={16} color="#fff" />{t('Stampa QR', 'Print QR')}</button>}
          </React.Fragment>}>
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, padding: '6px 0 16px' }}>
            <QrGlyph code={giftView.code} size={160} />
            <span style={{ fontFamily: 'ui-monospace, monospace', fontSize: 13, fontWeight: 700, letterSpacing: '0.08em', color: 'var(--muted)', background: 'var(--paper-2)', padding: '4px 12px', borderRadius: 8 }}>{giftView.code}</span>
            <div className="t-num" style={{ fontSize: 32, color: giftView.status === 'active' ? 'var(--ok)' : 'var(--muted-2)', lineHeight: 1 }}>{fmtEurNoFree(giftView.balance, lang)}</div>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, fontWeight: 700, padding: '4px 12px', borderRadius: 99, color: giftView.status === 'active' ? 'var(--ok)' : 'var(--muted)', background: giftView.status === 'active' ? 'var(--ok-tint)' : 'var(--paper-2)' }}>
              <Icon name={giftView.status === 'active' ? 'clock' : 'check'} size={13} color={giftView.status === 'active' ? 'var(--ok)' : 'var(--muted)'} />
              {giftView.status === 'active' ? t('Attiva · da riscattare', 'Active · to redeem') : effectiveStatus(giftView) === 'expired' ? t('Scaduta', 'Expired') : giftView.status === 'cancelled' ? t('Annullata', 'Cancelled') : t('Esaurita', 'Spent')}
            </span>
          </div>
          <div style={{ borderTop: '1px solid var(--hair)' }}>
            {[
              // un trattamento suo: da dove viene, quale, quante sedute restano
              ...(viewTreatment && ownsCredit(giftView, c.id) ? [
                [t('Tipo', 'Type'), creditOrigin(giftView, t, { from: giverName(giftView, c.id) })],
                [t('Trattamento', 'Treatment'), giftView.gift_service_name || '—'],
                [t('Sedute', 'Sessions'), sessionsLeftText(giftView, t)],
                ...(Number(giftView.sessions_total) > 1 ? [[t('Una seduta', 'One session'), fmtEurNoFree(giftView.session_value, lang)]] : []),
              ] : [
                [t('Tipo', 'Type'), isRewardCard(giftView) ? t('Premio fedeltà', 'Loyalty reward') : isCredit(giftView) ? t('Credito prepagato', 'Prepaid credit') : giftView.buyer_client_id === c.id ? t('Acquistata · da regalare', 'Bought · to gift') : t('Ricevuta in regalo', 'Received as a gift')],
                [giftView.buyer_client_id === c.id ? t('Destinataria', 'For') : t('Regalata da', 'From'), (giftView.buyer_client_id === c.id ? giftView.recipient_name : giftView.buyer_name) || '—'],
                ...(viewTreatment ? [[t('Trattamento', 'Treatment'), [giftView.gift_service_name, sessionsLabel(giftView, t)].filter(Boolean).join(' · ')]] : []),
              ]),
              [t('Valore iniziale', 'Initial value'), fmtEurNoFree(giftView.initial_value, lang)],
              [t('Saldo', 'Balance'), fmtEurNoFree(giftView.balance, lang)],
              [t('Pagamento', 'Payment'), giftView.payment_status === 'unpaid' ? t('Da pagare', 'Unpaid') : t('Pagata', 'Paid')],
              [t('Scadenza', 'Expiry'), giftView.expires_at ? dateLabel(giftView.expires_at, lang) : t('Nessuna', 'None')],
            ].map(([l, v], i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '11px 2px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                <span className="t-sm" style={{ color: 'var(--muted)', width: 110, flexShrink: 0 }}>{l}</span>
                <span style={{ fontWeight: 700, fontSize: 14, flex: 1, textAlign: 'right' }}>{v}</span>
              </div>
            ))}
          </div>
          {canTopUp(giftView) && (
            <div data-top-up style={{ borderTop: '1px solid var(--hair)', paddingTop: 14, marginTop: 4 }}>
              <div className="t-meta" style={{ marginBottom: 8 }}>{t('Ricarica', 'Top up')}</div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, border: '1px solid var(--hair)', borderRadius: 9, padding: '7px 9px', background: 'var(--surface)' }}>
                  <span style={{ color: 'var(--muted-2)', fontWeight: 700 }}>€</span>
                  <input type="text" inputMode="decimal" value={topUp.amt} placeholder={numberField('0.00', lang)} aria-label={t('Importo della ricarica', 'Top-up amount')}
                    onChange={(e) => setTopUp((s) => ({ ...s, amt: cleanAmount(e.target.value, lang) }))}
                    style={{ border: 'none', outline: 'none', background: 'transparent', fontFamily: 'ui-monospace, monospace', fontWeight: 700, fontSize: 13.5, width: 70 }} />
                </div>
                {payMethods(t).filter(([k]) => k !== 'gift_card').map(([k, l]) => (
                  <button key={k} type="button" className="dk-pill" aria-pressed={topUp.method === k} onClick={() => setTopUp((s) => ({ ...s, method: k }))}
                    style={{ padding: '6px 11px', fontSize: 12.5, fontWeight: 700, background: topUp.method === k ? 'var(--info)' : undefined, borderColor: topUp.method === k ? 'var(--info)' : undefined, color: topUp.method === k ? '#fff' : undefined }}>{l}</button>
                ))}
              </div>
              {/* il bonus della carta VIP (Impostazioni), detto prima di ricaricare */}
              {vipBonusCents(settings?.gift_card_bonus_rules, topUp.amt) > 0 && (
                <div data-vip-bonus="" className="t-sm" style={{ marginTop: 8, color: 'var(--ok)', fontWeight: 700 }}>
                  {t(`+ bonus ${fmtEurNoFree(vipBonusCents(settings.gift_card_bonus_rules, topUp.amt) / 100, 'it')} di credito (in cassa solo il pagato)`, `+ ${fmtEurNoFree(vipBonusCents(settings.gift_card_bonus_rules, topUp.amt) / 100, 'en')} bonus credit (only what is paid goes in the register)`)}
                </div>
              )}
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 10 }}>
                <div style={{ flex: 1 }}><ReceiptToggle value={topUp.receipt} onChange={(receipt) => setTopUp((s) => ({ ...s, receipt }))} t={t} /></div>
                <button className="dk-btn dk-btn--clay" disabled={topUp.busy} onClick={() => doTopUp(giftView)}>
                  <Icon name="plus" size={16} color="#fff" />{t('Ricarica', 'Top up')}
                </button>
              </div>
            </div>
          )}
          {giftView.gift_service_id == null && (
            <CardMovements card={giftView} canAdjust={canAdjust(giftView)} t={t} lang={lang} fireToast={fireToast}
              onAdjusted={(card) => { setGiftView(card); retry(); }} />
          )}
        </DkModal>
      )}
    </div>
  );
}
