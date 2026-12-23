// Carrello.jsx — il carrello del negozio e il pagamento: quantità, ritiro in
// salone o spedizione (con l'indirizzo), note, totali in centesimi e «Paga»,
// che crea l'ordine e apre Stripe Checkout. Senza sessione si accede prima
// (e si torna qui). Prezzi e disponibilità veri li decide il server: un 409
// dice cosa è cambiato e il carrello si rilegge.
import React from 'react';
import { Icon, apiErrorText, fmtEur, toastApiError } from '@youty/shared';
import { useApp, SALON_SLUG } from '../ctx.jsx';
import { getShopProducts, shopCheckout } from '../api/client.js';
import { ClientSubHead } from '../components/ClientSubHead.jsx';
import { DashedEmpty } from '../components/DashedEmpty.jsx';
import { NotLoaded } from '../components/NotLoaded.jsx';
import { StickyCta } from '../components/StickyCta.jsx';
import { useApiData } from '../hooks/useApiData.js';
import { useCart } from '../hooks/useCart.js';
import { useShop } from '../hooks/useShop.js';
import { sessionName } from '../lib/client.js';
import {
  cartLines, cartTotals, checkoutBody, defaultFulfilment, fitCart, productText, setLineQty, shippingMissing, shopClosedText,
} from '../lib/shop.js';

const inputCss = {
  width: '100%', boxSizing: 'border-box', padding: '12px 14px', borderRadius: 12, border: '1px solid var(--hair)',
  fontSize: 16, fontFamily: 'var(--sans)', background: 'var(--paper-0)',
};

export default function Carrello() {
  const { t, lang, brand, session, client, setView, fireToast, openAuth } = useApp();
  const shop = useShop();
  const signedIn = !!session;
  const { data: products, error, reload } = useApiData(() => getShopProducts(SALON_SLUG, signedIn), [signedIn], {
    // 401: la sessione era scaduta, api.js l'ha chiusa e la vetrina si rilegge senza.
    onError: (e) => { if (e?.status !== 404 && e?.status !== 401) toastApiError(e, fireToast, t); },
  });
  const [cart, setCart] = useCart();
  const [fulfilment, setFulfilment] = React.useState(null);
  const [shipping, setShipping] = React.useState(() => ({
    name: sessionName(client), address: '', zip: '', city: '', province: '', phone: '',
  }));
  const [notes, setNotes] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  // Con «Indietro» dalla pagina di Stripe il browser può ridare questa com'era
  // quando si è usciti: «Paga» spento, nessuna chiamata in corso che lo riaccenda, e
  // la disponibilità di allora.
  React.useEffect(() => {
    const onShow = (e) => {
      if (!e.persisted) return;
      setBusy(false);
      reload();
    };
    window.addEventListener('pageshow', onShow);
    return () => window.removeEventListener('pageshow', onShow);
  }, [reload]);

  const how = fulfilment || defaultFulfilment(shop);
  const lines = cartLines(cart, products || []);
  const totals = cartTotals(cart, products || [], shop, how);
  const problems = lines.filter((l) => l.missing || l.short);
  const missingFields = shippingMissing(how, shipping);
  const setShip = (patch) => setShipping((s) => ({ ...s, ...patch }));

  const pay = async () => {
    if (busy) return;
    if (!session) {
      openAuth(() => setView('carrello'));
      return;
    }
    if (problems.length) {
      fireToast({ msg: t('Alcuni prodotti non sono più disponibili: sistema il carrello', 'Some items are no longer available: update your cart'), icon: 'alert' });
      return;
    }
    if (missingFields.length) {
      fireToast({ msg: t('Per la spedizione servono nome, indirizzo, CAP e città', 'Shipping needs name, address, ZIP and city'), icon: 'alert' });
      return;
    }
    setBusy(true);
    try {
      const res = await shopCheckout(checkoutBody(cart, { fulfilment: how, shipping, notes }));
      // Il carrello resta finché il pagamento non è confermato: chi torna
      // indietro da Stripe lo ritrova. Lo svuota il ritorno «pagato» (App.jsx).
      window.location.href = res.checkout_url;
    } catch (err) {
      setBusy(false);
      if (err?.status === 409) {
        // Prodotto finito o tolto nel frattempo: il server dice quale.
        fireToast({ msg: apiErrorText(err, t), icon: 'alert' });
        reload();
        return;
      }
      toastApiError(err, fireToast, t);
    }
  };

  const terms = shop ? (lang === 'en' ? shop.terms_en : shop.terms_it) : '';

  return (
    <div style={{ paddingBottom: 10, minHeight: '100%', display: 'flex', flexDirection: 'column' }}>
      <ClientSubHead brand={brand} title={t('Carrello', 'Cart')} onBack={() => setView('negozio')} />
      <div style={{ padding: '4px 22px', flex: 1 }}>
        {cart.lines.length === 0 ? (
          <DashedEmpty>
            {t('Il carrello è vuoto.', 'Your cart is empty.')}{' '}
            <button className="press" onClick={() => setView('negozio')} style={{ fontWeight: 700, color: 'var(--brand-ink)', textDecoration: 'underline' }}>{t('Vai al negozio', 'Go to the shop')}</button>
          </DashedEmpty>
        ) : !products && (!error || error.status === 401) ? (
          <div className="skel" style={{ height: 200, borderRadius: 'var(--r-md)' }} />
        ) : !products && error.status === 404 ? (
          <DashedEmpty>{shopClosedText(t)}</DashedEmpty>
        ) : !products ? (
          <NotLoaded what={t('i prodotti', 'the products')} onRetry={reload} t={t} />
        ) : (
          <React.Fragment>
            <div className="card" style={{ padding: 4, marginBottom: 18, boxShadow: 'none', border: '1px solid var(--hair)' }}>
              {lines.map((l, i) => {
                const { title } = productText(l.product, lang);
                return (
                  <div key={l.listingId} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '12px 12px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontWeight: 700, fontSize: 14.5 }}>{l.missing ? t('Prodotto non più disponibile', 'Product no longer available') : title}</div>
                      {!l.missing && <div className="t-sm" style={{ color: 'var(--muted)' }}>{fmtEur(l.unitCents / 100, lang)}</div>}
                      {l.short && !l.missing && (
                        <div className="t-sm" style={{ color: 'var(--danger, #B4413C)', fontWeight: 600 }}>
                          {l.maxQty > 0 ? t(`Ne restano ${l.maxQty}`, `Only ${l.maxQty} left`) : t('Esaurito', 'Sold out')}
                        </div>
                      )}
                    </div>
                    {!l.missing && (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <button className="press" aria-label={t('Uno in meno', 'One less')} onClick={() => setCart((c) => setLineQty(c, l.listingId, l.qty - 1))}
                          style={{ width: 32, height: 32, borderRadius: 10, border: '1px solid var(--hair)', display: 'grid', placeItems: 'center', fontSize: 18, fontWeight: 700 }}>−</button>
                        <span style={{ minWidth: 22, textAlign: 'center', fontWeight: 700 }}>{l.qty}</span>
                        <button className="press" aria-label={t('Uno in più', 'One more')} disabled={l.qty >= l.maxQty}
                          onClick={() => setCart((c) => setLineQty(c, l.listingId, l.qty + 1, l.maxQty))}
                          style={{ width: 32, height: 32, borderRadius: 10, background: 'var(--brand)', color: 'var(--brand-on)', display: 'grid', placeItems: 'center', fontSize: 18, fontWeight: 700, opacity: l.qty >= l.maxQty ? 0.4 : 1 }}>+</button>
                      </div>
                    )}
                    {l.missing && (
                      <button className="press" onClick={() => setCart((c) => setLineQty(c, l.listingId, 0))} aria-label={t('Togli', 'Remove')}>
                        <Icon name="x" size={18} color="var(--muted)" />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
            {problems.length > 0 && (
              <button className="press" onClick={() => setCart((c) => fitCart(c, products))}
                style={{ marginBottom: 16, fontSize: 13.5, fontWeight: 700, color: 'var(--brand-ink)', textDecoration: 'underline' }}>
                {t('Sistema il carrello con quello che c\'è', 'Update the cart to what is available')}
              </button>
            )}

            {shop && (shop.pickup_enabled && shop.shipping_enabled) && (
              <div style={{ display: 'flex', gap: 8, marginBottom: 14 }}>
                {[['pickup', t('Ritiro in salone', 'Pickup at the salon'), 'mapPin'], ['shipping', t('Spedizione', 'Shipping'), 'send']].map(([k, label, icon]) => {
                  const on = how === k;
                  return (
                    <button key={k} className="press" onClick={() => setFulfilment(k)}
                      style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 7, padding: '12px 10px', borderRadius: 14, fontWeight: 700, fontSize: 14, border: on ? '2px solid var(--brand)' : '1px solid var(--hair)', background: on ? 'var(--brand-tint)' : 'transparent', color: on ? 'var(--brand-ink)' : 'var(--ink-2)' }}>
                      {on ? <Icon name="check" size={16} color="var(--brand-ink)" stroke={2.4} /> : <Icon name={icon} size={16} />}{label}
                    </button>
                  );
                })}
              </div>
            )}
            {how === 'pickup' && shop?.pickup_address && (
              <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 14 }}>
                <Icon name="mapPin" size={14} /> {t('Ritiri in salone:', 'Pick up at:')} {shop.pickup_address}
              </div>
            )}
            {how === 'shipping' && (
              <div style={{ display: 'grid', gap: 10, marginBottom: 14 }}>
                <input style={inputCss} value={shipping.name} maxLength={160} onChange={(e) => setShip({ name: e.target.value })} placeholder={t('Nome e cognome', 'Full name')} autoComplete="name" />
                <input style={inputCss} value={shipping.address} maxLength={255} onChange={(e) => setShip({ address: e.target.value })} placeholder={t('Indirizzo e civico', 'Street address')} autoComplete="street-address" />
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 2fr', gap: 10 }}>
                  <input style={inputCss} value={shipping.zip} maxLength={20} onChange={(e) => setShip({ zip: e.target.value })} placeholder={t('CAP', 'ZIP')} autoComplete="postal-code" inputMode="numeric" />
                  <input style={inputCss} value={shipping.city} maxLength={120} onChange={(e) => setShip({ city: e.target.value })} placeholder={t('Città', 'City')} autoComplete="address-level2" />
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 2fr', gap: 10 }}>
                  <input style={inputCss} value={shipping.province} maxLength={60} onChange={(e) => setShip({ province: e.target.value })} placeholder={t('Provincia', 'Province')} autoComplete="address-level1" />
                  <input style={inputCss} value={shipping.phone} maxLength={40} onChange={(e) => setShip({ phone: e.target.value })} placeholder={t('Telefono per il corriere', 'Phone for the courier')} autoComplete="tel" inputMode="tel" />
                </div>
              </div>
            )}
            <textarea style={{ ...inputCss, minHeight: 70, marginBottom: 16 }} value={notes} maxLength={500}
              onChange={(e) => setNotes(e.target.value)} placeholder={t('Note per il salone (facoltative)', 'Notes for the salon (optional)')} />

            <div className="card" style={{ padding: 16, marginBottom: 12, boxShadow: 'none', border: '1px solid var(--hair)' }}>
              <Row label={t('Prodotti', 'Products')} value={fmtEur(totals.subtotalCents / 100, lang)} />
              {how === 'shipping' && <Row label={t('Spedizione', 'Shipping')} value={totals.shippingCents ? fmtEur(totals.shippingCents / 100, lang) : t('Gratuita', 'Free')} />}
              <Row label={t('Totale', 'Total')} value={fmtEur(totals.totalCents / 100, lang)} strong />
            </div>
            {terms && <div className="t-sm" style={{ color: 'var(--muted)', whiteSpace: 'pre-line', marginBottom: 8 }}>{terms}</div>}
            <div className="t-sm" style={{ color: 'var(--muted-2)' }}>
              <Icon name="lock" size={12} /> {t('Paghi con carta su Stripe: il salone non vede i dati della carta.', 'You pay by card on Stripe: the salon never sees your card details.')}
            </div>
          </React.Fragment>
        )}
      </div>
      {cart.lines.length > 0 && products && (
        <StickyCta>
          <button className="btn btn--brand btn--block press" style={{ height: 54, opacity: busy ? 0.7 : 1 }} aria-disabled={busy || totals.count === 0} onClick={pay}>
            <Icon name="lock" size={17} color="var(--brand-on)" />
            {session ? t('Paga', 'Pay') + ' ' + fmtEur(totals.totalCents / 100, lang) : t('Accedi per pagare', 'Sign in to pay')}
          </button>
        </StickyCta>
      )}
    </div>
  );
}

function Row({ label, value, strong }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', padding: '4px 0', fontWeight: strong ? 800 : 500, fontSize: strong ? 16 : 14 }}>
      <span>{label}</span><span>{value}</span>
    </div>
  );
}
