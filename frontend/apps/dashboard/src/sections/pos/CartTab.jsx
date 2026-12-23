// CartTab — "Prodotti": quick counter sale (walk-in POS), not tied to an appointment.
// Products from GET /api/inventory/products (retail = sale_price), submit → POST /api/sales/pos.
// Al banco si vendono anche trattamenti senza appuntamento (ServiceBuilder),
// pacchetti e trattamenti già pagati (sedute della
// cliente scelta), si lascia da saldare una parte del conto (con la cliente) e
// si saldano i conti che la cliente ha lasciato aperti (DuesBanner).
import { useEffect, useMemo, useRef, useState } from 'react';
import { Avatar, Icon, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import ClientPicker from './ClientPicker.jsx';
import PaymentsPanel from './PaymentsPanel.jsx';
import ReceiptToggle from './ReceiptToggle.jsx';
import CouponField from './CouponField.jsx';
import ConfirmPaymentModal from './ConfirmPaymentModal.jsx';
import DuesBanner from './DuesBanner.jsx';
import SaleDone from './cart/SaleDone.jsx';
import ProductGrid from './cart/ProductGrid.jsx';
import GiftCardBuilder from './cart/GiftCardBuilder.jsx';
import CreditBuilder from './cart/CreditBuilder.jsx';
import ServiceBuilder from './cart/ServiceBuilder.jsx';
import CartLine from './cart/CartLine.jsx';
import SaleDiscount from './cart/SaleDiscount.jsx';
import { useCoupon, useCouponRoom } from './useCoupon.js';
import usePackages from './usePackages.js';
import useClientCredit from './useClientCredit.js';
import useExclusiveDiscount from './useExclusiveDiscount.js';
import {
  applyExclusiveDiscount, counterDiscountPct, counterGiftLine, counterPackageLine, counterPrepaidLine, counterProductLine, counterServiceLine, linesAtLocation,
  needsClient, toApiLine,
} from './lines.js';
import useProductCatalog from './useProductCatalog.js';
import { saleStock, saleStockLocation } from './stock.js';
import { salesApi } from '../../api/sales.js';
import { productsApi } from '../../api/inventory.js';
import { useResource } from '../../hooks/useResource.js';
import { locationName, posLocationParams, siteCount } from '../../app/locationAccess.js';
import { servicesForSale } from '../../app/locationPrices.js';
import {
  centsToEur, dueFlags, dueLeftCents, emptyPayments, lineCents, money, opName,
  paymentsError, paymentsLabel, paysWith, resolvePayments, saleTotals, toCents,
} from './lib.js';

export default function CartTab({ onGoHistory }) {
  const { t, lang, operators, services: allServices, serviceCategories, opColors, fireToast, hasScope, salon, locationId, posDraft } = useDash();
  // I prezzi della sede attiva, come la nuova prenotazione (app/locationPrices.js).
  const services = useMemo(
    () => servicesForSale(allServices, siteCount(salon), locationId),
    [allServices, salon, locationId],
  );
  const canSell = hasScope('sales');
  const packages = usePackages(canSell);

  /* ---- products: prima pagina + ricerca lato server oltre la pagina ---- */
  const [q, setQ] = useState('');
  const { products, list: prodList, searching, refresh: refreshProducts } = useProductCatalog(q, {
    onError: (err) => toastApiError(err, fireToast, t),
  });
  /* Con le giacenze per sede accese la vendita scarica dalla sua sede: il banco
   * mostra e controlla la giacenza di lì, non il totale del salone (che a Mare
   * diceva «5 pz» con tutta la merce al Centro, e la vendita si fermava solo
   * alla conferma). Spente, o senza risposta, è il banco di sempre. */
  const { data: stockSettings } = useResource(() => productsApi.locationStock(), [], { fallback: null });
  const stockLocationId = saleStockLocation(stockSettings, salon, locationId);
  const stockOf = (p) => saleStock(p, stockLocationId);

  /* ---- cart ----
   * Il conto aperto resta aperto anche se si guarda altro (`posDraft`, ctx.jsx):
   * cinque righe nel carrello, un'occhiata allo «Storico» o all'agenda perché
   * squilla il telefono, e al ritorno non c'era più niente (10-15 della revisione
   * del 22/12/2026). */
  const draft = useRef(posDraft.current || {}).current;   // il conto rimasto aperto, se c'è
  // line: { key, line_type:'product'|'service'|'gift_card'|'package', product_id | service_id, name, unit_price, qty, is_gift, disc, stock, value, recipient_name }
  const [cart, setCart] = useState(draft.cart || []);
  const [globalDisc, setGlobalDisc] = useState(draft.globalDisc || 0);
  const [clientSel, setClientSel] = useState(draft.client || null);
  const credit = useClientCredit(clientSel?.id ?? null, canSell);
  // Exclusive Card della cliente: i prodotti partono col suo sconto. `appliedPct`
  // è quello già nelle righe: tornando su un conto aperto non si rimette, o uno
  // sconto tolto a mano da una riga tornerebbe.
  const exclusivePct = useExclusiveDiscount(clientSel?.id ?? null);
  const [appliedPct, setAppliedPct] = useState(draft.appliedPct || 0);
  useEffect(() => {
    if (exclusivePct == null || exclusivePct === appliedPct) return;
    setAppliedPct(exclusivePct);
    setCart((c) => applyExclusiveDiscount(c, exclusivePct, 'disc'));
  }, [exclusivePct, appliedPct]);
  const [sellerId, setSellerId] = useState(() => draft.sellerId ?? operators[0]?.id ?? null);
  const [pay, setPay] = useState(draft.pay || emptyPayments());
  const [receipt, setReceipt] = useState(draft.receipt ?? true);   // scontrino emesso
  const [cartAt, setCartAt] = useState(draft.cartAt ?? locationId);   // la sede dei prezzi che sono nelle righe
  const [giftAmt, setGiftAmt] = useState('50');
  const [giftName, setGiftName] = useState('');
  const [saving, setSaving] = useState(false);
  const [done, setDone] = useState(null); // SaleDetailOut after a successful sale
  const [confirmOpen, setConfirmOpen] = useState(false); // conferma prima di finalizzare
  /* Buono sconto al banco: stesso campo del check-out (useCoupon). Il
   * server lo rivalida e lo consuma; qui serve a mostrare il dovuto giusto. */
  const cp = useCoupon(t, draft);
  const { coupon, setCoupon, couponCode, setCouponCode, setCouponErr } = cp;

  /* Cambiata sede col conto aperto (da qui o da un'altra schermata): la vendita
   * andrà nella cassa della sede nuova, e i prezzi devono essere i suoi. */
  useEffect(() => {
    if (cartAt === locationId) return;
    setCartAt(locationId);
    if (done || !cart.length || !posLocationParams(salon, locationId).location_id) return;
    setCart((c) => linesAtLocation(c, servicesForSale(allServices, siteCount(salon), cartAt), services));
    const place = locationName(salon, locationId);
    fireToast({ msg: t(`Sede cambiata: il conto aperto ora è di ${place}, con i suoi prezzi`, `Location changed: the open cart is now for ${place}, at its prices`), icon: 'alert' });
  }, [cartAt, locationId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    posDraft.current = done ? null
      : { cart, globalDisc, client: clientSel, appliedPct, sellerId, pay, receipt, cartAt, coupon, couponCode };
  });

  const addProduct = (p) => {
    setCart((c) => {
      const existing = c.find((l) => l.line_type === 'product' && l.product_id === p.id);
      const stock = stockOf(p).qty;
      if (existing) {
        if (stock != null && existing.qty >= stock) {
          fireToast({ msg: t('Giacenza insufficiente', 'Not enough stock'), icon: 'alert' });
          return c;
        }
        return c.map((l) => (l === existing ? { ...l, qty: l.qty + 1 } : l));
      }
      if (stock != null && stock < 1) {
        fireToast({ msg: t('Giacenza insufficiente', 'Not enough stock'), icon: 'alert' });
        return c;
      }
      return [...c, ...applyExclusiveDiscount([counterProductLine('p' + p.id + '_' + Date.now(), p, stock)], exclusivePct ?? appliedPct, 'disc')];
    });
  };
  const addGiftCard = () => {
    const v = centsToEur(toCents(giftAmt));
    if (!(v > 0)) return;
    setCart((c) => [...c, counterGiftLine('g' + Date.now(), v, giftName, lang)]);
    setGiftName('');
  };
  const addService = (svc) => setCart((c) => [...c, counterServiceLine('s' + svc.id + '_' + Date.now(), svc, lang)]);
  const addPackage = (pkg) => setCart((c) => [...c, counterPackageLine('k' + pkg.id + '_' + Date.now(), pkg, lang)]);
  const addPrepaid = (service, sessions, amt) => {
    const v = centsToEur(toCents(amt));
    if (!(v > 0)) return;
    setCart((c) => [...c, counterPrepaidLine('q' + service.id + '_' + Date.now(), service, sessions, v, lang)]);
  };
  const patchLine = (key, patch) => setCart((c) => c.map((l) => (l.key === key ? { ...l, ...patch } : l)));
  /* La giacenza di adesso nella sede di adesso: il conto resta aperto anche
   * cambiando schermata e sede. Per un prodotto fuori dalla prima pagina del
   * catalogo vale quella di quando è entrato nel conto. */
  const stockLeft = (l) => {
    const p = (products || []).find((x) => x.id === l.product_id);
    return p ? stockOf(p).qty : l.stock;
  };
  const stepQty = (l, d) => {
    const next = l.qty + d;
    if (next < 1) return;
    const stock = stockLeft(l);
    if (d > 0 && stock != null && next > stock) {
      fireToast({ msg: t('Giacenza insufficiente', 'Not enough stock'), icon: 'alert' });
      return;
    }
    patchLine(l.key, { qty: next });
  };
  const removeLine = (key) => setCart((c) => c.filter((l) => l.key !== key));

  /* ---- totals (global discount maps to per-line discount_pct for lines without their own) ----
   * In centesimi con gli arrotondamenti del server (money.js): è quello che il
   * server ricalcola, e il pagamento deve coincidere al centesimo. */
  const effDisc = (l) => counterDiscountPct(l, globalDisc);
  // Si spedisce esattamente il prezzo da cui si è calcolato il conto (lines.js).
  const asApiLine = (l) => toApiLine(l, effDisc(l));
  const lineVal = (l) => centsToEur(lineCents({ ...l, discount_pct: effDisc(l) }));
  // Le gift card vendute restano fuori dal buono: scontarne una da 100
  // incassandone 80 significa regalare la differenza (regola del server).
  const totals = saleTotals(cart.map((l) => ({ ...l, discount_pct: effDisc(l) })), coupon);
  const subtotalCents = cart.reduce((s, l) => s + lineCents({ ...l, discount_pct: 0 }), 0);
  const couponBaseCents = totals.couponBaseCents;
  const couponAmt = centsToEur(totals.discountCents);
  const totalCents = totals.totalCents;
  const total = centsToEur(totalCents);
  const discAmt = centsToEur(subtotalCents - totals.grossCents);
  const itemCount = cart.reduce((s, l) => s + (l.qty || 1), 0);
  // Pacchetti e trattamenti già pagati sono sedute della cliente: senza, il
  // server rifiuta la vendita. Si dice prima, sul pulsante.
  const clientErr = needsClient(cart) && !clientSel
    ? t('Scegli la cliente: pacchetti e trattamenti già pagati diventano sedute sue', 'Pick the client: packages and prepaid treatments become her sessions')
    : null;
  const payErr = clientErr || paymentsError(pay, totalCents, t);
  // «Lascia da saldare»: solo con la cliente, che pagherà il resto un altro giorno.
  const leftCents = clientSel ? dueLeftCents(pay, totalCents) : 0;
  const collectCents = totalCents - leftCents;
  const seller = operators.find((o) => o.id === Number(sellerId)) || null;

  /* Il buono applicato va rivisto quando il conto cambia sotto di lui (14-12,
   * vedi useCouponRoom) o quando cambia la cliente (qui sotto). */
  useCouponRoom(cp, couponBaseCents, t);
  const changeClient = (c) => {
    setClientSel(c);
    if (paysWith(pay, credit)) {
      // Toccato «Usa il credito» di Anna e poi corretta la cliente in Bea, il
      // conto di Bea si pagava con la carta VIP di Anna, senza che si vedesse
      // (10-02 della revisione del 22/12/2026).
      setPay(emptyPayments());
      fireToast({ msg: t(`Pagamento tolto dalla carta di ${clientSel.full_name}: scegli di nuovo come si paga`, `Payment removed from ${clientSel.full_name}’s card: pick again how it is paid`), icon: 'alert' });
    } else if (!c) {
      // Senza cliente non si lascia niente da saldare: il conto torna da pagare per intero.
      setPay((p) => ({ ...p, leaveDue: false, payNow: '', writeOff: false }));
    }
    // Un buono intestato vale solo per la sua cliente (come in findCoupon).
    if (coupon?.client_id && coupon.client_id !== (c?.id ?? null)) {
      setCoupon(null);
      setCouponErr(coupon.client_name
        ? t(`Buono tolto: è riservato a ${coupon.client_name}`, `Voucher removed: it is reserved for ${coupon.client_name}`)
        : t('Buono tolto: è riservato a un’altra cliente', 'Voucher removed: it is reserved for another client'));
    }
  };

  const applyCoupon = () => cp.applyCoupon({ baseCents: couponBaseCents, clientId: clientSel?.id ?? null });

  /* ---- submit ---- */
  const complete = async () => {
    if (saving || !cart.length) return;
    if (payErr) { fireToast({ msg: payErr, icon: 'alert' }); return; }
    setSaving(true);
    try {
      const sale = await salesApi.pos({
        client_id: clientSel ? clientSel.id : null,
        blocks: [{ operator_id: seller ? seller.id : null, lines: cart.map(asApiLine) }],
        payments: resolvePayments(pay, totalCents),
        ...(coupon ? { coupon_code: coupon.code } : {}),
        ...dueFlags(pay, leftCents),
        receipt_issued: receipt,
        // con più sedi la vendita resta nella cassa (e nelle analisi) della sede attiva
        ...posLocationParams(salon, locationId),
      });
      posDraft.current = null;   // incassato: non si ritrova aperto, nemmeno se intanto si è cambiata schermata
      setDone(sale);
      refreshProducts();  // le giacenze sono cambiate: il banco deve vederlo subito
      fireToast({ msg: t(`Vendita registrata · ${money(sale.total, lang)}`, `Sale recorded · ${money(sale.total, lang)}`), icon: 'check' });
    } catch (err) {
      setConfirmOpen(false);
      toastApiError(err, fireToast, t);
    } finally {
      setSaving(false);
    }
  };

  const restore = (d) => {
    setCart(d.cart || []); setClientSel(d.client || null); setGlobalDisc(d.globalDisc || 0); setAppliedPct(d.appliedPct || 0);
    setPay(d.pay || emptyPayments()); setReceipt(d.receipt ?? true); setCartAt(d.cartAt ?? locationId);
    setCoupon(d.coupon || null); setCouponCode(d.couponCode || ''); setCouponErr(null);
  };
  const reset = () => {
    restore({});
    setQ(''); setGiftAmt('50'); setGiftName(''); setDone(null); setConfirmOpen(false);
  };
  /* Ora che il conto non se ne va da solo, serve un modo per ricominciare senza
   * togliere le righe una a una. */
  const clear = () => {
    const was = posDraft.current;
    reset();
    fireToast({
      msg: t('Carrello svuotato', 'Cart emptied'), icon: 'check',
      undo: t('Annulla', 'Undo'), undoFn: () => { posDraft.current = was; restore(was); },
    });
  };

  /* ---- completion screen ---- */
  if (done) {
    return <SaleDone done={done} seller={seller} onNew={reset} onGoHistory={onGoHistory} t={t} lang={lang} />;
  }

  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 380px', gap: 22, alignItems: 'start' }}>
      {/* LEFT — catalogue */}
      <div>
        <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 16 }}>
          {t('Vendita rapida da banco, senza appuntamento. Aggiungi prodotti o trattamenti, poi incassa.', 'Quick counter sale, no appointment. Add products or treatments, then take payment.')}
        </div>
        <div className="dk-search" style={{ width: '100%', marginBottom: 16 }}>
          <Icon name="search" size={18} color="var(--muted-2)" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t('Cerca per nome o codice a barre…', 'Search by name or barcode…')} />
          {q && <button aria-label={t('Cancella la ricerca', 'Clear the search')} onClick={() => setQ('')} style={{ cursor: 'pointer', display: 'grid', placeItems: 'center' }}><Icon name="x" size={15} color="var(--muted-2)" /></button>}
        </div>

        <ProductGrid products={products} list={prodList} cart={cart} searching={searching} onAdd={addProduct} stockOf={stockOf} t={t} lang={lang} />

        {/* trattamento fatto senza appuntamento */}
        <ServiceBuilder services={services} categories={serviceCategories} onAdd={addService} t={t} lang={lang} />

        {/* gift-card line builder */}
        <GiftCardBuilder amt={giftAmt} setAmt={setGiftAmt} name={giftName} setName={setGiftName} onAdd={addGiftCard} t={t} />

        {/* pacchetti e trattamenti già pagati: sedute della cliente del carrello */}
        <CreditBuilder packages={packages} services={services} hasClient={!!clientSel}
          onAddPackage={addPackage} onAddPrepaid={addPrepaid} t={t} lang={lang} />
      </div>

      {/* RIGHT — cart / checkout */}
      <div className="dk-card" style={{ position: 'sticky', top: 0, display: 'flex', flexDirection: 'column', maxHeight: 'calc(100vh - var(--top-h) - 68px)', overflow: 'hidden' }}>
        <div style={{ padding: '18px 20px 14px', borderBottom: '1px solid var(--hair)', display: 'flex', alignItems: 'center', gap: 9 }}>
          <Icon name="wallet" size={19} color="var(--clay-ink)" />
          <div style={{ fontFamily: 'var(--serif)', fontSize: 18, fontWeight: 500, flex: 1 }}>{t('Carrello', 'Cart')}</div>
          {itemCount > 0 && <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '3px 10px', borderRadius: 99 }}>{itemCount} {t('art.', 'items')}</span>}
          {itemCount > 0 && (
            <button type="button" onClick={clear} style={{ cursor: 'pointer', background: 'transparent', border: 'none', padding: '4px 0', fontSize: 12.5, fontWeight: 700, color: 'var(--muted)' }}>
              {t('Svuota', 'Clear')}
            </button>
          )}
        </div>

        {/* riepilogo totale — in alto */}
        <div style={{ flexShrink: 0, padding: '12px 20px', borderBottom: '1px solid var(--hair)', display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
          {discAmt > 0 || couponAmt > 0 ? (
            <div>
              <span style={{ fontWeight: 700, fontSize: 15 }}>{t('Totale', 'Total')}</span>
              {discAmt > 0 && <div className="t-sm" style={{ color: 'var(--clay-ink)', fontWeight: 600 }}>{t('Sconto', 'Discount')} · −{money(discAmt, lang)}</div>}
              {couponAmt > 0 && <div className="t-sm" style={{ color: 'var(--clay-ink)', fontWeight: 600 }}>{t('Buono', 'Voucher')} {coupon.code} · −{money(couponAmt, lang)}</div>}
            </div>
          ) : <span style={{ fontWeight: 700, fontSize: 15 }}>{t('Totale', 'Total')}</span>}
          <span className="t-num" style={{ fontSize: 24, fontWeight: 800 }}>{money(total, lang)}</span>
        </div>

        <div className="scroll" style={{ flex: 1, overflowY: 'auto', padding: '12px 20px' }}>
          {/* client (optional) */}
          <div className="t-meta" style={{ marginBottom: 7 }}>{t('Cliente (facoltativo)', 'Client (optional)')}</div>
          <div style={{ marginBottom: 16 }}>
            <ClientPicker value={clientSel} onChange={changeClient} t={t} />
            {/* conti che la cliente ha lasciato da saldare: si pagano da qui, a parte */}
            {clientSel && (
              <DuesBanner key={clientSel.id} clientId={clientSel.id} enabled={canSell} salon={salon} cashLocation={posLocationParams(salon, locationId)}
                t={t} lang={lang} fireToast={fireToast} style={{ marginTop: 10 }} />
            )}
          </div>

          {/* line items */}
          {cart.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '36px 12px', color: 'var(--muted-2)' }}>
              <Icon name="box" size={30} color="var(--faint)" />
              <div className="t-sm" style={{ marginTop: 10 }}>{t('Il carrello è vuoto', 'The cart is empty')}</div>
              <div className="t-sm" style={{ marginTop: 2 }}>{t('Aggiungi prodotti o trattamenti', 'Add products or treatments')}</div>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {cart.map((l) => (
                <CartLine key={l.key} l={l} val={lineVal(l)} d={effDisc(l)} onPatch={patchLine} onStep={stepQty} onRemove={removeLine} t={t} lang={lang} />
              ))}
            </div>
          )}

          {/* seller — credit for productivity */}
          <div className="t-meta" style={{ margin: '18px 0 8px' }}>{t('Operatrice · accredito vendita', 'Stylist · sale credit')}</div>
          <select value={sellerId ?? ''} onChange={(e) => setSellerId(Number(e.target.value))}
            style={{ width: '100%', border: '1px solid var(--hair)', borderRadius: 10, outline: 'none', fontSize: 14, fontWeight: 600, padding: '10px 12px', fontFamily: 'var(--sans)', background: 'var(--surface)', cursor: 'pointer', color: 'var(--ink)' }}>
            {operators.map((o) => <option key={o.id} value={o.id}>{opName(o)}</option>)}
          </select>
          {seller && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 9, marginTop: 8 }}>
              <Avatar initials={seller.initials} size={22} color={opColors[seller.id]} />
              <span className="t-sm" style={{ flex: 1, color: 'var(--muted)' }}>{t('Vendita accreditata a', 'Sale credited to')} {opName(seller)}</span>
            </div>
          )}

          {/* sale-level discount */}
          <SaleDiscount value={globalDisc} onChange={setGlobalDisc} t={t} />

          {/* buono sconto — prima del pagamento, così il dovuto è già quello giusto */}
          <CouponField cp={cp} onApply={applyCoupon} discount={couponAmt}
            label={t('Buono sconto (facoltativo)', 'Voucher (optional)')} placeholder={t('Codice del buono', 'Voucher code')}
            style={{ margin: '18px 0 0' }} labelStyle={{ marginBottom: 7 }} t={t} lang={lang} />

          {/* metodo di pagamento — in basso */}
          <div style={{ margin: '18px 0 0' }}>
            <PaymentsPanel value={pay} onChange={setPay} dueCents={totalCents} t={t} lang={lang} compact allowDue={!!clientSel} allowWriteOff cards={credit} />
            <ReceiptToggle value={receipt} onChange={setReceipt} t={t} style={{ marginTop: 12 }} />
          </div>
        </div>

        {/* footer — solo il pulsante (il totale è in alto) */}
        <div style={{ flexShrink: 0, padding: '14px 20px 16px', borderTop: '1px solid var(--hair)', background: 'var(--surface)' }}>
          {canSell && payErr && cart.length > 0 && (
            <div className="t-sm" style={{ color: 'var(--warn)', fontWeight: 600, marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6 }}>
              <Icon name="alert" size={13} color="var(--warn)" />{payErr}
            </div>
          )}
          <button className="dk-btn dk-btn--clay" style={{ width: '100%', height: 50, fontSize: 15, fontWeight: 700 }}
            disabled={!cart.length || saving || !canSell || !!payErr} onClick={() => setConfirmOpen(true)}
            title={!canSell ? t('Permesso "vendite" mancante', 'Missing "sales" permission') : (payErr || undefined)}>
            <Icon name="check" size={19} color="#fff" />{t('Completa vendita', 'Complete sale')} · {money(centsToEur(collectCents), lang)}
          </button>
          <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 9, textAlign: 'center' }}>
            {!canSell ? t('Serve il permesso "vendite" per incassare', 'The "sales" permission is required')
              : leftCents > 0 && pay.writeOff ? t(`Abbuono ${money(centsToEur(leftCents), 'it')} · registrazione non fiscale`, `${money(centsToEur(leftCents), 'en')} written off · non-fiscal record`)
                : leftCents > 0 ? t(`Resta da saldare ${money(centsToEur(leftCents), 'it')} · registrazione non fiscale`, `${money(centsToEur(leftCents), 'en')} left to pay · non-fiscal record`)
                : t('Registrazione non fiscale', 'Non-fiscal record')}
          </div>
        </div>
      </div>

      {/* conferma prima di finalizzare la vendita */}
      <ConfirmPaymentModal open={confirmOpen} saving={saving} onBack={() => setConfirmOpen(false)} onConfirm={complete}
        summary={<>{itemCount} {itemCount === 1 ? t('articolo', 'item') : t('articoli', 'items')} · {money(centsToEur(collectCents), lang)}{clientSel ? ' · ' + clientSel.full_name : ''}{seller ? ' · ' + opName(seller) : ''}</>}
        method={paymentsLabel(pay, totalCents, t, lang)}
        note={!(leftCents > 0) ? null
          : pay.writeOff ? t(`Abbuono (non incassato): ${money(centsToEur(leftCents), 'it')}`, `Written off (not cashed): ${money(centsToEur(leftCents), 'en')}`)
            : t(`Resta da saldare: ${money(centsToEur(leftCents), 'it')}`, `Left to pay: ${money(centsToEur(leftCents), 'en')}`)}
        t={t} />
    </div>
  );
}
