// HistorySection — lo storico della visita dietro un piccolo interruttore,
// come il margine: chi l'ha creata, spostata, modificata, annullata,
// incassata, e quando (GET /appointments/{id}/history, le righe del registro
// attività). Si legge solo quando lo si apre, e di nuovo se la visita cambia
// mentre è aperto (`version`).
import { Icon, fmtDate, minutesOfDay, timeLabel, toastApiError } from '@youty/shared';
import { useState } from 'react';
import { historyRows } from '../../lib.js';
import { getAppointmentHistory } from '../../agendaApi.js';
import { useResource } from '../../../../hooks/useResource.js';

export default function HistorySection({ apptId, version, t, lang, fireToast }) {
  const [open, setOpen] = useState(false);
  const { data, loading } = useResource(
    () => getAppointmentHistory(apptId),
    [apptId, version],
    { enabled: open, fallback: [], onError: (err) => toastApiError(err, fireToast, t) },
  );
  const rows = historyRows(data, t);
  return (
    <div data-history="">
      <button onClick={() => setOpen((v) => !v)} style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', background: 'transparent', border: 'none', fontSize: 12.5, fontWeight: 700, color: 'var(--muted)', padding: 0 }}>
        <Icon name="clock" size={14} color="var(--muted)" />{open ? t('Nascondi storico', 'Hide history') : t('Storico', 'History')}
        <Icon name="chevD" size={12} color="var(--muted)" style={{ transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 140ms' }} />
      </button>
      {open && (
        loading && !data ? <div className="skel" style={{ height: 72, borderRadius: 12, marginTop: 8 }} /> : (
          <div style={{ background: 'var(--surface-2)', borderRadius: 12, padding: '8px 12px', marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
            {!rows.length && <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Nessun movimento registrato', 'Nothing recorded')}</span>}
            {rows.map((r) => (
              <div key={r.id} style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
                <Icon name={r.icon} size={13} color="var(--muted)" style={{ marginTop: 2, flexShrink: 0 }} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 12.5, color: 'var(--ink-2)' }}>{r.summary}</div>
                  <div className="t-sm tabnum" style={{ color: 'var(--muted)', fontSize: 11.5 }}>
                    {fmtDate(r.at, lang, { weekday: false })} · {timeLabel(minutesOfDay(r.at))} · {r.who}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )
      )}
    </div>
  );
}
