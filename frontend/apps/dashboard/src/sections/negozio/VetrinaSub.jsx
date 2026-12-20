// VetrinaSub.jsx — i prodotti in vendita online: sono prodotti del Magazzino
// (stessa giacenza; con le giacenze per sede quella della sede da cui vende il
// negozio, la predefinita), con titolo, descrizione, foto e, se serve, un
// prezzo online diverso. Si aggiungono scegliendoli dal magazzino.
import React, { useMemo, useState } from 'react';
import { EmptyState, fmtEur, Icon, mediaUrl, Toggle, toastApiError } from '@youty/shared';
import { useDash, useLive } from '../../ctx.jsx';
import { DkConfirm, DkModal } from '../../ui/index.js';
import { useResource } from '../../hooks/useResource.js';
import { productsApi } from '../../api/inventory.js';
import { shopApi } from '../../api/shop.js';
import { listingCandidates, onlinePriceBody } from './lib.js';

export default function VetrinaSub({ liveTick }) {
  const { t, lang, fireToast } = useDash();
  const [tick, setTick] = useState(0);
  const reload = () => setTick((n) => n + 1);
  const [stockTick, setStockTick] = useState(0);
  // La giacenza mostrata è quella del magazzino: una vendita al banco la cambia.
  useLive(/^(product|stock)\./, () => setStockTick((n) => n + 1));
  const { data: listings, setData: setListings } = useResource(() => shopApi.listings(), [tick, liveTick, stockTick], {
    fallback: [],
    onError: (err) => toastApiError(err, fireToast, t),
  });
  const [picking, setPicking] = useState(false);
  const [edit, setEdit] = useState(null);

  const toggle = async (l) => {
    try {
      const updated = await shopApi.updateListing(l.id, { active: !l.active });
      setListings((all) => (all || []).map((x) => (x.id === l.id ? updated : x)));
    } catch (err) { toastApiError(err, fireToast, t); }
  };

  return (
    <React.Fragment>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 18 }}>
        <div className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>
          {t('I prodotti in vetrina sono quelli del Magazzino: la disponibilità online è la giacenza, e un ordine pagato la scarica come una vendita al banco.',
            'Showcase products are Inventory products: online availability is the stock, and a paid order deducts it like a counter sale.')}
        </div>
        <button className="dk-btn dk-btn--clay" style={{ flexShrink: 0 }} onClick={() => setPicking(true)}>
          <Icon name="plus" size={16} color="#fff" />{t('Aggiungi dal magazzino', 'Add from inventory')}
        </button>
      </div>

      <div className="dk-card" style={{ padding: 0, overflow: 'hidden' }}>
        {listings === null ? (
          <div style={{ padding: 18 }}>{[...Array(3)].map((_, i) => <div key={i} className="skel" style={{ height: 52, borderRadius: 10, marginBottom: 8 }} />)}</div>
        ) : listings.length === 0 ? (
          <EmptyState icon="tag" title={t('Vetrina vuota', 'Empty showcase')}
            sub={t('Aggiungi i prodotti del magazzino da vendere online.', 'Add the inventory products to sell online.')} />
        ) : listings.map((l) => {
          const unavailable = !l.product_active || l.usage === 'internal';
          return (
            <div key={l.id} className="dk-row" onClick={() => setEdit(l)}
              style={{ display: 'grid', gridTemplateColumns: '52px 2fr 1fr 1fr 60px', gap: 12, padding: '10px 20px', alignItems: 'center', borderTop: '1px solid var(--hair)', cursor: 'pointer', opacity: l.active && !unavailable ? 1 : 0.6 }}>
              <div style={{ width: 44, height: 44, borderRadius: 10, background: 'var(--surface-2)', overflow: 'hidden', display: 'grid', placeItems: 'center' }}>
                {l.image_url ? <img src={mediaUrl(l.image_url)} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : <Icon name="tag" size={18} color="var(--muted-2)" />}
              </div>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{l.title_it || l.product_name}</div>
                <div className="t-sm" style={{ color: 'var(--muted-2)' }}>
                  {[l.brand, l.sku].filter(Boolean).join(' · ')}
                  {unavailable && <span style={{ color: 'var(--danger)', marginLeft: 6 }}>{t('non vendibile in magazzino', 'not for sale in inventory')}</span>}
                </div>
              </div>
              <div>
                <div className="t-num" style={{ fontWeight: 700 }}>{fmtEur(l.price, lang)}</div>
                {l.online_price != null && <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('in negozio', 'in store')} {fmtEur(l.sale_price, lang)}</div>}
              </div>
              <div className="t-sm" title={t('La merce che vende il negozio online: con le giacenze per sede, quella della sede predefinita', 'The stock the online shop sells: with stock by location, the default location’s')}>{t('Giacenza', 'Stock')} <b>{Number(l.stock_qty)}</b></div>
              <div onClick={(e) => e.stopPropagation()}>
                <Toggle on={l.active} onChange={() => toggle(l)} label={t('In vendita', 'For sale')} />
              </div>
            </div>
          );
        })}
      </div>

      {picking && (
        <PickProduct listings={listings || []} onClose={() => setPicking(false)}
          onAdded={(l) => { setPicking(false); reload(); setEdit(l); }} />
      )}
      {edit && <ListingModal listing={edit} onClose={() => setEdit(null)} onChanged={() => { setEdit(null); reload(); }} />}
    </React.Fragment>
  );
}

/* Scelta del prodotto dal magazzino: attivi, non a uso interno, non già in vetrina. */
function PickProduct({ listings, onClose, onAdded }) {
  const { t, lang, fireToast } = useDash();
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const { data } = useResource(() => productsApi.listAll(), [], {
    fallback: { items: [] },
    onError: (err) => toastApiError(err, fireToast, t),
  });
  const candidates = useMemo(() => listingCandidates(data?.items, listings, q).slice(0, 60), [data, listings, q]);

  const add = async (p) => {
    if (busy) return;
    setBusy(true);
    try {
      const listing = await shopApi.addListing({ product_id: p.id });
      fireToast({ msg: t(`${p.name} in vetrina`, `${p.name} added to the showcase`), icon: 'check' });
      onAdded(listing);
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally { setBusy(false); }
  };

  return (
    <DkModal open onClose={onClose} width={520} title={t('Aggiungi dal magazzino', 'Add from inventory')}
      sub={t('I prodotti a uso interno non si vendono online.', 'In-salon-only products are not sold online.')}>
      <input className="dk-input" autoFocus value={q} onChange={(e) => setQ(e.target.value)}
        placeholder={t('Cerca per nome, marca o SKU', 'Search by name, brand or SKU')} style={{ marginBottom: 12 }} />
      {data === null ? <div className="skel" style={{ height: 120, borderRadius: 12 }} /> : candidates.length === 0 ? (
        <div className="t-sm" style={{ color: 'var(--muted)', padding: 12 }}>{t('Nessun prodotto da aggiungere.', 'No products to add.')}</div>
      ) : (
        <div style={{ maxHeight: 360, overflowY: 'auto' }}>
          {candidates.map((p) => (
            <div key={p.id} className="dk-row" onClick={() => add(p)}
              style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '10px 12px', borderRadius: 10, cursor: busy ? 'wait' : 'pointer' }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 600 }}>{p.name}</div>
                <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{[p.brand, p.sku].filter(Boolean).join(' · ')}</div>
              </div>
              <div className="t-num">{fmtEur(p.sale_price, lang)}</div>
              <div className="t-sm" style={{ color: 'var(--muted)', minWidth: 70, textAlign: 'right' }}>{t('giacenza', 'stock')} {Number(p.stock_qty)}</div>
            </div>
          ))}
        </div>
      )}
    </DkModal>
  );
}

/* Titolo, descrizione, prezzo online e foto di un prodotto in vetrina. */
function ListingModal({ listing, onClose, onChanged }) {
  const { t, lang, fireToast } = useDash();
  const [draft, setDraft] = useState({
    title_it: listing.title_it || '', title_en: listing.title_en || '',
    description_it: listing.description_it || '', description_en: listing.description_en || '',
    online_price: listing.online_price == null ? '' : String(listing.online_price),
  });
  const set = (patch) => setDraft((d) => ({ ...d, ...patch }));
  const [image, setImage] = useState(listing.image_url);
  const [busy, setBusy] = useState(false);
  const [askRemove, setAskRemove] = useState(false);

  const save = async () => {
    if (busy) return;
    const price = onlinePriceBody(draft.online_price);
    if (price === undefined) {
      fireToast({ msg: t('Prezzo online non valido: lascialo vuoto per usare quello del magazzino', 'Invalid online price: leave it empty to use the inventory price'), icon: 'alert' });
      return;
    }
    setBusy(true);
    try {
      await shopApi.updateListing(listing.id, {
        title_it: draft.title_it.trim(), title_en: draft.title_en.trim(),
        description_it: draft.description_it.trim(), description_en: draft.description_en.trim(),
        online_price: price,
      });
      fireToast({ msg: t('Vetrina aggiornata', 'Showcase updated'), icon: 'check' });
      onChanged();
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally { setBusy(false); }
  };

  const upload = async (file) => {
    if (!file || busy) return;
    setBusy(true);
    try {
      const updated = await shopApi.uploadImage(listing.id, file);
      setImage(updated.image_url);
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally { setBusy(false); }
  };

  const dropImage = async () => {
    setBusy(true);
    try { await shopApi.removeImage(listing.id); setImage(null); } catch (err) { toastApiError(err, fireToast, t); } finally { setBusy(false); }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await shopApi.removeListing(listing.id);
      fireToast({ msg: t('Tolto dalla vetrina (resta in magazzino)', 'Removed from showcase (still in inventory)'), icon: 'check' });
      onChanged();
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally { setBusy(false); setAskRemove(false); }
  };

  const field = (label, key, { area = false, max = 160, placeholder = '' } = {}) => (
    <div style={{ marginBottom: 12 }}>
      <div className="t-meta" style={{ marginBottom: 5 }}>{label}</div>
      {area
        ? <textarea className="dk-input" rows={3} maxLength={max} value={draft[key]} onChange={(e) => set({ [key]: e.target.value })} placeholder={placeholder} />
        : <input className="dk-input" maxLength={max} value={draft[key]} onChange={(e) => set({ [key]: e.target.value })} placeholder={placeholder} />}
    </div>
  );

  return (
    <React.Fragment>
      <DkModal open onClose={onClose} width={620} title={listing.title_it || listing.product_name}
        sub={t(`Prodotto del magazzino: ${listing.product_name} · prezzo ${fmtEur(listing.sale_price, lang)}`, `Inventory product: ${listing.product_name} · price ${fmtEur(listing.sale_price, lang)}`)}
        foot={(
          <React.Fragment>
            <button className="dk-btn dk-btn--ghost" style={{ marginRight: 'auto', color: 'var(--danger)' }} onClick={() => setAskRemove(true)}>{t('Togli dalla vetrina', 'Remove from showcase')}</button>
            <button className="dk-btn dk-btn--ghost" onClick={onClose}>{t('Chiudi', 'Close')}</button>
            <button className="dk-btn dk-btn--clay" aria-disabled={busy} onClick={save}><Icon name="check" size={15} color="#fff" />{t('Salva', 'Save')}</button>
          </React.Fragment>
        )}>
        <div style={{ display: 'flex', gap: 16, alignItems: 'center', marginBottom: 16 }}>
          <div style={{ width: 84, height: 84, borderRadius: 14, background: 'var(--surface-2)', overflow: 'hidden', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
            {image ? <img src={mediaUrl(image)} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : <Icon name="camera" size={22} color="var(--muted-2)" />}
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <label className="dk-btn dk-btn--soft" style={{ cursor: 'pointer' }}>
              <Icon name="camera" size={15} />{image ? t('Cambia foto', 'Change photo') : t('Carica foto', 'Upload photo')}
              <input type="file" accept="image/jpeg,image/png,image/webp" style={{ display: 'none' }}
                onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ''; }} />
            </label>
            {image && <button className="dk-btn dk-btn--ghost" onClick={dropImage}>{t('Togli foto', 'Remove photo')}</button>}
          </div>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          {field(t('Titolo (italiano)', 'Title (Italian)'), 'title_it', { placeholder: listing.product_name })}
          {field(t('Titolo (inglese)', 'Title (English)'), 'title_en', { placeholder: listing.product_name })}
        </div>
        {field(t('Descrizione (italiano)', 'Description (Italian)'), 'description_it', { area: true, max: 4000 })}
        {field(t('Descrizione (inglese)', 'Description (English)'), 'description_en', { area: true, max: 4000 })}
        <div style={{ maxWidth: 260 }}>
          {field(t('Prezzo online (vuoto = prezzo del magazzino)', 'Online price (empty = inventory price)'), 'online_price', { max: 12, placeholder: String(listing.sale_price) })}
        </div>
      </DkModal>
      <DkConfirm open={askRemove} busy={busy} onClose={() => setAskRemove(false)} onConfirm={remove}
        title={t('Togli dalla vetrina', 'Remove from showcase')}
        message={t('Il prodotto non sarà più in vendita online.', 'The product will no longer be sold online.')}
        detail={t('Resta in magazzino; gli ordini già fatti non cambiano.', 'It stays in inventory; existing orders do not change.')}
        confirmLabel={t('Togli', 'Remove')} cancelLabel={t('Indietro', 'Back')} />
    </React.Fragment>
  );
}
