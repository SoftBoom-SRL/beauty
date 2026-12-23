// sell/LinePicker.jsx — la ricerca per aggiungere un prodotto o un servizio
// extra al blocco di un'operatrice nel check-out (SellModal).
// Con `categories` i servizi stanno in cartelle, una per categoria, come
// quando si crea un appuntamento: si apre la cartella e si sceglie; scrivendo
// nella ricerca si vede di nuovo l'elenco intero.
import { useState } from 'react';
import { Icon } from '@youty/shared';
import { money, svcLabel } from '../lib.js';
import { serviceFolders } from './folders.js';

/* `type` 'product' | 'service'; `items` = i risultati da mostrare;
 * `products` null = catalogo prodotti ancora in arrivo; `searching` = ricerca
 * lato server in corso; `stockOf(p)` = { qty, state } della giacenza nella
 * sede della visita (`stockPlace`), solo con le giacenze per sede accese
 * (../stock.js): senza, nessuna cifra, come sempre. */
const stockColor = (state) => (state === 'low' ? 'var(--danger)' : state === 'warning' ? 'var(--warn)' : 'var(--muted)');

export default function LinePicker({ type, q, onQ, onClose, items, products, searching, onPick, t, lang, categories = null, stockOf = null, stockPlace = '' }) {
  const [folder, setFolder] = useState(null);
  const folders = type === 'service' && !q ? serviceFolders(items, categories, lang, t) : null;
  const open = folders ? folders.find((f) => f.id === folder) : null;
  const shown = folders ? (open ? open.items : []) : items;
  return (
    <div style={{ position: 'relative', marginTop: 10 }}>
      <div className="dk-search" style={{ width: '100%', height: 36 }}>
        <Icon name="search" size={15} color="var(--muted-2)" />
        <input autoFocus value={q} onChange={(e) => onQ(e.target.value)}
          placeholder={type === 'product' ? t('Cerca un prodotto…', 'Search a product…') : t('Cerca un servizio…', 'Search a service…')} />
        <button aria-label={t('Chiudi', 'Close')} onClick={onClose} style={{ cursor: 'pointer', display: 'grid', placeItems: 'center' }}>
          <Icon name="x" size={14} color="var(--muted-2)" />
        </button>
      </div>
      <div className="dk-card scroll" style={{ position: 'absolute', top: 'calc(100% + 4px)', left: 0, right: 0, zIndex: 20, padding: 6, boxShadow: 'var(--sh-pop)', maxHeight: 280, overflowY: 'auto' }}>
        {type === 'product' && products === null && <div style={{ padding: 6 }}>{[0, 1].map((i) => <div key={i} className="skel" style={{ height: 32, borderRadius: 8, marginBottom: i === 0 ? 6 : 0 }} />)}</div>}
        {folders && !open && folders.map((f) => (
          <button key={f.id} type="button" data-folder={f.id} className="dk-row" onClick={() => setFolder(f.id)}
            style={{ display: 'flex', alignItems: 'center', gap: 10, width: '100%', padding: '8px 10px', borderRadius: 8, textAlign: 'left', cursor: 'pointer' }}>
            <span style={{ width: 9, height: 9, borderRadius: 99, background: f.color || 'var(--clay)', flexShrink: 0 }} />
            <span style={{ flex: 1, fontWeight: 700, fontSize: 13.5, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{f.name}</span>
            <span className="t-sm" style={{ color: 'var(--muted)' }}>{f.items.length}</span>
            <Icon name="chevR" size={13} color="var(--muted-2)" />
          </button>
        ))}
        {open && (
          <button type="button" className="dk-row" onClick={() => setFolder(null)}
            style={{ display: 'flex', alignItems: 'center', gap: 6, width: '100%', padding: '6px 10px', borderRadius: 8, textAlign: 'left', cursor: 'pointer', fontSize: 12.5, color: 'var(--muted)' }}>
            <Icon name="chevL" size={12} color="var(--muted)" />{t('Categorie', 'Categories')} · <b style={{ color: 'var(--ink)' }}>{open.name}</b>
          </button>
        )}
        {shown.map((x) => {
          const st = type === 'product' && stockOf ? stockOf(x) : null;
          return (
            <button key={x.id} className="dk-row" onClick={() => onPick(x)}
              style={{ display: 'flex', alignItems: 'center', gap: 10, width: '100%', padding: '8px 10px', borderRadius: 8, textAlign: 'left', cursor: 'pointer' }}>
              <Icon name={type === 'product' ? 'box' : 'scissors'} size={15} color="var(--muted-2)" />
              <span style={{ flex: 1, fontWeight: 600, fontSize: 13.5, lineHeight: 1.25, minWidth: 0, overflowWrap: 'anywhere' }}>
                {type === 'product' ? x.name : svcLabel(x, lang)}
              </span>
              {st && (
                <span className="t-num" title={t(`Giacenza a ${stockPlace}`, `Stock at ${stockPlace}`)}
                  style={{ fontSize: 11.5, fontWeight: 700, color: stockColor(st.state), flexShrink: 0 }}>
                  {Number(st.qty)} {t('pz', 'pcs')}
                </span>
              )}
              <span className="t-num" style={{ fontSize: 13, color: 'var(--muted)' }}>{money(type === 'product' ? x.sale_price : x.price, lang)}</span>
            </button>
          );
        })}
        {!items.length && (type !== 'product' || products !== null) && (
          <div className="t-sm" style={{ color: 'var(--muted-2)', padding: 12, textAlign: 'center' }}>
            {type === 'product' ? (searching ? t('Ricerca nel catalogo…', 'Searching the catalogue…') : t('Nessun prodotto', 'No products')) : t('Nessun servizio', 'No services')}
          </div>
        )}
      </div>
    </div>
  );
}
