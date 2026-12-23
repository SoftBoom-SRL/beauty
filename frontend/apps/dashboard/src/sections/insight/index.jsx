// insight/index.jsx — ANALISI DATI section, ported from desktop-insight.jsx
// (DkInsight) and wired to the real /api/insights/* endpoints (titolare o
// permesso «Analisi dati», contratto C11).
//
// Adaptations vs the prototype (see final report):
// - "custom" period dropped — the API only supports month|quarter|year.
// - Scope selector (all clients / by category / single client) dropped — the API
//   has no scope filter on the insights endpoints.
// - AI suggestion cards (INSIGHTS mock) replaced by one static "fase 2" card.
// - Analyst drawer wired to POST /api/insights/ask which 501s until fase 2.
// - Con più sedi: filtro della sede (location_id su ogni chiamata; «Tutte» =
//   i numeri di sempre) e «Confronto sedi» (GET /api/insights/by-location).
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { EmptyState, Icon, fmtDate, fmtEurOrZero, apiErrorText } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { buildAllKpis, loadFavs, saveFavs, comparisonRanges, DEFAULT_FAVS } from './kpiDefs.js';
import KpiBand from './KpiBand.jsx';
import { BarTrend, CategoryBars, OccupancyByWeekday, NewVsReturning, ClientsByCategory } from './Charts.jsx';
import AskYoutyPanel from './AskYoutyPanel.jsx';
import AnalystDrawer from './AnalystDrawer.jsx';
import LocationCompare from './LocationCompare.jsx';
import PaymentMethodsCard from './PaymentMethodsCard.jsx';
import ServicesDoneCard from './ServicesDoneCard.jsx';
import { insightsApi } from '../../api/insights.js';
import { locationParams } from '../../app/locationAccess.js';

const GRANULARITY = { month: 'day', quarter: 'week', year: 'month' };

export default function InsightSection() {
  const { t, lang, hasScope, clientCategories, fireToast, setDrawer, allLocations = [] } = useDash();

  /* Il permesso «Analisi dati» si assegnava dall'editor dei ruoli ma la sezione
   * restava del solo titolare: la Manager a cui era stato dato trovava
   * «Funzione riservata al titolare». Ora vale come sul server (C11); hasScope
   * include già il titolare. */
  if (!hasScope('insights')) return <OwnerLock t={t} />;
  return <InsightOwner t={t} lang={lang} clientCategories={clientCategories} fireToast={fireToast} setDrawer={setDrawer} locations={allLocations} />;
}

/* ---------------- lock state (senza il permesso «Analisi dati») ---------------- */
function OwnerLock({ t }) {
  return (
    <div className="dk-page" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: '60vh' }}>
      <div className="dk-card" style={{ padding: '48px 56px', textAlign: 'center', maxWidth: 440 }}>
        <div style={{ width: 64, height: 64, borderRadius: 20, background: 'var(--clay-tint)', display: 'grid', placeItems: 'center', margin: '0 auto 18px' }}>
          <Icon name="lock" size={28} color="var(--clay-ink)" />
        </div>
        <div className="t-title" style={{ marginBottom: 8 }}>{t('Serve il permesso «Analisi dati»', 'The “Insights” permission is required')}</div>
        <div className="t-body" style={{ color: 'var(--muted)' }}>
          {t('L’analisi dati del salone è visibile al titolare e a chi ha il permesso «Analisi dati». Chiedi al titolare se ti serve.', 'Salon analytics are visible to the owner and to whoever holds the “Insights” permission. Ask the owner if you need it.')}
        </div>
      </div>
    </div>
  );
}

/* ---------------- owner view ---------------- */
function InsightOwner({ t, lang, clientCategories, fireToast, setDrawer, locations }) {
  const [period, setPeriod] = useState('month');
  /* Sede delle analisi: null = tutte (i numeri di sempre). Il filtro e il
   * confronto si vedono solo con più di una sede (fra quelle che si vedono,
   * comprese le chiuse: `useDash().allLocations`). */
  const multiLocation = locations.length > 1;
  const [locId, setLocId] = useState(null);
  const activeLocId = multiLocation && locations.some((l) => l.id === locId) ? locId : null;
  const [compare, setCompare] = useState(null);
  const [compareLoading, setCompareLoading] = useState(false);
  // l'errore del confronto (testo) e il «Riprova», che rilegge
  const [compareError, setCompareError] = useState(null);
  const [compareTry, setCompareTry] = useState(0);
  /* Il confronto si apre a richiesta: comparso da solo in cima, spingeva in
   * basso i KPI di sempre e, con le vendite al banco storiche senza sede
   * contate in ogni riga, faceva sembrare uguali due sedi diverse. */
  const [compareOpen, setCompareOpen] = useState(false);
  const [mode, setMode] = useState('period');   // 'period' | 'custom'
  const [rFrom, setRFrom] = useState('');        // data iniziale intervallo (YYYY-MM-DD)
  const [rTo, setRTo] = useState('');            // data finale intervallo
  const [applied, setApplied] = useState(null);  // { from, to } dopo "Applica" → guida la fetch
  const dateCss = { border: '1px solid var(--hair)', borderRadius: 9, outline: 'none', fontSize: 13, padding: '7px 10px', fontFamily: 'var(--sans)', background: 'var(--surface)', color: 'var(--ink)' };
  const [loading, setLoading] = useState(true);
  const [kpis, setKpis] = useState(null);
  const [curCmpKpis, setCurCmpKpis] = useState(null);  // periodo in corso fino a oggi (per «vs prec.»)
  const [prevKpis, setPrevKpis] = useState(null);      // stesso tratto del periodo precedente
  const [cmpRange, setCmpRange] = useState(null);      // intervallo di confronto mostrato nel tooltip
  const [loadError, setLoadError] = useState(null);
  const [series, setSeries] = useState([]);
  const [byCategory, setByCategory] = useState([]);
  const [weekday, setWeekday] = useState([]);
  /* Incassi per metodo di pagamento del periodo e della sede (rilievo 5). Un
   * server di prima non ha l'endpoint: allora il riquadro non c'è, il resto sì. */
  const [methods, setMethods] = useState(null);
  /* Servizi svolti per operatrice e per servizio (rilievi 6 e 10), come sopra. */
  const [servicesDone, setServicesDone] = useState(null);

  const [favs, setFavs] = useState(loadFavs);
  const toggleFav = useCallback((k) => {
    setFavs((f) => {
      let next = f.includes(k) ? f.filter((x) => x !== k)
        : f.length < 4 ? [...f, k] : [...f.slice(1), k];
      if (!next.length) next = DEFAULT_FAVS;
      saveFavs(next);
      return next;
    });
  }, []);

  // granularità dell'intervallo personalizzato in base all'ampiezza (giorni)
  const customGranularity = (from, to) => {
    const days = Math.round((new Date(to) - new Date(from)) / 86400000) + 1;
    return days <= 45 ? 'day' : days <= 190 ? 'week' : 'month';
  };
  const isCustom = mode === 'custom' && !!applied;
  const granularity = isCustom ? customGranularity(applied.from, applied.to) : GRANULARITY[period];

  useEffect(() => {
    if (mode === 'custom' && !applied) return; // intervallo scelto ma non ancora confermato: attende "Applica"
    let alive = true;
    setLoading(true);
    setLoadError(null);
    const loc = locationParams(activeLocId);
    const base = { ...(isCustom ? { date_from: applied.from, date_to: applied.to } : { period }), ...loc };
    // Confronto solo per i periodi standard (per un intervallo libero non è
    // definito), e alla pari: dall'inizio del periodo a oggi contro lo stesso
    // tratto del periodo precedente, non contro il precedente intero (08-07).
    const cmp = isCustom ? null : comparisonRanges(period);
    Promise.all([
      insightsApi.kpis(base),
      cmp ? insightsApi.kpis({ ...cmp.current, ...loc }).catch(() => null) : null,
      cmp ? insightsApi.kpis({ ...cmp.previous, ...loc }).catch(() => null) : null,
      insightsApi.revenueSeries({ ...base, granularity }),
      insightsApi.revenueByCategory(base),
      insightsApi.occupancyByWeekday(base),
      insightsApi.paymentMethods(base).catch(() => null),
      insightsApi.services(base).catch(() => null),
    ]).then(([k, ck, pk, rs, rc, ow, pm, sd]) => {
      if (!alive) return;
      // senza uno dei due tratti le frecce non si mostrano: meglio nessuna
      // freccia che un confronto fra un periodo parziale e uno intero
      setKpis(k); setCurCmpKpis(ck && pk ? ck : null); setPrevKpis(ck && pk ? pk : null);
      setCmpRange(cmp ? cmp.previous : null);
      setSeries(rs || []); setByCategory(rc || []); setWeekday(ow || []); setMethods(pm || null); setServicesDone(sd || null);
    }).catch((err) => {
      if (!alive) return;
      /* Se la richiesta fallisce (per esempio un intervallo oltre il limite)
       * restavano a video i numeri della richiesta precedente sotto il titolo
       * «intervallo scelto» (15-15): si svuota tutto e si dice perché. */
      setKpis(null); setCurCmpKpis(null); setPrevKpis(null); setCmpRange(null);
      setSeries([]); setByCategory([]); setWeekday([]); setMethods(null); setServicesDone(null);
      const msg = apiErrorText(err, t);
      setLoadError(msg);
      fireToast({ msg, icon: 'alert' });
    }).finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [period, mode, applied, granularity, isCustom, activeLocId, fireToast, t]);

  /* Confronto sedi: stesso periodo, tutte le sedi che si vedono, a prescindere
   * dal filtro (è il confronto). Un errore qui non copre il resto della pagina. */
  useEffect(() => {
    if (!multiLocation || !compareOpen || (mode === 'custom' && !applied)) { setCompare(null); setCompareError(null); return undefined; }
    let alive = true;
    setCompareLoading(true);
    setCompareError(null);
    insightsApi.byLocation(isCustom ? { date_from: applied.from, date_to: applied.to } : { period })
      .then((data) => { if (alive) setCompare(data); })
      .catch((err) => { if (alive) { setCompare(null); setCompareError(apiErrorText(err, t)); } })
      .finally(() => { if (alive) setCompareLoading(false); });
    return () => { alive = false; };
  }, [multiLocation, compareOpen, period, mode, applied, isCustom, compareTry]); // eslint-disable-line react-hooks/exhaustive-deps

  // fmtEur(0) says "Gratis" (price convention) — for KPI money we want "€0".
  // Niente arrotondamento all'euro prima di formattare: con i centesimi a
  // video uno scontrino medio di 47,50 € sarebbe diventato «€48,00», cioè una
  // cifra precisa e sbagliata.
  const eur = useCallback((n) => fmtEurOrZero(n, lang), [lang]);
  const allKpis = useMemo(() => buildAllKpis(kpis, prevKpis, t, lang, eur, curCmpKpis), [kpis, prevKpis, curCmpKpis, t, lang, eur]);
  const cmpTitle = cmpRange
    ? t('Confronto con lo stesso tratto del periodo precedente: ', 'Compared with the same stretch of the previous period: ')
      + fmtDate(cmpRange.date_from, lang, { weekday: false, year: true }) + ' – ' + fmtDate(cmpRange.date_to, lang, { weekday: false, year: true })
    : undefined;

  const totalRevenue = Number(kpis?.revenue || 0);
  const revenueDelta = allKpis.revenue?.delta;

  const openAnalyst = useCallback((initialQuestion) => {
    setDrawer(
      <AnalystDrawer t={t} lang={lang} fireToast={fireToast} onClose={() => setDrawer(null)} initialQuestion={initialQuestion} />
    );
  }, [setDrawer, t, lang, fireToast]);

  const periods = [
    ['month', t('Mese', 'Month')],
    ['quarter', t('Trimestre', 'Quarter')],
    ['year', t('Anno', 'Year')],
  ];

  const trendTitle = isCustom
    ? t('Andamento · intervallo scelto', 'Trend · selected range')
    : {
      month: t('Andamento · giorno per giorno', 'Trend · day by day'),
      quarter: t('Andamento · per settimana', 'Trend · by week'),
      year: t('Andamento · per mese', 'Trend · by month'),
    }[period];

  const salesTitle = isCustom
    ? t('Passaggi cassa · intervallo scelto', 'Checkouts · selected range')
    : {
      month: t('Passaggi cassa · giorno per giorno', 'Checkouts · day by day'),
      quarter: t('Passaggi cassa · per settimana', 'Checkouts · by week'),
      year: t('Passaggi cassa · per mese', 'Checkouts · by month'),
    }[period];
  const totalSales = series.reduce((sum, p) => sum + Number(p.sales_count || 0), 0);

  return (
    <div className="dk-page" style={{ maxWidth: 1240 }}>
      {/* period selector */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', gap: 4, background: 'var(--surface)', border: '1px solid var(--hair)', borderRadius: 12, padding: 4 }}>
          {periods.map(([k, l]) => {
            const on = mode === 'period' && period === k;
            return (
              <button key={k} onClick={() => { setMode('period'); setPeriod(k); }} style={{ padding: '8px 16px', borderRadius: 9, fontSize: 13, fontWeight: 600, cursor: 'pointer', border: 'none', background: on ? 'var(--ink)' : 'transparent', color: on ? '#fff' : 'var(--ink)' }}>
                {l}
              </button>
            );
          })}
          <button onClick={() => setMode('custom')} style={{ padding: '8px 16px', borderRadius: 9, fontSize: 13, fontWeight: 600, cursor: 'pointer', border: 'none', background: mode === 'custom' ? 'var(--ink)' : 'transparent', color: mode === 'custom' ? '#fff' : 'var(--ink)' }}>
            {t('Personalizzato', 'Custom')}
          </button>
        </div>

        {/* intervallo di date personalizzato — si aggiorna solo premendo "Applica" */}
        {mode === 'custom' && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span className="t-meta">{t('Dal', 'From')}</span>
            <input type="date" value={rFrom} max={rTo || undefined} onChange={(e) => setRFrom(e.target.value)} style={dateCss} />
            <span className="t-meta">{t('al', 'to')}</span>
            <input type="date" value={rTo} min={rFrom || undefined} onChange={(e) => setRTo(e.target.value)} style={dateCss} />
            <button className="dk-btn dk-btn--clay" style={{ height: 38 }}
              disabled={!rFrom || !rTo || rFrom > rTo || (!!applied && applied.from === rFrom && applied.to === rTo)}
              onClick={() => setApplied({ from: rFrom, to: rTo })}>
              <Icon name="search" size={15} color="#fff" />{t('Applica', 'Apply')}
            </button>
            {!applied && <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Scegli le date e premi Applica', 'Pick the dates and press Apply')}</span>}
            {!!applied && (applied.from !== rFrom || applied.to !== rTo) && (
              <span className="t-sm" style={{ color: 'var(--warn)', fontWeight: 600 }}>{t('Premi Applica per aggiornare', 'Press Apply to refresh')}</span>
            )}
          </div>
        )}
        <div style={{ flex: 1 }} />
        {/* sede: solo con più sedi; «Tutte» = i numeri di tutto il salone, come sempre */}
        {multiLocation && (
          <label data-insight-location style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Icon name="mapPin" size={15} color="var(--muted)" />
            <select value={activeLocId ?? ''} onChange={(e) => setLocId(e.target.value ? Number(e.target.value) : null)}
              style={{ ...dateCss, fontWeight: 600, cursor: 'pointer' }}>
              <option value="">{t('Tutte le sedi', 'All locations')}</option>
              {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
          </label>
        )}
        {multiLocation && (
          <button type="button" data-compare-toggle className="dk-btn dk-btn--ghost" aria-pressed={compareOpen}
            onClick={() => setCompareOpen((o) => !o)} style={{ padding: '6px 11px', fontSize: 12.5 }}>
            <Icon name="grid" size={14} />{compareOpen ? t('Chiudi confronto', 'Close comparison') : t('Confronta le sedi', 'Compare locations')}
          </button>
        )}
      </div>

      {multiLocation && compareOpen && (compareLoading || compare || compareError) && (
        <LocationCompare data={compare} loading={compareLoading} error={compareError}
          onRetry={() => setCompareTry((n) => n + 1)} eur={eur} t={t} lang={lang} onPick={setLocId} />
      )}

      {loading ? <InsightSkeleton /> : loadError ? (
        <div className="dk-card" style={{ padding: '36px 24px' }}>
          <EmptyState icon="alert" title={t('Dati non disponibili', 'Data not available')} sub={loadError} />
        </div>
      ) : (
        <React.Fragment>
          {/* BAND 1 · customizable favourites */}
          <KpiBand allKpis={allKpis} favs={favs} onToggleFav={toggleFav} t={t} />

          <div style={{ display: 'grid', gridTemplateColumns: '1.55fr 1fr', gap: 16, alignItems: 'start' }}>
            {/* left column: composition + charts */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div className="dk-card" style={{ padding: 22 }}>
                <div className="t-meta" style={{ marginBottom: 14 }}>{t('Nuovi vs di ritorno', 'New vs returning')}</div>
                <NewVsReturning cur={kpis} lang={lang} t={t} />
              </div>

              <div className="dk-card" style={{ padding: 22 }}>
                <div className="t-meta" style={{ marginBottom: 14 }}>{t('Clienti per categoria', 'Clients by category')}</div>
                <ClientsByCategory rows={kpis?.clients_by_category || []} clientCategories={clientCategories} lang={lang} t={t} />
              </div>

              <div className="dk-card" style={{ padding: 22 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 16, gap: 12 }}>
                  <div>
                    <div className="t-meta" style={{ whiteSpace: 'nowrap' }}>{trendTitle}</div>
                    <div className="t-num" style={{ fontSize: 28, marginTop: 6 }}>{eur(totalRevenue)}</div>
                  </div>
                  {revenueDelta != null && (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{ fontWeight: 700, fontSize: 13, color: revenueDelta >= 0 ? 'var(--ok)' : 'var(--danger)' }}>
                        {(revenueDelta >= 0 ? '+' : '') + revenueDelta + '%'}
                      </span>
                      <span className="t-sm" style={{ color: 'var(--muted)' }} title={cmpTitle}>{t('vs prec.', 'vs prev.')}</span>
                    </div>
                  )}
                </div>
                <BarTrend points={series} granularity={granularity} lang={lang} t={t} />
              </div>

              {/* Passaggi in cassa (scontrini chiusi, senza le caparre) per giorno/settimana/mese */}
              <div className="dk-card" style={{ padding: 22 }}>
                <div style={{ marginBottom: 16 }}>
                  <div className="t-meta" style={{ whiteSpace: 'nowrap' }}>{salesTitle}</div>
                  <div className="t-num" style={{ fontSize: 28, marginTop: 6 }}>{totalSales}</div>
                </div>
                <BarTrend points={series} granularity={granularity} lang={lang} t={t} valueKey="sales_count" format={(v) => String(v)} />
              </div>

              {/* Incassi per metodo: contanti, carta, bonifico… del periodo e della sede scelti */}
              {methods && <PaymentMethodsCard data={methods} eur={eur} t={t} />}

              {/* Servizi svolti per operatrice e per servizio, nel periodo e nella sede scelti */}
              {servicesDone && <ServicesDoneCard data={servicesDone} eur={eur} t={t} lang={lang} />}

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
                <div className="dk-card" style={{ padding: 20 }}>
                  <div className="t-meta" style={{ marginBottom: 16 }}>{t('Per categoria', 'By category')}</div>
                  <CategoryBars rows={byCategory} lang={lang} t={t} />
                </div>
                <div className="dk-card" style={{ padding: 20 }}>
                  <div className="t-meta" style={{ marginBottom: 16 }}>{t('Occupazione per giorno', 'Occupancy by day')}</div>
                  <OccupancyByWeekday rows={weekday} lang={lang} t={t} />
                </div>
              </div>
            </div>

            {/* right column: Ask Youty + fase-2 suggestions card */}
            <AskYoutyPanel t={t} onOpenAnalyst={openAnalyst} />
          </div>
        </React.Fragment>
      )}
    </div>
  );
}

function InsightSkeleton() {
  return (
    <div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4,1fr)', gap: 16, marginBottom: 24 }}>
        {[...Array(4)].map((_, i) => <div key={i} className="skel" style={{ height: 108, borderRadius: 16 }} />)}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: '1.55fr 1fr', gap: 16 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="skel" style={{ height: 130, borderRadius: 16 }} />
          <div className="skel" style={{ height: 160, borderRadius: 16 }} />
          <div className="skel" style={{ height: 260, borderRadius: 16 }} />
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
            <div className="skel" style={{ height: 220, borderRadius: 16 }} />
            <div className="skel" style={{ height: 220, borderRadius: 16 }} />
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="skel" style={{ height: 130, borderRadius: 24 }} />
          <div className="skel" style={{ height: 200, borderRadius: 24 }} />
        </div>
      </div>
    </div>
  );
}
