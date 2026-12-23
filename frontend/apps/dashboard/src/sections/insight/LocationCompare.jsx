// insight/LocationCompare.jsx — «Confronto sedi»: i KPI principali del periodo
// una riga per sede (GET /api/insights/by-location). Si mostra solo con più di
// una sede; i conti stanno in locationCompare.js.
import { Icon, fmtNumber } from '@youty/shared';
import { compareRows, compareView, unassignedNote } from './locationCompare.js';

export default function LocationCompare({ data, loading, error, onRetry, eur, t, lang, onPick }) {
  const view = compareView({ loading, data, error });
  if (view === 'loading') return <div className="skel" style={{ height: 150, borderRadius: 16, marginBottom: 16 }} />;
  if (view === 'error') {
    return (
      <div data-location-compare data-compare-error className="dk-card" style={{ padding: 22, marginBottom: 16, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <Icon name="alert" size={18} color="var(--danger)" />
        <div style={{ flex: 1, minWidth: 200 }}>
          <div style={{ fontWeight: 700, fontSize: 14 }}>{t('Confronto sedi non disponibile', 'Location comparison not available')}</div>
          <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>{error}</div>
        </div>
        <button type="button" className="dk-btn dk-btn--ghost" onClick={onRetry} disabled={loading} style={{ padding: '6px 12px', fontSize: 12.5 }}>
          <Icon name="refresh" size={14} />{t('Riprova', 'Retry')}
        </button>
      </div>
    );
  }
  const rows = compareRows(data);
  if (!rows.length) return null;
  const note = unassignedNote(data?.unassigned, eur, t);
  const th = { textAlign: 'right', padding: '0 10px 10px', fontSize: 11, fontWeight: 700, color: 'var(--muted)', whiteSpace: 'nowrap' };
  const td = { textAlign: 'right', padding: '10px', fontSize: 13.5, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap', borderTop: '1px solid var(--hair)' };
  return (
    <div data-location-compare className="dk-card" style={{ padding: 22, marginBottom: 16 }}>
      <div className="t-meta" style={{ marginBottom: 14 }}>{t('Confronto sedi', 'Locations compared')}</div>
      {/* Prima della tabella, non in fondo: le vendite senza sede (il banco di
        * prima che le vendite avessero una sede) sono in ogni riga, e chi
        * confronta le cifre lo deve sapere prima di leggerle. */}
      {note && (
        <div data-unassigned-note className="t-sm" style={{ display: 'flex', alignItems: 'flex-start', gap: 8, color: 'var(--ink-2)', background: 'var(--surface-2)', borderRadius: 10, padding: '9px 12px', marginBottom: 12, lineHeight: 1.45 }}>
          <Icon name="info" size={14} color="var(--muted)" style={{ flexShrink: 0, marginTop: 2 }} />{note}
        </div>
      )}
      <div style={{ overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead>
            <tr>
              <th style={{ ...th, textAlign: 'left', paddingLeft: 0 }}>{t('Sede', 'Location')}</th>
              <th style={th}>{t('Venduto', 'Sold')}</th>
              <th style={th}>{t('Incassato', 'Cashed in')}</th>
              <th style={th}>{t('Passaggi cassa', 'Checkouts')}</th>
              <th style={th}>{t('Scontrino medio', 'Avg ticket')}</th>
              <th style={th}>{t('Visite chiuse', 'Closed visits')}</th>
              <th style={th}>{t('Occupazione', 'Occupancy')}</th>
              <th style={th}>{t('No-show', 'No-show')}</th>
              <th style={th}>{t('Clienti nuove', 'New clients')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} data-compare-row={r.id}>
                <td style={{ ...td, textAlign: 'left', paddingLeft: 0 }}>
                  <button type="button" onClick={() => onPick?.(r.id)} title={t('Guarda solo questa sede', 'Show only this location')}
                    style={{ border: 'none', background: 'transparent', padding: 0, cursor: 'pointer', fontWeight: 700, fontSize: 13.5, color: 'var(--ink)', fontFamily: 'var(--sans)' }}>
                    {r.name}{r.closed && <span style={{ color: 'var(--muted)', fontWeight: 600 }}> {t('(chiusa)', '(closed)')}</span>}{r.best && <span style={{ marginLeft: 6, fontSize: 10.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '1px 7px', borderRadius: 99 }}>{t('prima', 'top')}</span>}
                  </button>
                  <div style={{ height: 4, borderRadius: 99, background: 'var(--surface-2)', marginTop: 6, maxWidth: 160 }}>
                    <div style={{ width: r.share + '%', height: '100%', borderRadius: 99, background: 'var(--clay)' }} />
                  </div>
                </td>
                <td style={{ ...td, fontWeight: 700 }}>{eur(r.revenue)}</td>
                <td style={td}>{eur(r.cashIn)}</td>
                <td style={td}>{r.sales}</td>
                <td style={td}>{eur(r.avgTicket)}</td>
                <td style={td}>{r.visits}</td>
                <td style={td}>{Math.round(r.occupancy)}%</td>
                <td style={td}>{fmtNumber(r.noShowPct, lang)}%</td>
                <td style={td}>{r.newClients}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
