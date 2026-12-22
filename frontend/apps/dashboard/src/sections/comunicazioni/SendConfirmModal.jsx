// SendConfirmModal.jsx — confirm dialog for POST /api/marketing/communications/{id}/send.
// Sends now, or schedules (optional scheduled_at): either way the event is queued in the
// outbox and the actual WhatsApp delivery is handled by Yourang.
import React, { useEffect, useState } from 'react';
import { Icon, toastApiError } from '@youty/shared';
import { DkModal } from '../../ui/index.js';
import { useDash } from '../../ctx.jsx';
import { audienceSummary, dtLocalToIso, isPastSchedule, isoToDtLocal, nowDtLocal, recipientsText, sentMessage } from './helpers.js';
import { communicationsApi } from '../../api/marketing.js';

const inputCss = {
  border: '1px solid var(--hair)', borderRadius: 9, outline: 'none', fontSize: 14,
  padding: '10px 12px', fontFamily: 'var(--sans)', background: 'var(--surface)',
  width: '100%', boxSizing: 'border-box',
};

/* `edits`: le modifiche a una campagna programmata, da salvare con l'invio (`comm`
 * le ha già dentro). Chiudendo la finestra resta programmata com'era. */
export default function SendConfirmModal({ comm, edits, onClose, onSent }) {
  const { t, clientCategories, fireToast } = useDash();
  const [mode, setMode] = useState(comm.scheduled_at ? 'schedule' : 'now'); // 'now' | 'schedule'
  const [when, setWhen] = useState(isoToDtLocal(comm.scheduled_at));
  const [sending, setSending] = useState(false);
  // Quante la riceverebbero (null = non si sa ancora, o la lettura è caduta: con
  // zero destinatarie l'invio lo rifiuta comunque il server).
  const [count, setCount] = useState(null);
  useEffect(() => {
    let live = true;
    communicationsApi.recipients({ audience_type: comm.audience_type, audience: comm.audience || [] })
      .then((c) => { if (live) setCount(c); }).catch(() => {});
    return () => { live = false; };
  }, [comm]);
  const nobody = !!count && !count.recipients;

  // Mai una data passata: la bozza riaperta con la data di un mese fa partiva
  // «Programmata» per sempre (07-14). Il server la rifiuta; qui si vede prima.
  const past = mode === 'schedule' && isPastSchedule(when);
  const canConfirm = !nobody && (mode === 'now' || (!!when && !past));

  const confirm = async () => {
    if (!canConfirm || sending) return;
    setSending(true);
    try {
      // `null` = adesso, anche se sulla campagna è salvata una data.
      const body = { scheduled_at: mode === 'schedule' ? dtLocalToIso(when) : null };
      const updated = await communicationsApi.send(comm.id, edits ? { ...body, edits } : body);
      fireToast({ msg: sentMessage(updated, t), icon: 'check' });
      onSent(updated);
    } catch (err) {
      toastApiError(err, fireToast, t);
      setSending(false);
    }
  };

  const modes = [
    { key: 'now', label: t('Invia subito', 'Send now'), icon: 'send' },
    { key: 'schedule', label: t('Programma invio', 'Schedule'), icon: 'clock' },
  ];

  return (
    <DkModal
      open
      onClose={onClose}
      width={480}
      title={t('Invia comunicazione', 'Send communication')}
      sub={comm.title}
      foot={
        <React.Fragment>
          <button className="dk-btn dk-btn--ghost" onClick={onClose}>{t('Annulla', 'Cancel')}</button>
          <button className="dk-btn dk-btn--clay" disabled={!canConfirm || sending} onClick={confirm}>
            <Icon name="send" size={16} color="#fff" />
            {mode === 'schedule' ? t('Programma', 'Schedule') : t('Invia ora', 'Send now')}
          </button>
        </React.Fragment>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 14 }}>
        {modes.map((m) => {
          const on = mode === m.key;
          return (
            <button key={m.key} onClick={() => setMode(m.key)} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '11px 13px', borderRadius: 10, cursor: 'pointer', textAlign: 'left', border: '1px solid ' + (on ? 'var(--clay)' : 'var(--hair)'), background: on ? 'var(--clay-tint)' : 'var(--surface)' }}>
              <span style={{ width: 16, height: 16, borderRadius: 99, border: '1.8px solid ' + (on ? 'var(--clay)' : 'var(--faint)'), background: on ? 'var(--clay)' : 'transparent', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
                {on && <Icon name="check" size={10} color="#fff" stroke={2.6} />}
              </span>
              <Icon name={m.icon} size={16} color={on ? 'var(--clay-ink)' : 'var(--muted)'} />
              <span style={{ fontWeight: 700, fontSize: 13.5, color: on ? 'var(--clay-ink)' : 'var(--ink)' }}>{m.label}</span>
            </button>
          );
        })}
      </div>

      {mode === 'schedule' && (
        <div style={{ marginBottom: 14 }}>
          <div className="t-meta" style={{ marginBottom: 5 }}>{t('Data e ora', 'Date & time')}</div>
          <input type="datetime-local" min={nowDtLocal()} value={when} onChange={(e) => setWhen(e.target.value)} style={inputCss} />
          {past && (
            <div className="t-sm" style={{ color: 'var(--danger)', fontWeight: 600, marginTop: 6 }}>
              {t('La data è già passata: scegline una futura oppure invia subito.', 'That date has passed: pick a future one or send now.')}
            </div>
          )}
          <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 6 }}>
            {t('Es. la mattina di un cambio stagione o di un lancio.', 'E.g. the morning of a season change or a launch.')}
          </div>
        </div>
      )}

      <div data-recipients style={{ display: 'flex', alignItems: 'flex-start', gap: 8, padding: '11px 13px', background: nobody ? 'var(--warn-tint)' : 'var(--surface-2)', borderRadius: 12, marginBottom: 10 }}>
        <Icon name={nobody ? 'alert' : 'clients'} size={15} color={nobody ? 'var(--warn)' : 'var(--muted)'} />
        <span className="t-sm" style={{ color: 'var(--ink-2)', lineHeight: 1.45 }}>
          {t('Destinatari', 'Recipients')}: <b>{audienceSummary(comm, clientCategories, t)}</b>
          {' — '}{recipientsText(count, t)}.
        </span>
      </div>

      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, padding: '11px 13px', background: 'var(--clay-tint)', borderRadius: 12 }}>
        <Icon name="whatsapp" size={15} color="var(--clay-ink)" />
        <span className="t-sm" style={{ color: 'var(--clay-ink)', lineHeight: 1.45 }}>
          {t('L’invio su WhatsApp lo fa Yourang, che riceve questo testo e la lingua preferita di ogni cliente.',
             'Yourang delivers it on WhatsApp: it gets this text and each client’s preferred language.')}
        </span>
      </div>
    </DkModal>
  );
}
