// Annulla.jsx — cancel confirmation, then POST
// /api/agenda/client/appointments/{id}/cancel. Sotto il preavviso del salone (o se
// il server lo rifiuta, 400: riquadro e toast) al posto del pulsante c'è il telefono.
import React from 'react';
import { ApiError, Icon, fmtEur, fmtDur, fmtTime, depositMeta, toastApiError } from '@youty/shared';
import { useApp } from '../ctx.jsx';
import { cancelAppointment } from '../api/client.js';
import { CallSalon } from '../components/CallSalon.jsx';
import { ClientSubHead } from '../components/ClientSubHead.jsx';
import { Meta } from '../components/Meta.jsx';
import { MissingAppt } from '../components/MissingAppt.jsx';
import { SuccessScreen } from '../components/SuccessScreen.jsx';
import { apptMinutes, apptPlaceLabel, apptServiceNames, underNotice } from '../lib/appointments.js';
import { fmtDayMed } from '../lib/dates.js';

export default function Annulla() {
  const { t, lang, brand, setView, viewParams, fireToast } = useApp();
  const appt = viewParams?.appt || null;
  const [busy, setBusy] = React.useState(false);
  const [policyErr, setPolicyErr] = React.useState(null);
  const [done, setDone] = React.useState(null);   // la visita annullata, come la rimanda il server

  if (!appt) {
    return (
      <MissingAppt t={t} onBookings={() => setView('prenotazioni')}
        text={t('Seleziona prima l’appuntamento da annullare.', 'First pick the appointment to cancel.')} />
    );
  }

  const depAmt = Number(appt.deposit_amount || 0);
  const depPaid = appt.deposit_status === 'paid' && depAmt > 0;
  const depDue = appt.deposit_status === 'required' && depAmt > 0;
  const dep = fmtEur(depAmt, lang);

  if (done) {
    return (
      <SuccessScreen brand={brand} muted title={t('Appuntamento annullato', 'Appointment cancelled')}
        text={t('Ci dispiace non vederti! Prenota quando vuoi, ti aspettiamo 💫', 'Sorry to miss you! Book again anytime, we’ll be here 💫')}>
        {['refund_due', 'refunding', 'refunded'].includes(done.deposit_status) && (
          <div className="t-sm" style={{ color: 'var(--ink-2)', marginTop: 14, fontWeight: 700 }}>
            {t(`La caparra di ${dep} ti viene restituita.`, `Your ${dep} deposit will be refunded.`)}
          </div>
        )}
        <button className="btn btn--brand press" style={{ marginTop: 26 }} onClick={() => setView('prenota')}>{t('Prenota di nuovo', 'Book again')}</button>
        <button className="press" style={{ marginTop: 12, fontSize: 14, fontWeight: 600, color: 'var(--muted)' }} onClick={() => setView('home')}>{t('Torna alla home', 'Back to home')}</button>
      </SuccessScreen>
    );
  }

  const dm = depositMeta(appt.deposit_status, t);
  /* Che cosa succede davvero (`cancel_appointment` sul server): in tempo la caparra
   * versata si restituisce; sotto il preavviso dall'app non si annulla, e la disdetta
   * che registra il salone può costarla. L'app diceva «annullando a meno di 24h
   * perderai il deposito», e l'annullamento veniva rifiutato (12-10 e APP-06 della
   * revisione del 22/12/2026). Le ore sono un'impostazione del salone: scriverle a
   * mano faceva dire «24h» anche dove la regola era diversa. */
  const minH = brand.cancelMinHours;
  const tooLate = underNotice(appt, minH);
  const refusal = policyErr || (tooLate && (depPaid
    ? t(`Mancano meno di ${minH} ore: dall’app non si può più annullare. Contatta il salone; la caparra di ${dep} potrebbe non essere restituita.`,
      `It’s less than ${minH} hours away: you can’t cancel from the app any more. Contact the salon; your ${dep} deposit may not be refunded.`)
    : t(`Mancano meno di ${minH} ore: dall’app non si può più annullare. Contatta il salone.`,
      `It’s less than ${minH} hours away: you can’t cancel from the app any more. Contact the salon.`)));

  const confirm = async () => {
    if (busy) return;
    setBusy(true);
    setPolicyErr(null);
    try {
      setDone((await cancelAppointment(appt.id)) || {});
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) {
        setPolicyErr(err.message); // preavviso minimo non rispettato — contatta il salone
        fireToast({ msg: err.message, icon: 'alert' });
      } else {
        toastApiError(err, fireToast, t);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ paddingBottom: 30 }}>
      <ClientSubHead brand={brand} title={t('Annulla appuntamento', 'Cancel')} onBack={() => setView('home')} />
      <div style={{ padding: '8px 22px' }}>
        {refusal ? (
          <CallSalon appt={appt} brand={brand} t={t} style={{ marginBottom: 20 }}>{refusal}</CallSalon>
        ) : (
          <div style={{ display: 'flex', gap: 12, padding: 16, background: 'var(--danger-tint)', borderRadius: 'var(--r-md)', marginBottom: 20 }}>
            <Icon name="alert" size={22} color="var(--danger)" />
            <div style={{ fontSize: 14, lineHeight: 1.5, color: 'var(--ink-2)', flex: 1 }}>
              {t('Sei sicura di voler annullare?', 'Are you sure you want to cancel?')}
              {depPaid && ' ' + t(`Sei in tempo: la caparra di ${dep} ti viene restituita.`, `You’re in time: your ${dep} deposit will be refunded.`)}
              {depDue && ' ' + t(`La caparra di ${dep} non sarà più da pagare.`, `You won’t have to pay the ${dep} deposit any more.`)}
            </div>
          </div>
        )}

        {/* appointment summary */}
        <div className="card" style={{ padding: 16, marginBottom: 24, boxShadow: 'none', border: '1px solid var(--hair)' }}>
          <div style={{ fontSize: 17, fontWeight: 700, lineHeight: 1.2 }}>{apptServiceNames(appt, lang)}</div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 16px', marginTop: 12 }}>
            <Meta icon="calendar" text={fmtDayMed(appt.start, lang)} />
            <Meta icon="clock" text={fmtTime(appt.start) + ' · ' + fmtDur(apptMinutes(appt))} />
            {appt.operator?.name && <Meta icon="user" text={appt.operator.name} />}
            {apptPlaceLabel(appt) && <Meta icon="mapPin" text={apptPlaceLabel(appt)} />}
          </div>
          {dm && (
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginTop: 12, padding: '5px 12px', borderRadius: 99, background: 'var(--paper-2)', color: dm.color, fontWeight: 700, fontSize: 12.5 }}>
              <span style={{ width: 7, height: 7, borderRadius: 99, background: dm.dot }} />
              {dm.label}{depAmt > 0 ? ' · ' + fmtEur(depAmt, lang) : ''}
            </div>
          )}
        </div>

        {!refusal && (
          <button className="btn btn--block press" disabled={busy} style={{ background: 'var(--danger)', color: '#fff', opacity: busy ? 0.6 : 1 }} onClick={confirm}>
            {busy ? t('Annullamento…', 'Cancelling…') : t('Sì, annulla', 'Yes, cancel')}
          </button>
        )}
        <button className="btn btn--ghost btn--block press" style={{ marginTop: 10 }} onClick={() => setView('home')}>
          {refusal ? t('Torna alla home', 'Back to home') : t('No, mantieni', 'No, keep it')}
        </button>
      </div>
    </div>
  );
}
