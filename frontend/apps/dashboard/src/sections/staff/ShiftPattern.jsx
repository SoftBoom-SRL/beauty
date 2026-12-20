// ShiftPattern — recurring weekly shift editor (port of the "Pattern settimanale
// ricorrente" card in prototype DkStaffPage). Times are edited as "9–19" text and
// converted to minutes-from-midnight (WeeklyShiftIn) on save; multi-week rotation
// maps to week_index + operator.cycle_weeks.
// Con più sedi, per chi gira fra le sedi, ogni giorno dice anche DOVE lavora
// (`loc`): lì è prenotabile in quel giorno, nelle altre sedi no. Un giorno con
// fasce in sedi diverse (via API) è «più sedi»: si legge, non si cambia, e al
// salvataggio torna com'era (lib.js, `rows`).
import React from 'react';
import { Icon } from '@youty/shared';
import {
  WEEKDAYS, currentWeekIndex, emptyWeek, inputCss, isMixedDay, mixedDayLabel, shiftDayLocked, shiftLocationOptions, showShiftLocations,
} from './lib.js';

export default function ShiftPattern({ weeks, setWeeks, onSave, saving, canEdit, t, locations = [], operatorLocationId = null }) {
  const dayInput = { ...inputCss, padding: '8px 11px' };
  const curIdx = currentWeekIndex(weeks.length);
  const withLoc = showShiftLocations(locations, operatorLocationId, weeks);
  // i giorni legati a una sede che chi guarda non vede restano come sono
  const locked = (d) => shiftDayLocked(d, locations);
  const anyLocked = weeks.some((w) => w.days.some(locked));
  const lockedTitle = t('Vale in una sede a cui non hai accesso', 'Applies at a location you cannot access');
  const anyMixed = weeks.some((w) => w.days.some(isMixedDay));
  const mixedTitle = t('Fasce in sedi diverse: qui non si cambiano, al salvataggio restano come sono',
    'Ranges at different locations: they cannot be changed here and stay as they are when saving');

  const setDayField = (wi, di, field, v) => setWeeks(weeks.map((w, j) => (
    j === wi ? { ...w, days: w.days.map((d, k) => (k === di ? { ...d, [field]: v } : d)) } : w
  )));
  const addWeek = () => setWeeks([...weeks, emptyWeek()]);
  const removeWeek = (wi) => setWeeks(weeks.filter((_, j) => j !== wi));

  return (
    <div className="dk-card" style={{ padding: 20 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 4 }}>
        <div className="t-meta">{t('Pattern settimanale ricorrente', 'Recurring weekly pattern')}</div>
        <span className="t-sm" style={{ color: 'var(--muted-2)', fontWeight: 600 }}>
          {weeks.length > 1 ? t('rotazione di ' + weeks.length + ' settimane', weeks.length + '-week rotation') : t('valido ogni settimana', 'applies every week')}
        </span>
      </div>
      <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 16 }}>
        {t('Orario e pausa per ogni giorno (es. 9–19 e 13–14; vuoto = riposo). Aggiungi più settimane per una rotazione; le eccezioni (ferie, festività) si impostano nel calendario sotto.',
           'Hours and break for each day (e.g. 9–19 and 13–14; empty = day off). Add more weeks for a rotation; exceptions (vacation, holidays) are set in the calendar below.')}
        {withLoc && ' ' + t('La sede dice dove lavora quel giorno: lì si prenota con lei, nelle altre sedi no. «Tutte le sedi» = dove lavora di solito.',
          'The location says where she works that day: she can be booked there, not at the other locations. “All locations” = wherever she usually works.')}
        {canEdit && anyLocked && ' ' + t('I giorni in grigio valgono in sedi a cui non hai accesso: li cambia chi vede quelle sedi.',
          'Greyed-out days apply at locations you cannot access: whoever sees those locations can change them.')}
        {anyMixed && ' ' + t('I giorni su «più sedi» hanno fasce in sedi diverse: l\'editor ha una sede per giorno, quindi qui non si cambiano e al salvataggio restano come sono.',
          'Days on “several locations” have ranges at different locations: the editor has one location per day, so they cannot be changed here and stay as they are when saving.')}
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {weeks.map((w, wi) => (
          <div key={wi} style={{ border: '1px solid ' + (weeks.length > 1 && wi === curIdx ? 'var(--clay)' : 'var(--hair)'), borderRadius: 12, padding: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
              <span style={{ fontWeight: 700, fontSize: 13.5, color: 'var(--clay-ink)' }}>
                {weeks.length > 1 ? t('Settimana ' + (wi + 1), 'Week ' + (wi + 1)) : t('Ogni settimana', 'Every week')}
              </span>
              {weeks.length > 1 && wi === curIdx && (
                <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '3px 9px', borderRadius: 99 }}>
                  {t('settimana corrente', 'current week')}
                </span>
              )}
              <span style={{ flex: 1 }} />
              {canEdit && weeks.length > 1 && !w.days.some((d) => locked(d) || isMixedDay(d)) && (
                <button className="dk-iconbtn" style={{ width: 28, height: 28, borderRadius: 8 }} onClick={() => removeWeek(wi)} title={t('Rimuovi settimana', 'Remove week')}>
                  <Icon name="x" size={13} color="var(--muted)" />
                </button>
              )}
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: withLoc ? '46px 1fr 1fr 1.1fr' : '46px 1fr 1fr', gap: '8px 10px', alignItems: 'center' }}>
              <span className="t-meta" />
              <span className="t-meta">{t('Orario', 'Hours')}</span>
              <span className="t-meta">{t('Pausa', 'Break')}</span>
              {withLoc && <span className="t-meta">{t('Sede', 'Location')}</span>}
              {w.days.map((d, di) => (isMixedDay(d) ? (
                <React.Fragment key={di}>
                  <span style={{ fontWeight: 700, fontSize: 13, color: 'var(--ink-2)' }}>{t(WEEKDAYS[di][0], WEEKDAYS[di][1])}</span>
                  <span className="t-sm" title={mixedTitle}
                    style={{ gridColumn: withLoc ? 'span 3' : 'span 2', padding: '8px 11px', borderRadius: 9, border: '1px dashed var(--hair)', background: 'var(--paper-2)', color: 'var(--ink-2)' }}>
                    {mixedDayLabel(d, locations, t)}
                    <span style={{ color: 'var(--muted)', fontWeight: 700 }}> · {t('più sedi', 'several locations')}</span>
                  </span>
                </React.Fragment>
              ) : (
                <React.Fragment key={di}>
                  <span style={{ fontWeight: 700, fontSize: 13, color: 'var(--ink-2)' }}>{t(WEEKDAYS[di][0], WEEKDAYS[di][1])}</span>
                  <input value={d.hours} disabled={!canEdit || locked(d)} title={locked(d) ? lockedTitle : undefined} onChange={(e) => setDayField(wi, di, 'hours', e.target.value)} placeholder={t('9–19 o riposo', '9–19 or off')} style={dayInput} />
                  <input value={d.brk} disabled={!canEdit || locked(d)} title={locked(d) ? lockedTitle : undefined} onChange={(e) => setDayField(wi, di, 'brk', e.target.value)} placeholder={t('es. 13–14', 'e.g. 13–14')} style={dayInput} />
                  {withLoc && (locked(d) ? (
                    <span className="t-sm" style={{ color: 'var(--muted)' }}>{t('Altra sede', 'Other location')}</span>
                  ) : (
                    <select value={d.loc ?? ''} disabled={!canEdit} aria-label={t('Sede', 'Location') + ' · ' + t(WEEKDAYS[di][0], WEEKDAYS[di][1])}
                      onChange={(e) => setDayField(wi, di, 'loc', e.target.value ? Number(e.target.value) : null)} style={{ ...dayInput, minWidth: 0 }}>
                      <option value="">{t('Tutte le sedi', 'All locations')}</option>
                      {shiftLocationOptions(locations, operatorLocationId, d.loc).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                    </select>
                  ))}
                </React.Fragment>
              )))}
            </div>
          </div>
        ))}
      </div>

      {canEdit && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 14 }}>
          <button onClick={addWeek} style={{ display: 'inline-flex', alignItems: 'center', gap: 7, padding: '9px 14px', borderRadius: 9, border: '1px dashed var(--hair)', background: 'var(--surface)', cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--clay-ink)' }}>
            <Icon name="plus" size={15} color="var(--clay-ink)" />{t('Aggiungi settimana', 'Add week')}
          </button>
          <span style={{ flex: 1 }} />
          <button className="dk-btn dk-btn--clay" onClick={onSave} disabled={saving} style={{ height: 40, opacity: saving ? 0.6 : 1 }}>
            <Icon name="check" size={15} color="#fff" />{saving ? t('Salvataggio…', 'Saving…') : t('Salva turni', 'Save shifts')}
          </button>
        </div>
      )}
    </div>
  );
}
