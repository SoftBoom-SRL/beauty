// ProdottiSub.jsx — paginated product table from GET /api/inventory/products.
// Filters (q, category_id, supplier_id, brand, usage, stock_state) are server-side;
// the server already sorts below-threshold products first. Con le giacenze per
// sede accese c'è il selettore della sede (`location_id`: stato scorte e ordine
// guardano quella sede) e la colonna Scorta mostra la sede scelta o, su
// «Totale salone», il totale con la giacenza di ogni sede sotto.
import React, { useMemo, useState } from 'react';
import { EmptyState, fmtEur, Icon, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { GroupedFilterMenu } from '../../ui/index.js';
import { STOCK_META, USAGE_META, eur0, fmtQty, num, unitCost } from './lib.js';
import SearchToolbar from '../../ui/SearchToolbar.jsx';
import { LocationChips, MiniMetric, Pager, SkelRows } from './bits.jsx';
import ProductDrawer from './ProductDrawer.jsx';
import AdjModal from './AdjModal.jsx';
import LowStockBanner from './LowStockBanner.jsx';
import StockAlertsModal from './StockAlertsModal.jsx';
import LocationStockModal from './LocationStockModal.jsx';
import { atLocation, defaultMoveLocation, levelAt, levelsLine, showLocationSwitch } from './locations.js';
import { lowStockList } from './alerts.js';
import RestockModal from './RestockModal.jsx';
import ScaricoManualeModal from './ScaricoManualeModal.jsx';
import { productCategoriesApi, productsApi } from '../../api/inventory.js';
import { shopApi } from '../../api/shop.js';
import { showcaseBadge } from '../negozio/lib.js';
import { useDebounced } from '../../hooks/useDebounced.js';
import { useResource } from '../../hooks/useResource.js';

const PAGE = 30;

export default function ProdottiSub({ cats, suppliers, allProds, prodsPartial, canWrite, refreshShared, liveTick, byLocation, stockSettings, setStockSettings }) {
  const { t, lang, fireToast, session, setSubTab, salon, locations, locationId } = useDash();
  const isOwner = !!session?.is_owner;
  /* giacenze per sede: 'all' = il totale del salone, altrimenti l'id della sede */
  const [locF, setLocF] = useState('all');
  const sedeF = byLocation && locF !== 'all' && locations.some((l) => l.id === locF) ? locF : null;
  const moveLocationId = defaultMoveLocation({ selected: sedeF, activeId: locationId, locations });

  /* ---- server-side filters ---- */
  const [q, setQ] = useState('');
  const qDeb = useDebounced(q, 300);
  const [catF, setCatF] = useState('all');
  const [supF, setSupF] = useState('all');
  const [brandF, setBrandF] = useState('all');
  const [usageF, setUsageF] = useState('all');
  const [stockF, setStockF] = useState('all');
  // 'all' = solo attivi (il valore neutro del menu filtri); 'inactive' = anche i disattivati
  const [activeF, setActiveF] = useState('all');
  const [offset, setOffset] = useState(0);
  const resetPage = (setter) => (v) => { setter(v); setOffset(0); };

  /* ---- paginated list ----
   * `tick` cambia con le azioni di questa postazione, `liveTick` con quelle delle
   * altre (feed live, vedi index.jsx). */
  const [tick, setTick] = useState(0);
  const refresh = () => { setTick((n) => n + 1); refreshShared(); };

  const { data, loading } = useResource(() => productsApi.list({
    q: qDeb || undefined,
    category_id: catF !== 'all' ? catF : undefined,
    supplier_id: supF !== 'all' ? supF : undefined,
    brand: brandF !== 'all' ? brandF : undefined,
    usage: usageF !== 'all' ? usageF : undefined,
    stock_state: stockF !== 'all' ? stockF : undefined,
    include_inactive: activeF === 'inactive' ? true : undefined,
    location_id: sedeF || undefined,
    limit: PAGE, offset,
  }), [qDeb, catF, supF, brandF, usageF, stockF, activeF, sedeF, offset, tick, liveTick], {
    fallback: { items: [], count: 0 },
    onError: (err) => toastApiError(err, fireToast, t),
  }); // data: {items, count}

  /* Il segno «in vetrina online» sui prodotti venduti anche dal negozio. È un
   * di più: se non arriva (negozio mai usato, rete) la tabella resta com'era. */
  const { data: showcase } = useResource(() => shopApi.showcase(), [tick, liveTick], { fallback: null });

  /* ---- header metrics from the shared full snapshot ----
   * Con una sede scelta sono i suoi, come la tabella: «Sottoscorta 3» del salone
   * apriva l'elenco di Mare, che ne aveva sette. */
  const here = useMemo(() => (allProds || []).map((p) => atLocation(p, sedeF)), [allProds, sedeF]);
  const active = useMemo(() => here.filter((p) => p.active), [here]);
  const totalValue = active.reduce((s, p) => s + num(p.stock_qty) * unitCost(p), 0);
  const lowCount = active.filter((p) => p.stock_state === 'low').length;
  const lowList = useMemo(() => lowStockList(here), [here]);
  const brands = useMemo(() => [...new Set(active.map((p) => p.brand).filter(Boolean))].sort(), [active]);

  const clearFilters = () => { setCatF('all'); setSupF('all'); setBrandF('all'); setUsageF('all'); setStockF('all'); setActiveF('all'); setOffset(0); };

  const filterGroups = [
    { label: t('Categoria', 'Category'), value: catF, set: resetPage(setCatF), opts: [['all', t('Tutte', 'All')], ...cats.map((c) => [c.id, c.name])] },
    { label: t('Fornitore', 'Supplier'), value: supF, set: resetPage(setSupF), opts: [['all', t('Tutti', 'All')], ...suppliers.map((s) => [s.id, s.name])] },
    ...(brands.length ? [{ label: t('Brand', 'Brand'), value: brandF, set: resetPage(setBrandF), opts: [['all', t('Tutti', 'All')], ...brands.map((b) => [b, b])] }] : []),
    { label: t("Tipologia d'uso", 'Usage type'), value: usageF, set: resetPage(setUsageF), opts: [['all', t('Tutte', 'All')], ['internal', t('Solo uso interno', 'In-salon only')], ['retail', t('Solo vendita', 'Retail only')], ['mixed', t('Misto', 'Mixed')]] },
    { label: t('Stato scorte', 'Stock status'), value: stockF, set: resetPage(setStockF), opts: [['all', t('Tutti', 'All')], ['low', t('Sotto soglia', 'Below threshold')], ['warning', t('Vicino alla soglia', 'Near threshold')], ['ok', t('Nella norma', 'In stock')]] },
    // I disattivati sparivano dalla tabella e non c'era modo di riaprirli per
    // riattivarli: un prodotto spento per errore andava ricreato (15-05).
    { label: t('Prodotti disattivati', 'Inactive products'), value: activeF, set: resetPage(setActiveF), opts: [['all', t('Nascosti', 'Hidden')], ['inactive', t('Mostra anche i disattivati', 'Show inactive too')]] },
  ];

  /* ---- drawer / modals ---- */
  const [selProd, setSelProd] = useState(null);   // ProductOut | {_new:true}
  const [adj, setAdj] = useState(null);           // { prod, type }
  const [restock, setRestock] = useState(false);
  const [scaricoOpen, setScaricoOpen] = useState(false); // scarico manuale multi-prodotto
  const [alertsOpen, setAlertsOpen] = useState(false);   // avvisi di sotto scorta (titolare)
  const [sediOpen, setSediOpen] = useState(false);       // giacenze per sede (titolare)
  const showSedi = showLocationSwitch({ isOwner, salonLocations: salon?.locations, settings: stockSettings });

  /* #1 — colore della categoria configurabile dalla scheda prodotto (resta un attributo della categoria) */
  const setCatColor = async (catId, color) => {
    const c = (cats || []).find((x) => x.id === catId);
    if (!c) return;
    try {
      await productCategoriesApi.update(catId, { name: c.name, order: c.order, color });
      refreshShared();
    } catch (err) { toastApiError(err, fireToast, t); }
  };

  /* after a movement, refresh the open drawer's product from the API */
  const afterMovement = async () => {
    refresh();
    if (selProd && !selProd._new && adj && adj.prod.id === selProd.id) {
      try { setSelProd(await productsApi.get(selProd.id)); } catch { /* list refresh will catch up */ }
    }
  };

  const items = data?.items || [];

  return (
    <React.Fragment>
      {/* metrics */}
      <div style={{ display: 'flex', gap: 14, marginBottom: 14 }}>
        <MiniMetric label={t('Valore magazzino', 'Stock value') + (sedeF ? ' · ' + locations.find((l) => l.id === sedeF).name : '')} value={eur0(totalValue, lang, fmtEur)} />
        <MiniMetric label={t('Sottoscorta', 'Low stock')} value={lowCount} active={stockF === 'low'} onClick={() => { clearFilters(); setStockF('low'); }} />
        <MiniMetric label={t('Prodotti', 'Products')} value={active.length} onClick={clearFilters} />
      </div>
      {/* le metriche si calcolano sullo snapshot: se il catalogo è più grande
          di quanto si riesca a scaricare, meglio dirlo che mostrare cifre
          sottostimate accanto a una tabella che conta tutto */}
      {prodsPartial && (
        <div className="t-sm" style={{ display: 'flex', alignItems: 'center', gap: 7, color: 'var(--warn)', fontWeight: 600, marginBottom: 14 }}>
          <Icon name="alert" size={14} color="var(--warn)" />
          {t('Catalogo molto grande: le cifre qui sopra sono calcolate solo su una parte dei prodotti.', 'Very large catalogue: the figures above cover only part of the products.')}
        </div>
      )}

      {/* sotto scorta: quali, e la strada per vederli o riordinarli */}
      <LowStockBanner low={lowList} t={t} onShow={() => { clearFilters(); setStockF('low'); }} onReorder={() => setSubTab('ordini')} />

      <SearchToolbar q={q} setQ={resetPage(setQ)} placeholder={t('Cerca prodotto, brand o SKU…', 'Search product, brand or SKU…')}
        onAdd={canWrite ? () => setSelProd({ _new: true }) : undefined} addLabel={t('Nuovo prodotto', 'New product')}
        extra={<React.Fragment>
          <GroupedFilterMenu t={t} groups={filterGroups} />
          {canWrite && <button className="dk-btn dk-btn--ghost" onClick={() => setScaricoOpen(true)} style={{ flexShrink: 0 }}><Icon name="arrowDn" size={16} />{t('Scarico manuale', 'Manual issue')}</button>}
          {canWrite && <button className="dk-btn dk-btn--ghost" onClick={() => setRestock(true)} style={{ flexShrink: 0 }}><Icon name="box" size={16} />{t('Carico merce', 'Receive stock')}</button>}
          {/* le due impostazioni del titolare con la sola icona: con le scritte la ricerca si riduceva a mezza parola */}
          {isOwner && <button className="dk-iconbtn" onClick={() => setAlertsOpen(true)} style={{ flexShrink: 0 }} title={t('Avvisi di sotto scorta', 'Low-stock alerts')} aria-label={t('Avvisi di sotto scorta', 'Low-stock alerts')}><Icon name="bell" size={17} /></button>}
          {showSedi && <button className="dk-iconbtn" onClick={() => setSediOpen(true)} style={{ flexShrink: 0 }} title={t('Giacenze per sede', 'Stock by location')} aria-label={t('Giacenze per sede', 'Stock by location')}><Icon name="mapPin" size={17} /></button>}
        </React.Fragment>} />

      {/* giacenze per sede: quale sede guarda la tabella (solo con l'interruttore acceso) */}
      {byLocation && locations.length > 0 && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 14 }}>
          <span className="t-meta">{t('Giacenza', 'Stock')}</span>
          <LocationChips locations={locations} value={sedeF || 'all'} onChange={(v) => { setLocF(v); setOffset(0); }} allLabel={t('Totale salone', 'Salon total')} />
        </div>
      )}

      {/* table */}
      <div className="dk-card" style={{ overflow: 'hidden' }}>
        <div style={{ display: 'grid', gridTemplateColumns: '16px 2.1fr 0.85fr 1fr 0.8fr 118px 40px', gap: 12, padding: '13px 20px', borderBottom: '1px solid var(--hair)', background: 'var(--surface-2)' }}>
          {['', t('Prodotto', 'Product'), t('Uso', 'Usage'), t('Scorta', 'Stock'), t('Valore', 'Value'), t('Movimenta', 'Move'), ''].map((h, i) => <div key={i} className="t-meta">{h}</div>)}
        </div>

        {data === null && loading ? (
          <SkelRows n={6} />
        ) : (
          <React.Fragment>
            <div style={{ opacity: loading ? 0.55 : 1, transition: 'opacity 120ms' }}>
              {items.map((p) => {
                // Con una sede scelta, giacenza, soglia e stato sono quelli della sede.
                const lvl = sedeF ? levelAt(p, sedeF) : null;
                const state = lvl ? lvl.state : p.stock_state;
                const st = STOCK_META[state] || STOCK_META.ok;
                const lowItem = state === 'low';
                const usage = USAGE_META[p.usage];
                const qtyN = lvl ? lvl.qty : num(p.stock_qty);
                const sub = [p.category_name, p.brand, p.sku].filter(Boolean).join(' · ') || p.supplier_name || '';
                return (
                  <div key={p.id} className="dk-row" onClick={() => setSelProd(p)} style={{ display: 'grid', gridTemplateColumns: '16px 2.1fr 0.85fr 1fr 0.8fr 118px 40px', gap: 12, padding: '12px 20px', alignItems: 'center', borderTop: '1px solid var(--hair)', cursor: 'pointer', opacity: p.active === false ? 0.6 : 1 }}>
                    <span title={st[lang]} style={{ width: 9, height: 9, borderRadius: 99, background: st.color }} />
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 600, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {p.name}
                        {p.active === false && <span style={{ marginLeft: 7, fontSize: 10.5, fontWeight: 700, color: 'var(--muted)', background: 'var(--surface-2)', padding: '1px 7px', borderRadius: 99 }}>{t('Disattivato', 'Inactive')}</span>}
                        <ShowcaseBadge badge={showcaseBadge(p.id, showcase, t)} />
                      </div>
                      <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{sub}</div>
                    </div>
                    <div>{usage
                      ? <span style={{ fontSize: 11, fontWeight: 700, color: usage.color, background: usage.tint, padding: '3px 8px', borderRadius: 99, whiteSpace: 'nowrap' }}>{usage[lang]}</span>
                      : <span className="t-sm" style={{ color: 'var(--muted-2)' }}>—</span>}</div>
                    <div style={{ whiteSpace: 'nowrap' }}>
                      <div style={{ fontSize: 13.5, fontWeight: lowItem ? 700 : 600, color: lowItem ? st.color : 'var(--ink)' }}>{fmtQty(qtyN, lang)} <span style={{ fontWeight: 400, color: lowItem ? st.color : 'var(--muted)' }}>{p.package_unit || 'u'}</span></div>
                      <div className="t-sm" style={{ color: 'var(--muted-2)' }}>min {fmtQty(lvl ? lvl.min : p.min_threshold, lang)}</div>
                      {byLocation && !sedeF && locations.length > 0 && (
                        <div className="t-sm" title={t('Giacenza per sede', 'Stock by location')} style={{ color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis' }}>{levelsLine(p, locations, (q) => fmtQty(q, lang))}</div>
                      )}
                    </div>
                    <div className="t-num" style={{ fontSize: 14 }}>{eur0(qtyN * unitCost(p), lang, fmtEur)}</div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 7 }} onClick={(e) => e.stopPropagation()}>
                      <button className="dk-iconbtn" disabled={!canWrite} style={{ width: 30, height: 30, borderRadius: 9, fontSize: 19, fontWeight: 600, border: '1px solid var(--hair)', opacity: canWrite ? 1 : 0.4 }} onClick={() => setAdj({ prod: p, type: 'scarico' })} title={t('Scarico', 'Issue')}>−</button>
                      <span className="t-num" style={{ fontSize: 14.5, minWidth: 24, textAlign: 'center' }}>{fmtQty(qtyN, lang)}</span>
                      <button className="dk-iconbtn" disabled={!canWrite} style={{ width: 30, height: 30, borderRadius: 9, fontSize: 19, fontWeight: 600, border: 'none', background: 'var(--clay)', color: '#fff', opacity: canWrite ? 1 : 0.4 }} onClick={() => setAdj({ prod: p, type: 'carico' })} title={t('Carico', 'Receive')}>+</button>
                    </div>
                    <button className="dk-iconbtn" aria-label={t('Modifica', 'Edit')} style={{ width: 32, height: 32, borderRadius: 9 }} onClick={(e) => { e.stopPropagation(); setSelProd(p); }}><Icon name="edit" size={15} /></button>
                  </div>
                );
              })}
            </div>
            {!items.length && <div style={{ padding: '36px 22px' }}><EmptyState icon="search" title={t('Nessun prodotto', 'No products')} sub={t('Prova un altro filtro o termine di ricerca.', 'Try another filter or search term.')} /></div>}
            <Pager count={data?.count || 0} offset={offset} limit={PAGE} onPage={setOffset} t={t} />
          </React.Fragment>
        )}
      </div>

      {/* drawer + modals (rendered after the drawer so they stack on top) */}
      {selProd && (
        <ProductDrawer key={selProd._new ? 'new' : selProd.id} prod={selProd} cats={cats} suppliers={suppliers} canWrite={canWrite} byLocation={byLocation} defaultLocationId={moveLocationId}
          onClose={() => setSelProd(null)} onSaved={refresh} onDeleted={refresh}
          onCreated={(p) => setSelProd(p)}
          onAdj={(p, type) => setAdj({ prod: p, type })} onCatColor={setCatColor} />
      )}
      {adj && <AdjModal prod={adj.prod} type={adj.type} byLocation={byLocation} defaultLocationId={moveLocationId} onClose={() => setAdj(null)} onDone={afterMovement} />}
      {restock && <RestockModal allProds={allProds} suppliers={suppliers} byLocation={byLocation} defaultLocationId={moveLocationId} onClose={() => setRestock(false)} onDone={refresh} />}
      {scaricoOpen && <ScaricoManualeModal products={allProds} byLocation={byLocation} defaultLocationId={moveLocationId} onClose={() => setScaricoOpen(false)} onDone={refresh} />}
      {alertsOpen && <StockAlertsModal onClose={() => setAlertsOpen(false)} fireToast={fireToast} t={t} />}
      {sediOpen && <LocationStockModal settings={stockSettings} salonLocations={salon?.locations} onClose={() => setSediOpen(false)}
        onSaved={(res) => { setStockSettings(res); setLocF('all'); refresh(); }} fireToast={fireToast} t={t} />}
    </React.Fragment>
  );
}

/* «In vetrina online»: il prodotto è in vendita anche nel negozio online. */
function ShowcaseBadge({ badge }) {
  if (!badge) return null;
  return (
    <span title={badge.title} style={{ marginLeft: 7, fontSize: 10.5, fontWeight: 700, padding: '1px 7px', borderRadius: 99,
      color: badge.muted ? 'var(--muted)' : 'var(--clay-ink)', background: badge.muted ? 'var(--surface-2)' : 'var(--clay-tint)' }}>
      {badge.label}
    </span>
  );
}
