// OrdiniSub.jsx — purchase orders: GET /api/inventory/orders, generate drafts from
// below-threshold products, edit draft lines (PUT, qty 0 deletes), send (POST /send),
// receive with per-line quantities (POST /receive → discrepancies).
// Line prices/VAT are not stored on order lines — they are enriched client-side from
// the products snapshot (purchase price net of supplier discount).
import React, { useMemo, useState } from 'react';
import { EmptyState, Icon, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { Pager, SkelRows } from './bits.jsx';
import { ordersApi } from '../../api/inventory.js';
import OrderCard from './OrderCard.jsx';
import { defaultMoveLocation, locationShortages } from './locations.js';
import { fmtQty } from './lib.js';
import { useResource } from '../../hooks/useResource.js';
import { counted } from '../../ui/counted.js';

const PAGE = 20;
const SHOWN_TO_MOVE = 6; // quante scorte da spostare si scrivono per nome

export default function OrdiniSub({ suppliers, allProds, canWrite, refreshShared, liveTick, byLocation }) {
  const { t, lang, fireToast, salon, locations, locationId } = useDash();
  // Giacenze per sede: la consegna propone la sede attiva della postazione.
  const receiveLocationId = defaultMoveLocation({ selected: null, activeId: locationId, locations });

  const [statusF, setStatusF] = useState('all');
  const [offset, setOffset] = useState(0);
  const [tick, setTick] = useState(0);
  const [generating, setGenerating] = useState(false);
  /* Dopo «Genera ordini»: la merce che nel salone basta ma manca in una sede.
   * Il riordino guarda il totale: con 14 gel al Centro e 4 a Nord (minimo 5) qui
   * si leggeva «tutti i prodotti sono sopra soglia» subito dopo l'avviso «Sotto
   * scorta a Nord» (08-05 della revisione del 22/12/2026). */
  const [checked, setChecked] = useState(false);
  const short = useMemo(() => (byLocation ? locationShortages(allProds, locations) : []), [byLocation, allProds, locations]);

  const prodById = useMemo(() => {
    const m = new Map();
    (allProds || []).forEach((p) => m.set(p.id, p));
    return m;
  }, [allProds]);
  const supById = useMemo(() => {
    const m = new Map();
    (suppliers || []).forEach((s) => m.set(s.id, s));
    return m;
  }, [suppliers]);

  const { data, setData, loading } = useResource(
    () => ordersApi.list({ status: statusF !== 'all' ? statusF : undefined, limit: PAGE, offset }),
    [statusF, offset, tick, liveTick],
    { fallback: { items: [], count: 0 }, onError: (err) => toastApiError(err, fireToast, t) },
  ); // data: {items, count}

  const refresh = () => setTick((n) => n + 1);
  const replaceOrder = (order) => setData((d) => (d ? { ...d, items: d.items.map((o) => (o.id === order.id ? order : o)) } : d));

  const generate = async () => {
    if (!canWrite || generating) return;
    setGenerating(true);
    try {
      const orders = await ordersApi.generate();
      setChecked(true);
      if (orders.length) {
        fireToast({ msg: counted(orders.length, t, ["bozza d'ordine generata dai prodotti sotto soglia", 'order draft generated from below-threshold products'], ["bozze d'ordine generate dai prodotti sotto soglia", 'order drafts generated from below-threshold products']), icon: 'check' });
        setStatusF('all'); setOffset(0); refresh();
      } else if ((allProds || []).some((p) => p.active && p.stock_state === 'low')) {
        // il server non riordina due volte: anche qui si leggeva «tutti sopra soglia»
        fireToast({ msg: t('Niente da aggiungere · i prodotti sotto soglia sono già in un ordine aperto', 'Nothing to add · the products below threshold are already in an open order'), icon: 'check' });
      } else if (short.length) {
        fireToast({ msg: t('Nessun riordino necessario · nel totale del salone la merce basta', 'No reorders needed · the salon has enough stock overall'), icon: 'check' });
      } else {
        fireToast({ msg: t('Nessun riordino necessario · tutti i prodotti sono sopra soglia', 'No reorders needed · all products are above threshold'), icon: 'check' });
      }
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally {
      setGenerating(false);
    }
  };

  const chips = [['all', t('Tutti', 'All')], ['draft', t('Bozze', 'Drafts')], ['sent', t('Inviati', 'Sent')], ['partial', t('Parziali', 'Partial')], ['received', t('Ricevuti', 'Received')]];
  const items = data?.items || [];

  return (
    <React.Fragment>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 14, marginBottom: 18 }}>
        <div className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>
          {t("Bozze d'ordine generate automaticamente dai prodotti sotto soglia, raggruppate per fornitore. Regola le quantità, invia con il metodo preferito o scarica il PDF da inoltrare.", 'Purchase-order drafts auto-generated from below-threshold products, grouped by supplier. Adjust quantities, send via the preferred method or download the PDF to forward.')}
        </div>
        {canWrite && <button className="dk-btn dk-btn--clay" onClick={generate} disabled={generating} style={{ flexShrink: 0 }}><Icon name="refresh" size={16} color="#fff" />{t('Genera ordini', 'Generate orders')}</button>}
      </div>

      {checked && short.length > 0 && (
        <div data-to-move style={{ display: 'flex', alignItems: 'flex-start', gap: 9, padding: '12px 16px', background: 'var(--warn-tint)', borderRadius: 12, marginBottom: 18 }}>
          <Icon name="mapPin" size={18} color="var(--warn)" style={{ marginTop: 1 }} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ink-2)' }}>{t('Sotto soglia in una sede, ma nel salone la merce basta: non serve ordinarla, basta spostarla', 'Below threshold in one location, but the salon has enough: no need to order, just move it')}</div>
            <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 3 }}>
              {short.slice(0, SHOWN_TO_MOVE).map((s) => t(`${s.product.name} a ${s.location.name} (${fmtQty(s.qty, lang)}, minimo ${fmtQty(s.min, lang)})`, `${s.product.name} at ${s.location.name} (${fmtQty(s.qty, lang)}, minimum ${fmtQty(s.min, lang)})`)).join(' · ')}
              {short.length > SHOWN_TO_MOVE && ' · ' + (short.length === SHOWN_TO_MOVE + 1 ? t('e un altro', 'and one more') : t(`e altri ${short.length - SHOWN_TO_MOVE}`, `and ${short.length - SHOWN_TO_MOVE} more`))}
            </div>
            <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 3 }}>
              {locations.length > 1
                ? t('Per spostarla: Prodotti, il pulsante «−» del prodotto, causale «Trasferimento ad altra sede».', 'To move it: Products, the “−” button of the product, reason “Transfer to another location”.')
                : t('Chiedi a chi vede le altre sedi di trasferirla.', 'Ask someone who can see the other locations to transfer it.')}
            </div>
          </div>
        </div>
      )}

      <div style={{ display: 'flex', gap: 7, marginBottom: 18, flexWrap: 'wrap' }}>
        {chips.map(([k, l]) => {
          const on = statusF === k;
          return <button key={k} onClick={() => { setStatusF(k); setOffset(0); }} style={{ padding: '7px 14px', borderRadius: 99, fontSize: 13, fontWeight: 600, cursor: 'pointer', border: '1px solid ' + (on ? 'var(--ink)' : 'var(--hair)'), background: on ? 'var(--ink)' : 'var(--surface)', color: on ? '#fff' : 'var(--ink-2)' }}>{l}</button>;
        })}
      </div>

      {data === null && loading ? (
        <SkelRows n={3} height={150} />
      ) : !items.length ? (
        <div className="dk-card" style={{ overflow: 'hidden' }}>
          <div style={{ padding: '40px 22px' }}>
            <EmptyState icon="check" title={statusF === 'all' ? t('Nessun ordine', 'No orders') : t('Nessun ordine in questo stato', 'No orders with this status')}
              sub={t('Genera le bozze dai prodotti sotto soglia.', 'Generate drafts from below-threshold products.')}
              action={canWrite ? t('Genera ordini', 'Generate orders') : undefined} onAction={canWrite ? generate : undefined} />
          </div>
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 18, opacity: loading ? 0.55 : 1, transition: 'opacity 120ms' }}>
          {items.map((o) => (
            <OrderCard key={o.id} order={o} prodById={prodById} supplier={supById.get(o.supplier_id)} salonName={salon?.name}
              canWrite={canWrite} t={t} lang={lang} fireToast={fireToast}
              onChanged={replaceOrder} onStockChanged={refreshShared}
              byLocation={byLocation} locations={locations} defaultLocationId={receiveLocationId} />
          ))}
        </div>
      )}
      {data && <Pager count={data.count} offset={offset} limit={PAGE} onPage={setOffset} t={t} />}
    </React.Fragment>
  );
}

