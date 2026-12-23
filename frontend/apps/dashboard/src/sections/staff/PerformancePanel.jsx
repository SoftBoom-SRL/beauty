// PerformancePanel.jsx — linguetta «Performance» della scheda operatrice
// (StaffPage): incasso, vendite, servizi svolti e clienti del mese, andamento
// su 6 mesi, occupazione (minuti prenotati / minuti di turno, la regola di Analisi).
import { useEffect, useRef, useState } from 'react';
import { Icon, fmtNumber, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { staffApi } from '../../api/staff.js';
import LocationSelect from '../../ui/LocationSelect.jsx';
import { chosenLocation } from '../../ui/locationFilter.js';
import { HIDDEN, eur, monthShort, occupancyStats, perfStats } from './lib.js';
import { monthCount, performanceParams } from './performance.js';

/* Con più sedi la Performance si legge anche sede per sede (rilievo 38): la
 * serie di tutte le sedi arriva dalla scheda (`perf`), quella di una sede si
 * chiede qui quando la si sceglie. «Tutte le sedi» di serie, come in Analisi;
 * con una sede il selettore non c'è e la linguetta è quella di sempre.
 * Con la sede anche l'occupazione è di lì: le visite di quella sede sui suoi
 * turni di quella sede, come Analisi per sede. */
export default function PerformancePanel({ perf: allPerf, operatorId, ...rest }) {
  const { allLocations: locations, fireToast, t } = useDash();
  const [locId, setLocId] = useState(null);
  const filterLoc = operatorId ? chosenLocation(locations, locId) : null;
  const [byLoc, setByLoc] = useState(null);   // { loc, rows } della sede scelta
  const seq = useRef(0);
  useEffect(() => {
    if (!filterLoc) return;
    const my = ++seq.current;
    staffApi.performance(operatorId, performanceParams(locations, filterLoc))
      .then((rows) => { if (my === seq.current) setByLoc({ loc: filterLoc, rows }); })
      .catch((err) => { if (my === seq.current) { toastApiError(err, fireToast, t); setLocId(null); } });
  }, [operatorId, filterLoc]); // eslint-disable-line react-hooks/exhaustive-deps
  const perf = filterLoc ? (byLoc?.loc === filterLoc ? byLoc.rows : null) : allPerf;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <LocationSelect locations={locations} value={filterLoc} onChange={setLocId} t={t} style={{ alignSelf: 'flex-end' }} />
      {perf == null
        ? <div className="skel" style={{ height: 320, borderRadius: 16 }} />
        : <PerformanceBody perf={perf} t={t} {...rest} />}
    </div>
  );
}

/* ================= Performance (hand-rolled bar chart, port of prototype) ================= */
function PerformanceBody({ perf, color, hourlyCost, rev, t, lang }) {
  const { hidden, max, last, delta, avg } = perfStats(perf);
  const chartH = 150;
  const cur = perf[perf.length - 1] || {};
  const salesThisMonth = perf[perf.length - 1] ? perf[perf.length - 1].sales_count : 0;

  const occ = occupancyStats(perf);
  const done = monthCount(perf, 'services_count');
  const served = monthCount(perf, 'clients_count');
  const metrics = [
    { label: t('Incasso mese', 'Month revenue'), value: rev(hidden ? null : last) },
    // L'incasso diviso: trattamenti e vendita di prodotti (gift card e pacchetti restano solo nel totale).
    { label: t('Di cui servizi', 'Of which services'), value: rev(hidden ? null : Number(cur.services_revenue) || 0) },
    { label: t('Di cui prodotti', 'Of which products'), value: rev(hidden ? null : Number(cur.products_revenue) || 0) },
    { label: t('Vendite (mese)', 'Sales (month)'), value: salesThisMonth },
    // i trattamenti fatti da lei nelle visite chiuse, anche senza incasso (non gli scontrini)
    ...(done.known ? [{ label: t('Servizi svolti (mese)', 'Services done (month)'), value: done.last }] : []),
    ...(served.known ? [{ label: t('Clienti serviti (mese)', 'Clients served (month)'), value: served.last }] : []),
    { label: t('Costo orario', 'Hourly cost'), value: hourlyCost == null ? HIDDEN : eur(hourlyCost, lang) },
    // con un server che non la manda ancora (o un mese senza turni) resta «—»
    ...(occ.known ? [{ label: t('Occupazione mese', 'Month occupancy'), value: occ.last == null ? '—' : fmtNumber(occ.last, lang) + '%' }] : []),
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div>
        <div className="t-meta" style={{ marginBottom: 10, display: 'flex', alignItems: 'center', gap: 6 }}>
          <Icon name="insights" size={14} color="var(--muted)" />{t('Performance del mese', 'This month’s performance')}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 10 }}>
          {metrics.map((m, i) => (
            <div key={i} className="dk-card" style={{ padding: 14, boxShadow: 'none', border: '1px solid var(--hair)' }}>
              <div className="t-meta" style={{ fontSize: 9.5, marginBottom: 5 }}>{m.label}</div>
              <div className="t-num" style={{ fontSize: 19 }}>{m.value}</div>
            </div>
          ))}
        </div>
      </div>

      {/* occupazione mese per mese: non è un dato di cassa, la vede chi vede la scheda */}
      {occ.known && (
        <div className="dk-card" data-occupancy="" style={{ padding: '16px 20px' }}>
          <div className="t-meta" style={{ marginBottom: 12 }}>{t('Occupazione dell’agenda · 6 mesi', 'Calendar occupancy · 6 months')}</div>
          <div style={{ display: 'flex', alignItems: 'flex-end', gap: 14, height: 84 }}>
            {perf.map((p, i) => {
              const pct = p.occupancy_pct;
              const isLast = i === perf.length - 1;
              return (
                <div key={p.month} title={pct == null ? t('Nessun turno nel mese', 'No shifts in the month') : `${fmtNumber(pct, lang)}% · ${Math.round((p.booked_min || 0) / 60)}h / ${Math.round((p.shift_min || 0) / 60)}h`}
                  style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4, height: '100%', justifyContent: 'flex-end' }}>
                  <span className="t-sm tabnum" style={{ fontSize: 10.5, fontWeight: 700, color: isLast ? color : 'var(--muted-2)' }}>{pct == null ? '—' : fmtNumber(pct, lang) + '%'}</span>
                  <div style={{ width: '100%', maxWidth: 38, height: Math.max(2, ((pct || 0) / 100) * 48) + 'px', borderRadius: '6px 6px 0 0', background: isLast ? color : 'color-mix(in srgb, ' + color + ' 30%, var(--paper-2))' }} />
                  <span className="t-sm" style={{ fontSize: 10.5, color: isLast ? 'var(--ink)' : 'var(--muted-2)' }}>{monthShort(p.month, lang)}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {hidden ? (
        /* Il fatturato mese per mese di un'operatrice è un dato di cassa: senza
         * il permesso vendite il server non lo manda (C6). Un grafico a zero
         * sarebbe un dato falso, non un dato nascosto. */
        <div className="dk-card" style={{ padding: '18px 20px', display: 'flex', alignItems: 'center', gap: 10 }}>
          <Icon name="lock" size={16} color="var(--muted)" />
          <span className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600 }}>
            {t('Gli incassi per operatrice sono visibili solo al titolare e a chi ha il permesso «Vendite».', 'Per-stylist revenue is visible only to the owner and to whoever holds the “Sales” permission.')}
          </span>
        </div>
      ) : (
      <div className="dk-card" style={{ padding: '18px 20px 14px' }}>
        <div style={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between', marginBottom: 18 }}>
          <div>
            <div className="t-meta" style={{ marginBottom: 4 }}>{t('Andamento incassi · 6 mesi', 'Revenue trend · 6 months')}</div>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
              <span className="t-num" style={{ fontSize: 24, fontWeight: 800 }}>{rev(last)}</span>
              <span style={{ fontSize: 12.5, fontWeight: 700, color: delta >= 0 ? 'var(--ok)' : 'var(--danger)', display: 'inline-flex', alignItems: 'center', gap: 2 }}>
                <Icon name={delta >= 0 ? 'arrowUp' : 'arrowDn'} size={13} color={delta >= 0 ? 'var(--ok)' : 'var(--danger)'} />{Math.abs(delta)}%
              </span>
            </div>
          </div>
          <div style={{ textAlign: 'right' }}>
            <div className="t-meta" style={{ marginBottom: 4 }}>{t('Media', 'Average')}</div>
            <span className="t-num" style={{ fontSize: 15, fontWeight: 700, color: 'var(--muted)' }}>{rev(avg)}</span>
          </div>
        </div>
        <div style={{ position: 'relative', height: chartH }}>
          {[0, 0.5, 1].map((g) => (
            <div key={g} style={{ position: 'absolute', left: 0, right: 0, bottom: g * (chartH - 22) + 22, height: 1, background: 'var(--hair)', opacity: g === 0 ? 1 : 0.5 }} />
          ))}
          <div style={{ position: 'absolute', left: 0, right: 0, bottom: (avg / max) * (chartH - 22) + 22, height: 1, borderTop: '1px dashed var(--clay)', opacity: 0.6 }} />
          <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'flex-end', gap: 14 }}>
            {perf.map((p, i) => {
              const v = Number(p.revenue);
              const isLast = i === perf.length - 1;
              return (
                <div key={p.month} style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, height: '100%', justifyContent: 'flex-end' }}>
                  <span className="t-sm" style={{ fontSize: 10.5, fontWeight: 700, color: isLast ? color : 'var(--muted-2)' }}>{rev(v)}</span>
                  <div style={{ width: '100%', maxWidth: 38, height: Math.max(2, (v / max) * (chartH - 22)) + 'px', borderRadius: '7px 7px 0 0', background: isLast ? color : 'color-mix(in srgb, ' + color + ' 30%, var(--paper-2))', transition: 'height 400ms var(--ease)' }} />
                  <span className="t-sm" style={{ fontSize: 10.5, fontWeight: isLast ? 700 : 500, color: isLast ? 'var(--ink)' : 'var(--muted-2)' }}>{monthShort(p.month, lang)}</span>
                </div>
              );
            })}
          </div>
        </div>
      </div>
      )}
    </div>
  );
}
