// StepDone.jsx — prenotato: la conferma, e la caparra se il salone la chiede.
import { Icon, fmtEur, minutesOfDay, timeLabel } from '@youty/shared';
import { DepositDue } from '../../components/DepositDue.jsx';
import { SuccessScreen } from '../../components/SuccessScreen.jsx';
import { apptPlaceLabel, apptServiceNames, whereItIs } from '../../lib/appointments.js';
import { fmtDayMed } from '../../lib/dates.js';

export function renderDone(p) {
  const { t, lang, brand, setView, fireToast, booked, alreadyBooked } = p;
  const dep = Number(booked.deposit_amount || 0);
  const depRequired = booked.deposit_status === 'required' && dep > 0;
  const day = fmtDayMed(booked.start, lang);
  const time = timeLabel(minutesOfDay(booked.start));
  // Stava prenotando ancora, e quella di prima, rimasta senza risposta, c'era (bookOnce.js).
  const what = apptServiceNames(booked, lang);
  const [title, text] = alreadyBooked
    ? [t('Hai già prenotato', 'You are already booked'),
      t(`La prenotazione di prima era arrivata: ${what}, ${day} alle ${time}. Per un altro orario spostala dalle tue prenotazioni.`,
        `Your previous booking got through: ${what}, ${day} at ${time}. To change the time, move it from your bookings.`)]
    // «Confermato» sopra e «Per confermare serve una caparra» sotto si smentivano (12-10).
    : depRequired
      ? [t('Quasi fatto!', 'Almost there!'),
        t(`Ti teniamo il posto per ${day} alle ${time}.`, `We’re holding your spot on ${day} at ${time}.`)]
      : [t('Fatto!', 'All set!'),
        t(`Appuntamento confermato per ${day} alle ${time}.`, `Appointment confirmed for ${day} at ${time}.`) + ' ' + whereItIs(booked, t)];
  return (
    <SuccessScreen brand={brand} title={title} text={text}>
      {/* con più sedi: in quale, con l'indirizzo (la manda il server) */}
      {apptPlaceLabel(booked) && (
        <div className="t-sm" style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 12, color: 'var(--ink-2)', fontWeight: 600 }}>
          <Icon name="mapPin" size={15} color="var(--brand-ink)" />
          {apptPlaceLabel(booked)}
        </div>
      )}
      {depRequired && (
        <div style={{ maxWidth: 340, width: '100%', textAlign: 'left' }}>
          <div style={{ display: 'flex', gap: 12, padding: 15, background: 'var(--brand-tint)', borderRadius: 'var(--r-md)', marginTop: 18 }}>
            <Icon name="coupon" size={20} color="var(--brand-ink)" />
            <div style={{ fontSize: 13.5, lineHeight: 1.5, color: 'var(--ink-2)' }}>
              {t(`Per confermare serve una caparra di ${fmtEur(dep, lang)}, che verrà scalata dal totale.`,
                `To confirm we need a ${fmtEur(dep, lang)} deposit, which is deducted from the total.`)}
            </div>
          </div>
          {/* pagamento subito: il link è già pronto se il salone incassa online */}
          <DepositDue appt={booked} t={t} lang={lang} fireToast={fireToast} />
        </div>
      )}
      {booked.deposit_status === 'paid' && dep > 0 && (
        <div className="t-sm" style={{ color: 'var(--ok)', marginTop: 14, fontWeight: 700 }}>
          {t(`Deposito di ${fmtEur(dep, lang)} versato`, `${fmtEur(dep, lang)} deposit paid`)}
        </div>
      )}
      {alreadyBooked && (
        <button className="btn btn--brand press" style={{ marginTop: 26 }} onClick={() => setView('prenotazioni')}>{t('Le tue prenotazioni', 'Your bookings')}</button>
      )}
      <button className={alreadyBooked ? 'btn btn--ghost press' : 'btn btn--brand press'} style={{ marginTop: alreadyBooked ? 10 : 26 }} onClick={() => setView('home')}>{t('Torna alla home', 'Back to home')}</button>
    </SuccessScreen>
  );
}
