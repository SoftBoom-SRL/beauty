// ShiftDayPanel — «Orario di questo giorno»: il pannellino che si apre dalla
// testata della colonna di un'operatrice (vista giorno) o dalla sua
// sotto-colonna (vista settimana), per chi ha il permesso «team».
// Cambia l'orario solo per quel giorno, la segna a riposo o assente (anche
// malattia), ripristina il turno del pattern; il pattern settimanale resta in
// Staff. Prima per «oggi Anna fa 10–16» bisognava riscrivere il pattern e
// ricordarsi di rimetterlo il giorno dopo.
// Le visite già prenotate non si toccano mai: se restano fuori dal nuovo
// orario il server risponde 409, il pannello lo dice e «Salva comunque»
// riprova con force; le visite restano da spostare a mano.
// `at` = { opId, name, date, x, y }.
// Sedi: `locationId` è la sede dell'agenda (turni e orari di lì); con più sedi,
// per chi gira fra le sedi, si sceglie anche dove vale l'orario del giorno.
import { useEffect, useState } from 'react';
import { Icon, apiErrorText, timeLabel } from '@youty/shared';
import { useEscLayer } from '../../../ui/layers.js';
import { staffDaysApi } from '../../../api/staff.js';
import {
  AVAIL_META, dayLong, dayOverrideBody, dayStatus, dayTextFromWindows, dayViewParams, dayWindowsFromText, inputCss,
  shiftLocationOptions, showShiftLocations,
} from '../../staff/lib.js';
import { isConflict } from '../lib/retry.js';

const ABSENT_TYPES = ['vacation', 'sick', 'holiday', 'training', 'other', 'permit'];
const W = 312;

export default function ShiftDayPanel({ at, t, lang, fireToast, onClose, onChanged, onOpenStaff, locationId = null, locations = [], operatorLocationId = null }) {
  const [day, setDay] = useState(null);         // GET /api/staff/{id}/days/{date}
  const [form, setForm] = useState({ hours: '', brk: '', note: '' });
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(null);   // { msg, retry }
  const [failed, setFailed] = useState(false);
  const [place, setPlace] = useState(null);     // la sede in cui vale l'orario del giorno (null = tutte)
  useEscLayer(true, onClose);
  const view = dayViewParams(locationId);
  const withPlace = showShiftLocations(locations, operatorLocationId);

  useEffect(() => {
    let alive = true;
    staffDaysApi.get(at.opId, at.date, view).then((d) => {
      if (!alive) return;
      setDay(d);
      setPlace(d.location_id ?? null);
      // il modulo parte da quello che vale oggi; a riposo, da quello che prevede il pattern
      setForm({ ...dayTextFromWindows(d.windows.length ? d.windows : d.pattern_windows), note: d.override?.note || '' });
    }).catch((err) => { if (alive) { setFailed(true); fireToast({ msg: apiErrorText(err, t), icon: 'alert' }); } });
    return () => { alive = false; };
  }, [at.opId, at.date]); // eslint-disable-line react-hooks/exhaustive-deps

  /* Una scrittura: al primo 409 si ferma e chiede; «Salva comunque» rimanda
   * la stessa richiesta con force. */
  const run = async (send, done) => {
    if (busy) return;
    setBusy(true);
    try {
      const fresh = await send(false);
      setDay(fresh); setConflict(null); onChanged(); fireToast({ msg: done, icon: 'check' });
    } catch (err) {
      if (isConflict(err)) {
        setConflict({
          msg: apiErrorText(err, t),
          retry: async () => {
            setBusy(true);
            try {
              const fresh = await send(true);
              setDay(fresh); setConflict(null); onChanged(); fireToast({ msg: done, icon: 'check' });
            } catch (e2) { fireToast({ msg: apiErrorText(e2, t), icon: 'alert' }); } finally { setBusy(false); }
          },
        });
      } else {
        fireToast({ msg: apiErrorText(err, t), icon: 'alert' });
      }
    } finally { setBusy(false); }
  };

  const saveHours = () => {
    const parsed = dayWindowsFromText(form.hours, form.brk);
    if (!parsed.ok) {
      const msg = {
        empty: t('Scrivi l’orario (es. 10–16), oppure usa «Riposo».', 'Type the hours (e.g. 10–16), or use “Day off”.'),
        hours: t('Orario non valido: scrivilo come 10–16', 'Invalid hours: write them as 10–16'),
        break: t('Pausa non valida: scrivila come 13–14', 'Invalid break: write it as 13–14'),
        break_out: t('La pausa deve stare dentro l’orario', 'The break must be inside the hours'),
      }[parsed.reason];
      fireToast({ msg, icon: 'alert' });
      return;
    }
    run((force) => staffDaysApi.set(at.opId, at.date, dayOverrideBody(parsed.windows, form.note.trim(), force, withPlace ? place : undefined), view),
      t('Orario salvato solo per questo giorno', 'Hours saved for this day only'));
  };
  const rest = () => run((force) => staffDaysApi.set(at.opId, at.date, dayOverrideBody([], form.note.trim(), force, withPlace ? place : undefined), view),
    t('Riposo segnato per questo giorno', 'Day off set for this day'));
  const absent = (type) => run((force) => staffDaysApi.absence(at.opId, at.date, { type, note: form.note.trim(), force }, view),
    t('Assenza segnata', 'Time off set'));
  const restore = () => run(() => staffDaysApi.clear(at.opId, at.date, view), t('Turno ripristinato', 'Shift restored'));

  const status = dayStatus(day, t, lang);
  const left = Math.max(8, Math.min(at.x, (typeof window !== 'undefined' ? window.innerWidth : 1200) - W - 12));
  const top = Math.max(8, Math.min(at.y, (typeof window !== 'undefined' ? window.innerHeight : 800) - 470));
  const btn = { flex: 1, minWidth: 0, height: 36, padding: '0 8px', boxSizing: 'border-box' };
  const outside = day?.outside_visits || [];

  return (
    <>
      <div onClick={onClose} style={{ position: 'fixed', inset: 0, zIndex: 95 }} />
      <div className="dk-card" role="dialog" aria-label={t('Orario di questo giorno', 'Hours for this day')}
        style={{ position: 'fixed', top, left, zIndex: 96, width: W, maxHeight: 'calc(100vh - 16px)', overflowY: 'auto', boxSizing: 'border-box', padding: 14, boxShadow: 'var(--sh-pop)' }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, marginBottom: 10 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="t-meta">{t('Orario di questo giorno', 'Hours for this day')}</div>
            <div style={{ fontWeight: 700, fontSize: 14.5, marginTop: 2 }}>{at.name}</div>
            <div className="t-sm" style={{ color: 'var(--muted)' }}>{dayLong(at.date, lang)}</div>
          </div>
          <button type="button" className="dk-iconbtn" onClick={onClose} aria-label={t('Chiudi', 'Close')}><Icon name="x" size={16} /></button>
        </div>

        {!day ? (
          failed
            ? <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Non riesco a leggere l’orario di questo giorno.', 'Could not read the hours for this day.')}</div>
            : <div className="skel" style={{ height: 150, borderRadius: 12 }} />
        ) : (
          <>
            {/* che cosa vale adesso */}
            <div data-day-kind={status.kind} style={{ padding: '8px 10px', borderRadius: 10, background: status.kind === 'absent' || status.kind === 'rest' ? 'var(--paper-2)' : 'var(--clay-tint)', fontSize: 12.5, fontWeight: 700, color: status.kind === 'absent' || status.kind === 'rest' ? 'var(--ink-2)' : 'var(--clay-ink)', marginBottom: 10 }}>
              {status.label}
              {day.override && day.pattern_windows.length > 0 && (
                <div className="t-sm" style={{ fontWeight: 500, color: 'var(--muted)', marginTop: 2 }}>
                  {t('Il pattern prevede ', 'The pattern says ')}{day.pattern_windows.map(([a, b]) => `${a}–${b}`).join(' · ')}
                </div>
              )}
            </div>

            {/* visite fuori orario (dopo un salvataggio forzato o un ripristino) */}
            {outside.length > 0 && !conflict && (
              <div style={{ display: 'flex', gap: 6, alignItems: 'flex-start', padding: '8px 10px', borderRadius: 10, background: 'var(--warn-tint)', color: 'var(--warn)', fontSize: 12, fontWeight: 600, marginBottom: 10 }}>
                <Icon name="alert" size={13} color="currentColor" />
                <span>{t('Fuori orario, da spostare: ', 'Outside the hours, to move: ')}{outside.map((v) => `${timeLabel(v.start_min)} ${v.client_name}`.trim()).join(', ')}</span>
              </div>
            )}

            {conflict ? (
              <div style={{ padding: '10px 11px', borderRadius: 10, border: '1px solid var(--warn)', background: 'var(--warn-tint)', marginBottom: 10 }}>
                <div style={{ display: 'flex', gap: 6, alignItems: 'flex-start', color: 'var(--warn)', fontSize: 12.5, fontWeight: 700 }}>
                  <Icon name="alert" size={14} color="currentColor" /><span>{conflict.msg}</span>
                </div>
                <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
                  <button type="button" className="dk-btn dk-btn--ghost" style={btn} onClick={() => setConflict(null)} disabled={busy}>{t('Annulla', 'Cancel')}</button>
                  <button type="button" className="dk-btn dk-btn--clay" style={btn} onClick={conflict.retry} disabled={busy}>{t('Salva comunque', 'Save anyway')}</button>
                </div>
              </div>
            ) : day.out_of_team ? null : (
              <>
                {/* cambia l'orario solo per oggi: come nel pattern, «10–16» e la pausa */}
                <div className="t-sm" style={{ fontWeight: 700, color: 'var(--muted)', margin: '2px 0 6px' }}>{t('Cambia solo per questo giorno', 'Change for this day only')}</div>
                <div style={{ display: 'grid', gridTemplateColumns: '1.3fr 1fr', gap: 6, marginBottom: 6 }}>
                  <input value={form.hours} onChange={(e) => setForm((f) => ({ ...f, hours: e.target.value }))} placeholder="10–16" aria-label={t('Orario', 'Hours')} style={{ ...inputCss, fontSize: 13.5, padding: '8px 10px' }} />
                  <input value={form.brk} onChange={(e) => setForm((f) => ({ ...f, brk: e.target.value }))} placeholder={t('pausa 13–14', 'break 13–14')} aria-label={t('Pausa', 'Break')} style={{ ...inputCss, fontSize: 13.5, padding: '8px 10px' }} />
                </div>
                <input value={form.note} maxLength={255} onChange={(e) => setForm((f) => ({ ...f, note: e.target.value }))} placeholder={t('Motivo (facoltativo)', 'Reason (optional)')} aria-label={t('Motivo', 'Reason')} style={{ ...inputCss, fontSize: 13, padding: '7px 10px', marginBottom: 8 }} />
                {/* dove lavora quel giorno: lì è prenotabile, nelle altre sedi no */}
                {withPlace && (
                  <select value={place ?? ''} onChange={(e) => setPlace(e.target.value ? Number(e.target.value) : null)} aria-label={t('Sede di questo giorno', 'Location for this day')}
                    style={{ ...inputCss, fontSize: 13, padding: '7px 10px', marginBottom: 8 }}>
                    <option value="">{t('In tutte le sue sedi', 'At all her locations')}</option>
                    {shiftLocationOptions(locations, operatorLocationId, place).map((l) => <option key={l.id} value={l.id}>{t('Solo a ', 'Only at ') + l.name}</option>)}
                  </select>
                )}
                <div style={{ display: 'flex', gap: 6, marginBottom: 12 }}>
                  <button type="button" className="dk-btn dk-btn--ghost" style={btn} onClick={rest} disabled={busy}><Icon name="moon" size={14} />{t('Riposo', 'Day off')}</button>
                  <button type="button" className="dk-btn dk-btn--clay" style={btn} onClick={saveHours} disabled={busy}><Icon name="check" size={14} color="#fff" />{t('Salva', 'Save')}</button>
                </div>

                {/* assente tutto il giorno (un'assenza come quelle della scheda Staff) */}
                {!day.absence && (
                  <>
                    <div className="t-sm" style={{ fontWeight: 700, color: 'var(--muted)', marginBottom: 6 }}>{t('Assente tutto il giorno', 'Away all day')}</div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, marginBottom: 10 }}>
                      {ABSENT_TYPES.map((k) => {
                        const meta = AVAIL_META[k];
                        return (
                          <button key={k} type="button" onClick={() => absent(k)} disabled={busy}
                            style={{ display: 'inline-flex', alignItems: 'center', gap: 5, padding: '5px 9px', borderRadius: 99, fontSize: 11.5, fontWeight: 700, cursor: 'pointer', border: '1px solid var(--hair)', background: 'var(--surface)', color: 'var(--ink-2)' }}>
                            <span style={{ width: 7, height: 7, borderRadius: 99, background: meta.c }} />{meta[lang === 'en' ? 'en' : 'it']}
                          </button>
                        );
                      })}
                    </div>
                  </>
                )}
              </>
            )}

            {day.override && !conflict && (
              <button type="button" className="dk-btn dk-btn--ghost" style={{ width: '100%', height: 36, marginBottom: 8 }} onClick={restore} disabled={busy}>
                <Icon name="undo" size={14} />{t('Ripristina il turno del pattern', 'Restore the pattern shift')}
              </button>
            )}
            {day.absence && (
              <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 8 }}>
                {t('L’assenza si modifica o si toglie dal calendario della scheda in Staff.', 'Time off is edited or removed from the calendar in the Staff profile.')}
              </div>
            )}
          </>
        )}

        <button type="button" onClick={() => { onClose(); onOpenStaff(at.opId); }}
          style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: 'transparent', border: 'none', padding: '4px 0', cursor: 'pointer', color: 'var(--clay-ink)', fontWeight: 700, fontSize: 12.5 }}>
          {t('Turni settimanali e assenze in Staff', 'Weekly shifts and time off in Staff')}<Icon name="chevR" size={13} color="var(--clay-ink)" />
        </button>
      </div>
    </>
  );
}
