// Prenotazioni.jsx — upcoming + past appointment lists with status/deposit
// chips; upcoming items expose sposta/annulla actions.
// Data: GET /api/agenda/client/appointments.
import React from 'react';
import { Icon, fmtEur, fmtDur, fmtTime, statusMeta, depositMeta, toastApiError } from '@youty/shared';
import { useApp } from '../ctx.jsx';
import { ClientSubHead } from '../components/ClientSubHead.jsx';
import { Meta } from '../components/Meta.jsx';
import { DashedEmpty } from '../components/DashedEmpty.jsx';
import { DepositDue } from '../components/DepositDue.jsx';
import { NotLoaded } from '../components/NotLoaded.jsx';
import { useClientAppointments } from '../hooks/useClientAppointments.js';
import { apptMinutes, apptPlaceLabel, apptServiceNames } from '../lib/appointments.js';
import { fmtDayMed } from '../lib/dates.js';
import { apptGiftLabel, treatmentIcon } from '../lib/wallet.js';

function StatusChip({ status, t }) {
  const m = statusMeta(status, t);
  return (
    <span style={{ fontSize: 11, fontWeight: 700, padding: '3px 9px', borderRadius: 99, background: m.tint, color: m.color, flexShrink: 0 }}>
      {m.label}
    </span>
  );
}

function ApptRow({ appt, t, lang, dim, actions, onSposta, onAnnulla, fireToast, onStale }) {
  const dm = depositMeta(appt.deposit_status, t);
  const depAmt = Number(appt.deposit_amount || 0);
  return (
    <div className="card" style={{ padding: 15, marginBottom: 10, boxShadow: 'none', border: '1px solid var(--hair)', opacity: dim ? 0.72 : 1 }}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10, marginBottom: 8 }}>
        <div style={{ fontWeight: 700, fontSize: 15, flex: 1, lineHeight: 1.25 }}>{apptServiceNames(appt, lang)}</div>
        <StatusChip status={appt.status} t={t} />
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 14px' }}>
        <Meta icon="calendar" text={fmtDayMed(appt.start, lang)} />
        <Meta icon="clock" text={fmtTime(appt.start) + ' · ' + fmtDur(apptMinutes(appt))} />
        {appt.operator?.name && <Meta icon="user" text={appt.operator.name} />}
        {apptPlaceLabel(appt) && <Meta icon="mapPin" text={apptPlaceLabel(appt)} />}
      </div>
      {(appt.gifts || []).length > 0 && (
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginTop: 10, marginRight: 8, padding: '4px 10px', borderRadius: 99, background: 'var(--brand-tint)', fontWeight: 700, fontSize: 12, color: 'var(--brand-ink)' }}>
          <Icon name={treatmentIcon(appt.gifts[0])} size={13} color="var(--brand-ink)" />
          {apptGiftLabel(appt.gifts[0], t)}
        </div>
      )}
      {dm && (
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginTop: 10, padding: '4px 10px', borderRadius: 99, background: 'var(--paper-2)', fontWeight: 700, fontSize: 12, color: dm.color }}>
          <span style={{ width: 6, height: 6, borderRadius: 99, background: dm.dot }} />
          {dm.label}{depAmt > 0 ? ' · ' + fmtEur(depAmt, lang) : ''}
        </div>
      )}
      {actions && <DepositDue appt={appt} t={t} lang={lang} fireToast={fireToast} compact onStale={onStale} />}
      {actions && (
        <div style={{ display: 'flex', gap: 8, marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--hair)' }}>
          <button className="press" onClick={onSposta}
            style={{ flex: 1, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 6, padding: '10px 0', borderRadius: 'var(--r-pill)', border: '1.5px solid var(--brand)', color: 'var(--brand-ink)', fontWeight: 700, fontSize: 13.5, background: 'transparent' }}>
            <Icon name="calendar" size={15} color="var(--brand-ink)" />{t('Sposta', 'Reschedule')}
          </button>
          <button className="press" onClick={onAnnulla}
            style={{ flex: 1, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 6, padding: '10px 0', borderRadius: 'var(--r-pill)', border: '1.5px solid var(--hair)', color: 'var(--danger)', fontWeight: 700, fontSize: 13.5, background: 'transparent' }}>
            <Icon name="x" size={15} color="var(--danger)" />{t('Annulla', 'Cancel')}
          </button>
        </div>
      )}
    </div>
  );
}

export default function Prenotazioni() {
  const { t, lang, brand, setView, fireToast } = useApp();
  const { data, error, reload } = useClientAppointments();
  React.useEffect(() => { if (error) toastApiError(error, fireToast, t); }, [error]); // eslint-disable-line react-hooks/exhaustive-deps

  const loading = !data && !error;
  const upcoming = data?.upcoming || [];
  const past = data?.past || [];

  return (
    <div style={{ paddingBottom: 30 }}>
      <ClientSubHead brand={brand} title={t('Le tue prenotazioni', 'Your bookings')} onBack={() => setView('home')} />
      <div style={{ padding: '8px 22px' }}>
        <div className="t-meta" style={{ marginBottom: 10 }}>{t('In programma', 'Upcoming')}</div>
        {loading ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="skel" style={{ height: 120, borderRadius: 'var(--r-md)' }} />
            <div className="skel" style={{ height: 120, borderRadius: 'var(--r-md)' }} />
          </div>
        ) : !data ? (
          <NotLoaded what={t('le tue prenotazioni', 'your bookings')} onRetry={reload} t={t} />
        ) : upcoming.length ? (
          <div className="stagger">
            {upcoming.map((appt) => (
              <ApptRow key={appt.id} appt={appt} t={t} lang={lang} fireToast={fireToast} actions onStale={reload}
                onSposta={() => setView('sposta', { appt })}
                onAnnulla={() => setView('annulla', { appt })} />
            ))}
          </div>
        ) : (
          <DashedEmpty style={{ marginBottom: 6 }}>
            {t('Nessun appuntamento in programma.', 'No upcoming appointments.')}
            <div style={{ marginTop: 12 }}>
              <button className="press" onClick={() => setView('prenota')}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 7, padding: '10px 18px', borderRadius: 99, background: 'var(--brand-tint)', color: 'var(--brand-ink)', fontWeight: 700, fontSize: 13.5 }}>
                <Icon name="plus" size={15} color="var(--brand-ink)" />{t('Prenota ora', 'Book now')}
              </button>
            </div>
          </DashedEmpty>
        )}

        {(loading || data) && <div className="t-meta" style={{ margin: '20px 0 10px' }}>{t('Storico', 'History')}</div>}
        {loading ? (
          <div className="skel" style={{ height: 90, borderRadius: 'var(--r-md)' }} />
        ) : !data ? null : past.length ? (
          past.map((appt) => <ApptRow key={appt.id} appt={appt} t={t} lang={lang} dim />)
        ) : (
          <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '8px 0 16px' }}>
            {t('Ancora nessuna visita passata.', 'No past visits yet.')}
          </div>
        )}
      </div>
    </div>
  );
}
