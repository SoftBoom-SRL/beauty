// insight/ServicesDoneCard.jsx — «Servizi svolti»: quanti trattamenti ha fatto
// ogni operatrice e quante volte è stato fatto ogni servizio, nel periodo e
// nella sede scelti in Analisi (GET /api/insights/services). I conti stanno in
// servicesDone.js.
import { useState } from 'react';
import DkSeg from '../../ui/DkSeg.jsx';
import { servicesCountLabel, servicesRows } from './servicesDone.js';

export default function ServicesDoneCard({ data, eur, t, lang }) {
  const [mode, setMode] = useState('operator');
  const rows = servicesRows(data, mode, lang);
  const th = { textAlign: 'right', padding: '0 0 8px 10px', fontSize: 11, fontWeight: 700, color: 'var(--muted)', whiteSpace: 'nowrap' };
  const td = { textAlign: 'right', padding: '9px 0 9px 10px', fontSize: 13.5, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap', borderTop: '1px solid var(--hair)' };
  return (
    <div data-services-done className="dk-card" style={{ padding: 22 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 14, gap: 12, flexWrap: 'wrap' }}>
        <div>
          <div className="t-meta">{t('Servizi svolti', 'Services done')}</div>
          <div className="t-num" style={{ fontSize: 22, fontWeight: 800, marginTop: 4 }}>{servicesCountLabel(Number(data?.total || 0), t)}</div>
          <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 2 }}>
            {t('Visite chiuse, anche senza incasso (sedute di pacchetto, omaggi); gli aggiuntivi non contano.', 'Closed visits, even without a payment (package sessions, gifts); add-ons don’t count.')}
          </div>
        </div>
        <DkSeg value={mode} onChange={setMode} options={[
          { value: 'operator', label: t('Per operatrice', 'By stylist') },
          { value: 'service', label: t('Per servizio', 'By service') },
        ]} />
      </div>
      {!rows.length ? (
        <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Nessun servizio svolto nel periodo.', 'No services done in this period.')}</div>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr>
                <th style={{ ...th, textAlign: 'left', paddingLeft: 0 }}>{mode === 'service' ? t('Servizio', 'Service') : t('Operatrice', 'Stylist')}</th>
                <th style={th}>{t('Svolti', 'Done')}</th>
                <th style={th} title={t('Righe servizio delle vendite del periodo', 'Service lines of the period’s sales')}>{t('Venduto', 'Sold')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} data-services-row={r.id}>
                  <td style={{ ...td, textAlign: 'left', paddingLeft: 0, whiteSpace: 'normal' }}>
                    <div style={{ fontWeight: 700 }}>{r.name}{r.sub && <span className="t-sm" style={{ color: 'var(--muted)', fontWeight: 500 }}> · {r.sub}</span>}</div>
                    <div style={{ height: 4, borderRadius: 99, background: 'var(--surface-2)', marginTop: 6, maxWidth: 200 }}>
                      <div style={{ width: r.share + '%', height: '100%', borderRadius: 99, background: 'var(--clay)' }} />
                    </div>
                  </td>
                  <td style={{ ...td, fontWeight: 700 }}>{r.count}</td>
                  <td style={td}>{eur(r.revenue)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
