// BlacklistBox.jsx — la lista nera nella scheda cliente: il riquadro rosso
// quando la cliente c'è (motivo, da quando, «Togli dalla lista nera») e la
// finestra per mettercela col motivo. Il segno lo vede tutto lo staff; lo
// mette e lo toglie chi ha il permesso «clienti». Alla cliente non arriva
// mai: l'app e l'assistente le dicono solo di contattare il salone.
import { useState } from 'react';
import { Icon, fmtDate } from '@youty/shared';
import DkModal from '../../ui/DkModal.jsx';
import { clientsApi } from '../../api/clients.js';
import { blacklistSince } from './helpers.js';

/** Il riquadro, solo se la cliente è in lista nera. */
export function BlacklistBanner({ c, canWrite, onChanged, t, fireToast, toastErr }) {
  const [busy, setBusy] = useState(false);
  if (!c?.blacklisted) return null;
  const remove = async () => {
    setBusy(true);
    try {
      const res = await clientsApi.unblacklist(c.id);
      onChanged(res);
      fireToast({ msg: t(`${c.full_name} tolta dalla lista nera`, `${c.full_name} removed from the blacklist`), icon: 'check' });
    } catch (err) { toastErr(err); } finally { setBusy(false); }
  };
  return (
    <div data-blacklist="" style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '11px 14px', background: 'var(--danger-tint)', border: '1px solid color-mix(in srgb, var(--danger) 30%, transparent)', borderRadius: 12, margin: '-6px 0 18px' }}>
      <Icon name="lock" size={18} color="var(--danger)" />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--danger)' }}>{t('In lista nera', 'Blacklisted')}</div>
        <div className="t-sm" style={{ color: 'var(--ink-2)', marginTop: 1 }}>
          {[c.blacklist_reason, blacklistSince(c, t, (d) => t(fmtDate(d, 'it', { weekday: false }), fmtDate(d, 'en', { weekday: false })))].filter(Boolean).join(' · ')}
        </div>
        <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 1 }}>
          {t('Dall’app e dall’assistente non può prenotare né mettersi in lista d’attesa; dall’agenda sì, dopo una conferma.', 'She can’t book or join the waiting list from the app or the assistant; from the agenda you can, after confirming.')}
        </div>
      </div>
      {canWrite && (
        <button className="dk-btn dk-btn--ghost" disabled={busy} style={{ height: 34, fontSize: 12.5, flexShrink: 0 }} onClick={remove}>
          {t('Togli dalla lista nera', 'Remove from blacklist')}
        </button>
      )}
    </div>
  );
}

/** La finestra per metterla in lista nera, col motivo (facoltativo, interno). */
export function BlacklistModal({ c, open, onClose, onChanged, t, fireToast, toastErr }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const res = await clientsApi.blacklist(c.id, reason.trim());
      onChanged(res);
      fireToast({ msg: t(`${c.full_name} in lista nera`, `${c.full_name} blacklisted`), icon: 'check' });
      setReason('');
      onClose();
    } catch (err) { toastErr(err); } finally { setBusy(false); }
  };
  return (
    <DkModal open={open} onClose={() => { if (!busy) onClose(); }} width={440}
      title={t('Mettere in lista nera?', 'Blacklist this client?')} sub={c?.full_name}
      foot={(
        <>
          <button className="dk-btn dk-btn--ghost" onClick={onClose} disabled={busy}>{t('Annulla', 'Cancel')}</button>
          <button className="dk-btn dk-btn--danger" onClick={save} disabled={busy}>{t('Metti in lista nera', 'Blacklist')}</button>
        </>
      )}>
      <div className="t-body" style={{ color: 'var(--ink-2)', marginBottom: 12 }}>
        {t('Non potrà più prenotare né mettersi in lista d’attesa dall’app o dall’assistente: le diranno di contattare il salone. Dall’agenda la potrai ancora prenotare.', 'She won’t be able to book or join the waiting list from the app or the assistant: they will tell her to contact the salon. You can still book her from the agenda.')}
      </div>
      <label className="t-meta" htmlFor="blacklist-reason" style={{ display: 'block', marginBottom: 6 }}>{t('Motivo (solo per lo staff)', 'Reason (staff only)')}</label>
      <textarea id="blacklist-reason" value={reason} maxLength={255} rows={2} onChange={(e) => setReason(e.target.value)}
        placeholder={t('Es. tre no-show senza avvisare', 'E.g. three no-shows without notice')}
        style={{ width: '100%', border: '1px solid var(--hair)', borderRadius: 12, padding: '10px 12px', fontSize: 13.5, fontFamily: 'var(--sans)', resize: 'vertical', outline: 'none', boxSizing: 'border-box', background: 'var(--surface)' }} />
    </DkModal>
  );
}
