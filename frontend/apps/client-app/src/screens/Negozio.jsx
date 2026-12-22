// Negozio.jsx — la vetrina del negozio online: i prodotti del salone con prezzo
// e disponibilità, «Aggiungi» al carrello e la barra del carrello in fondo.
// Data: GET /api/shop/public/products, o /client/products con la sessione
// aperta (vedi getShopProducts). Si apre solo se il negozio è aperto
// (la voce c'è solo allora); se nel frattempo si è chiuso, lo dice e basta.
import { Icon, fmtEur, mediaUrl, toastApiError } from '@youty/shared';
import { useApp, SALON_SLUG } from '../ctx.jsx';
import { getShopProducts } from '../api/client.js';
import { ClientSubHead } from '../components/ClientSubHead.jsx';
import { DashedEmpty } from '../components/DashedEmpty.jsx';
import { NotLoaded } from '../components/NotLoaded.jsx';
import { StickyCta } from '../components/StickyCta.jsx';
import { useApiData } from '../hooks/useApiData.js';
import { useCart } from '../hooks/useCart.js';
import { addToCart, cartTotals, productText, qtyInCart, shopClosedText } from '../lib/shop.js';

export default function Negozio() {
  const { t, lang, brand, session, setView, fireToast } = useApp();
  const signedIn = !!session;
  const { data: products, error, reload } = useApiData(() => getShopProducts(SALON_SLUG, signedIn), [signedIn], {
    // 401: la sessione era scaduta, api.js l'ha chiusa e la vetrina si rilegge senza.
    onError: (e) => { if (e?.status !== 404 && e?.status !== 401) toastApiError(e, fireToast, t); },
  });
  const [cart, setCart] = useCart();
  const totals = cartTotals(cart, products || [], null, 'pickup');
  const closed = error?.status === 404;

  const add = (p) => {
    const inCart = qtyInCart(cart, p.id);
    if (inCart >= p.max_qty) {
      fireToast({ msg: t(`Disponibili al massimo ${p.max_qty}`, `At most ${p.max_qty} available`), icon: 'info' });
      return;
    }
    setCart((c) => addToCart(c, p.id, 1, p.max_qty));
    fireToast({ msg: t('Aggiunto al carrello', 'Added to cart'), icon: 'check' });
  };

  return (
    <div style={{ paddingBottom: 30, minHeight: '100%', display: 'flex', flexDirection: 'column' }}>
      <ClientSubHead brand={brand} title={t('Negozio', 'Shop')} onBack={() => setView('home')} />
      <div style={{ padding: '4px 22px', flex: 1 }}>
        {session && (
          <button className="press" onClick={() => setView('ordini')}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginBottom: 14, fontSize: 13.5, fontWeight: 700, color: 'var(--brand-ink)' }}>
            <Icon name="list" size={16} color="var(--brand-ink)" />{t('I miei ordini', 'My orders')}
          </button>
        )}
        {closed ? (
          <DashedEmpty>{shopClosedText(t)}</DashedEmpty>
        ) : !products && (!error || error.status === 401) ? (
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            {[...Array(4)].map((_, i) => <div key={i} className="skel" style={{ height: 230, borderRadius: 'var(--r-md)' }} />)}
          </div>
        ) : !products ? (
          <NotLoaded what={t('i prodotti', 'the products')} onRetry={reload} t={t} />
        ) : products.length === 0 ? (
          <DashedEmpty>{t('Nessun prodotto in vetrina per ora.', 'No products in the shop yet.')}</DashedEmpty>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }} className="stagger">
            {products.map((p) => {
              const { title, description } = productText(p, lang);
              return (
                <div key={p.id} className="card" style={{ padding: 0, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
                  <div style={{ aspectRatio: '1 / 1', background: 'var(--brand-tint)', display: 'grid', placeItems: 'center' }}>
                    {p.image_url
                      ? <img src={mediaUrl(p.image_url)} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                      : <Icon name="tag" size={30} color="var(--brand-ink)" />}
                  </div>
                  <div style={{ padding: '10px 12px 12px', display: 'flex', flexDirection: 'column', gap: 4, flex: 1 }}>
                    {p.brand && <div className="t-meta" style={{ color: 'var(--muted)' }}>{p.brand}</div>}
                    <div style={{ fontWeight: 700, fontSize: 14.5, lineHeight: 1.25 }}>{title}</div>
                    {description && <div className="t-sm" style={{ color: 'var(--muted)', display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{description}</div>}
                    <div style={{ flex: 1 }} />
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6 }}>
                      <div style={{ fontWeight: 800, fontSize: 15.5, flex: 1 }}>{fmtEur(p.price, lang)}</div>
                      {p.in_stock ? (
                        <button className="press" onClick={() => add(p)} aria-label={t('Aggiungi al carrello', 'Add to cart')}
                          style={{ width: 36, height: 36, borderRadius: 12, background: 'var(--brand)', display: 'grid', placeItems: 'center' }}>
                          <Icon name="plus" size={18} color="var(--brand-on)" stroke={2.4} />
                        </button>
                      ) : (
                        <span className="t-sm" style={{ color: 'var(--muted)', fontWeight: 700 }}>{t('Esaurito', 'Sold out')}</span>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
      {totals.count > 0 && (
        <StickyCta>
          <button className="btn btn--brand btn--block press" style={{ height: 54 }} onClick={() => setView('carrello')}>
            <Icon name="wallet" size={18} color="var(--brand-on)" />
            {t(`Carrello · ${totals.count} ${totals.count === 1 ? 'articolo' : 'articoli'} · `, `Cart · ${totals.count} ${totals.count === 1 ? 'item' : 'items'} · `)}
            {fmtEur(totals.subtotalCents / 100, lang)}
          </button>
        </StickyCta>
      )}
    </div>
  );
}
