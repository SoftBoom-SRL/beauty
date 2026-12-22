// NoRolePage — chi è entrata, ma in questo salone non ha un ruolo e non ne è
// titolare: «Accedi con Yourang» porta nel team così, e il ruolo lo dà chi
// gestisce il salone. Il server risponde 403 a tutto quello che non riguarda la
// sessione: qui si dice che cosa manca, invece di aprire una dashboard vuota con
// un errore per ogni chiamata (04-14 della revisione del 22/12/2026).
import { useEffect, useState } from 'react';
import { ApiError, staffAuth, useT } from '@youty/shared';
import { staffAccountApi } from './api/team.js';
import { hasManySalons, switchSalonBody } from './app/locationAccess.js';

export default function NoRolePage({ session }) {
  const { t } = useT();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);

  // chi lavora anche in un altro salone non resta fermo qui
  const [others, setOthers] = useState([]);
  useEffect(() => {
    if (!hasManySalons(session)) return;
    staffAccountApi.salons().then((list) => setOthers(list.filter((s) => !s.current))).catch(() => {});
  }, [session]);

  // Il ruolo viaggia con la sessione: rinnovata, se intanto è arrivato, App.jsx
  // apre la dashboard da sé.
  const check = async () => {
    setBusy(true); setNote(null);
    const renewed = await staffAuth.refresh();
    setNote(renewed ? t('Ancora nessun ruolo: riprova quando te l’hanno dato.', 'Still no role: try again once you have been given one.')
      : t('Impossibile contattare il server', 'Cannot reach the server'));
    setBusy(false);
  };
  const enter = async (salon) => {
    setBusy(true); setNote(null);
    try {
      staffAuth.applySession(await staffAccountApi.switchSalon(switchSalonBody(session, salon.id)));
    } catch (err) {
      setNote(err instanceof ApiError ? err.message : t('Impossibile contattare il server', 'Cannot reach the server'));
      setBusy(false);
    }
  };

  return (
    <div className="dk-root" style={{ display: 'flex' }}>
      <div className="dk-login">
        <div style={{ display: 'flex', alignItems: 'center', gap: 9, marginBottom: 22, justifyContent: 'center' }}>
          <b style={{ fontSize: 26, fontWeight: 800, letterSpacing: '-0.025em', color: 'var(--ink)' }}>youty</b>
          <span style={{ width: 8, height: 8, borderRadius: 99, background: 'var(--clay)' }} />
        </div>
        <div className="dk-card" style={{ padding: 28 }} data-no-role>
          <div className="t-title" style={{ marginBottom: 6 }}>{t('Ti manca un ruolo', 'You need a role')}</div>
          <div className="t-body" style={{ color: 'var(--muted)', marginBottom: 18, lineHeight: 1.5 }}>
            {t('L’accesso con ', 'You are signed in as ')}<b style={{ color: 'var(--ink)' }}>{session.user?.email}</b>
            {t(' è riuscito, ma in ', ', but in ')}<b style={{ color: 'var(--ink)' }}>{session.salon?.name}</b>
            {t(' non hai ancora un ruolo, e senza non si apre niente. Chiedilo a chi gestisce il salone: te lo dà da Impostazioni › Membri del team.',
              ' you have no role yet, and nothing opens without one. Ask whoever runs the salon: they can give you one from Settings › Team members.')}
          </div>
          {note && <div role="status" className="t-sm" style={{ color: 'var(--ink-2)', background: 'var(--surface-2)', borderRadius: 10, padding: '10px 12px', marginBottom: 14 }}>{note}</div>}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
            <button type="button" data-check className="dk-btn dk-btn--clay" disabled={busy} onClick={check}>
              {busy ? t('Un momento…', 'One moment…') : t('Ho il ruolo: ricontrolla', 'I have a role: check again')}
            </button>
            {others.map((s) => (
              <button key={s.id} type="button" data-salon={s.id} className="dk-btn dk-btn--ghost" disabled={busy} onClick={() => enter(s)}>
                {t(`Entra in ${s.name}`, `Go to ${s.name}`)}
              </button>
            ))}
            <button type="button" data-logout className="dk-btn dk-btn--ghost" onClick={() => staffAuth.logout()}>{t('Esci', 'Log out')}</button>
          </div>
        </div>
      </div>
    </div>
  );
}
