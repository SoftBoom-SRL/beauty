// LocationsPage.jsx — sedi CRUD on /api/core/locations.
// Reads: any staff. Writes: owner-only (lock state otherwise).
// Eliminare una sede che ha già visite o vendite la chiude (il server lo dice
// con `closed`): esce da ogni scelta, tiene la sua storia e si può riaprire da
// qui sotto. Se non si può (ultima sede, operatrici o visite da fare lì…)
// risponde 400 col motivo, mostrato nel toast.
// Con più sedi, ogni sede segue gli orari di apertura del salone o ha i suoi
// (`opening_hours_week`, logica in locationHours.js).
import React, { useCallback, useEffect, useState } from 'react';
import { Icon, PhoneInput, salonTzOpts, toastApiError } from '@youty/shared';
import DkModal from '../../ui/DkModal.jsx';
import DkConfirm from '../../ui/DkConfirm.jsx';
import DkSeg from '../../ui/DkSeg.jsx';
import { useDash } from '../../ctx.jsx';
import { inputCss, LockNote } from './lib.jsx';
import { hoursTexts, locationHoursPayload, showLocationHours } from './locationHours.js';
import { WEEKDAYS } from '../staff/lib.js';
import { locationsApi } from '../../api/core.js';

export default function LocationsPage({ onBack }) {
  const { t, lang, session, reload, fireToast, settings } = useDash();
  const isOwner = !!session?.is_owner;
  const [list, setList] = useState(null); // null = loading
  const [edit, setEdit] = useState(null); // draft {id?, name, address, phone, is_default, bookable_online, hoursMode, hoursTexts}
  const [saving, setSaving] = useState(false);
  /* La bozza parte dagli orari della sede, o da quelli del salone da adattare. */
  const startEdit = (loc) => setEdit({
    ...loc,
    hoursMode: loc.opening_hours_week ? 'own' : 'salon',
    hoursTexts: hoursTexts(loc.opening_hours_week || settings?.opening_hours_week || {}),
  });
  const open = (list || []).filter((l) => !l.closed_at);
  const closed = (list || []).filter((l) => l.closed_at);
  const withHours = !!edit && showLocationHours(open, edit);
  // La predefinita di adesso, se la bozza le sta togliendo il posto.
  const main = open.find((l) => l.is_default) || open[0];
  const replaced = edit?.is_default && main && main.id !== edit.id ? main : null;

  const load = useCallback(async () => {
    try { setList(await locationsApi.list({ closed: true })); }
    catch (err) { toastApiError(err, fireToast, t); setList([]); }
  }, [fireToast, t]);
  useEffect(() => { load(); }, [load]);

  const save = async () => {
    if (!edit || saving) return;
    const payload = {
      name: edit.name.trim(), address: edit.address || '', phone: edit.phone || '', is_default: !!edit.is_default,
      bookable_online: !!edit.bookable_online,
    };
    if (!payload.name) return;
    // gli orari si mandano solo se la scelta c'è: senza, restano com'erano
    if (withHours) {
      try { payload.opening_hours_week = locationHoursPayload(edit.hoursMode, edit.hoursTexts, t); }
      catch (err) { fireToast({ msg: err.message, icon: 'alert' }); return; }
    }
    setSaving(true);
    try {
      if (edit.id) await locationsApi.update(edit.id, payload);
      else await locationsApi.create(payload);
      await Promise.all([load(), reload.salon()]);
      setEdit(null);
      fireToast({ msg: t('Sede salvata', 'Location saved'), icon: 'check' });
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setSaving(false); }
  };

  // Partiva al primo clic: si chiede prima.
  const [confirmDel, setConfirmDel] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const del = async () => {
    const target = confirmDel;
    if (!target || deleting) return;
    setDeleting(true);
    try {
      const res = await locationsApi.remove(target.id);
      await Promise.all([load(), reload.salon()]);
      setEdit(null);
      setConfirmDel(null);
      fireToast(res?.closed
        ? { msg: t('Sede chiusa: la sua storia resta nei conti', 'Location closed: its history stays in the books'), icon: 'check' }
        : { msg: t('Sede eliminata', 'Location deleted'), icon: 'x' });
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setDeleting(false); }
  };

  const [reopening, setReopening] = useState(null); // id della sede che si sta riaprendo
  const reopen = async (loc) => {
    if (reopening) return;
    setReopening(loc.id);
    try {
      await locationsApi.reopen(loc.id);
      await Promise.all([load(), reload.salon()]);
      fireToast({ msg: t(`${loc.name} riaperta`, `${loc.name} reopened`), icon: 'check' });
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setReopening(null); }
  };

  return (
    <div className="dk-page" style={{ maxWidth: 760 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 18 }}>
        <button className="dk-iconbtn" aria-label={t('Indietro', 'Back')} onClick={onBack} style={{ width: 38, height: 38, borderRadius: 10, display: 'grid', placeItems: 'center', border: '1px solid var(--hair)', background: 'var(--surface)' }}><Icon name="chevL" size={18} /></button>
        <div style={{ flex: 1 }}>
          <div style={{ fontFamily: 'var(--serif)', fontSize: 26, fontWeight: 500 }}>{t('Sedi', 'Locations')}</div>
          <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>{t('Le sedi del salone. La sede predefinita è usata dove non specificato.', 'Your salon locations. The default one is used where not specified.')}</div>
        </div>
        {isOwner && (
          <button className="dk-btn dk-btn--clay" onClick={() => startEdit({ name: '', address: '', phone: '', is_default: false, bookable_online: false, opening_hours_week: null })}>
            <Icon name="plus" size={16} color="#fff" />{t('Nuova sede', 'New location')}
          </button>
        )}
      </div>

      {!isOwner && <div style={{ marginBottom: 14 }}><LockNote t={t} msg={t('Solo il titolare può modificare le sedi.', 'Only the owner can edit locations.')} /></div>}

      {list === null ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {[0, 1].map((i) => <div key={i} className="skel" style={{ height: 72, borderRadius: 14 }} />)}
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {open.map((l) => (
            <div key={l.id} className="dk-card dk-row" onClick={isOwner ? () => startEdit(l) : undefined}
              style={{ display: 'flex', alignItems: 'center', gap: 13, padding: '15px 17px', boxShadow: 'none', border: '1px solid var(--hair)', cursor: isOwner ? 'pointer' : 'default' }}>
              <div style={{ width: 40, height: 40, borderRadius: 11, background: 'var(--clay-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}><Icon name="mapPin" size={18} color="var(--clay-ink)" /></div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontWeight: 700, fontSize: 14.5 }}>{l.name}</span>
                  {l.is_default && <span style={{ fontSize: 10, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '1px 8px', borderRadius: 99 }}>{t('predefinita', 'default')}</span>}
                  {!l.is_default && l.bookable_online && <span style={{ fontSize: 10, fontWeight: 700, color: 'var(--muted)', background: 'var(--surface-2)', padding: '1px 8px', borderRadius: 99 }}>{t('prenotabile in app', 'bookable in app')}</span>}
                  {l.opening_hours_week && <span style={{ fontSize: 10, fontWeight: 700, color: 'var(--muted)', background: 'var(--surface-2)', padding: '1px 8px', borderRadius: 99 }}>{t('orari propri', 'own hours')}</span>}
                </div>
                <div className="t-sm" style={{ color: 'var(--muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {[l.address, l.phone].filter(Boolean).join(' · ') || t('Nessun dettaglio', 'No details')}
                </div>
              </div>
              {isOwner && <Icon name="chevR" size={15} color="var(--faint)" />}
            </div>
          ))}
          {!open.length && <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '10px 2px' }}>{t('Nessuna sede.', 'No locations.')}</div>}
          {closed.length > 0 && (
            <div data-closed-locations style={{ marginTop: 14 }}>
              <div className="t-meta" style={{ marginBottom: 4 }}>{t('Sedi chiuse', 'Closed locations')}</div>
              <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 10 }}>
                {t('Non si scelgono più, ma visite e incassi restano loro: in Cassa e in Analisi si possono ancora guardare.',
                  'They can no longer be picked, but their visits and takings stay theirs: you can still view them in the Register and in Insights.')}
              </div>
              {closed.map((l) => (
                <div key={l.id} data-closed-location={l.id} style={{ display: 'flex', alignItems: 'center', gap: 13, padding: '11px 17px', border: '1px dashed var(--hair)', borderRadius: 14, marginBottom: 8 }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 700, fontSize: 14, color: 'var(--ink-2)' }}>{l.name}</div>
                    <div className="t-sm" style={{ color: 'var(--muted)' }}>
                      {t('chiusa il ', 'closed on ') + new Date(l.closed_at).toLocaleDateString(lang === 'en' ? 'en-GB' : 'it-IT', salonTzOpts())}
                    </div>
                  </div>
                  {isOwner && (
                    <button type="button" className="dk-btn dk-btn--ghost" disabled={reopening === l.id} onClick={() => reopen(l)} style={{ padding: '6px 12px', fontSize: 12.5 }}>
                      {t('Riapri', 'Reopen')}
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {edit && (
        <DkModal open onClose={() => setEdit(null)} width={440}
          title={edit.id ? t('Modifica sede', 'Edit location') : t('Nuova sede', 'New location')}
          foot={<React.Fragment>
            {edit.id && <button className="dk-btn dk-btn--ghost" style={{ color: 'var(--danger)', borderColor: 'color-mix(in srgb, var(--danger) 40%, var(--hair))', marginRight: 'auto' }} onClick={() => setConfirmDel(edit)}><Icon name="x" size={16} color="var(--danger)" />{t('Elimina', 'Delete')}</button>}
            <button className="dk-btn dk-btn--ghost" onClick={() => setEdit(null)}>{t('Annulla', 'Cancel')}</button>
            <button className="dk-btn dk-btn--clay" disabled={!edit.name.trim() || saving} onClick={save}><Icon name="check" size={17} color="#fff" />{t('Salva', 'Save')}</button>
          </React.Fragment>}>
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Nome sede', 'Location name')}</div>
          <input value={edit.name} maxLength={120} autoFocus onChange={(e) => setEdit((d) => ({ ...d, name: e.target.value }))} placeholder={t('es. Firenze centro', 'e.g. Downtown')} style={{ ...inputCss, width: '100%', boxSizing: 'border-box', marginBottom: 14 }} />
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Indirizzo', 'Address')}</div>
          <input value={edit.address || ''} maxLength={255} onChange={(e) => setEdit((d) => ({ ...d, address: e.target.value }))} placeholder={t('Via, numero, città', 'Street, number, city')} style={{ ...inputCss, width: '100%', boxSizing: 'border-box', marginBottom: 14 }} />
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Telefono', 'Phone')}</div>
          <div style={{ marginBottom: 16 }}>
            <PhoneInput value={edit.phone || ''} onChange={(v) => setEdit((d) => ({ ...d, phone: v }))} lang={lang} ariaLabel={t('Telefono', 'Phone')} />
          </div>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', padding: '11px 13px', background: 'var(--surface-2)', borderRadius: 11 }}>
            <input type="checkbox" checked={!!edit.is_default} onChange={(e) => setEdit((d) => ({ ...d, is_default: e.target.checked }))} />
            <span style={{ fontWeight: 600, fontSize: 13.5 }}>{t('Sede predefinita', 'Default location')}</span>
          </label>
          {/* Il server la lascia prenotabile (11-04 della revisione del 22/12/2026). */}
          {replaced && (
            <div className="t-sm" data-replaced style={{ color: 'var(--muted)', padding: '7px 2px 0' }}>
              {t(`Al posto di ${replaced.name}, che resta prenotabile dall'app delle clienti: se non deve più esserlo, spegnilo poi nella sua scheda.`,
                `In place of ${replaced.name}, which stays bookable from the client app: if it should not, turn that off afterwards in its own page.`)}
            </div>
          )}
          {/* Le clienti prenotano dall'app nella sede predefinita; le altre
            * compaiono nel passo «Scegli la sede» solo se il titolare lo decide
            * qui (spento di serie: una sede creata per la cassa non deve
            * ricevere prenotazioni che la reception non guarda). */}
          {!edit.is_default && (
            <label style={{ display: 'flex', alignItems: 'flex-start', gap: 10, cursor: 'pointer', padding: '11px 13px', background: 'var(--surface-2)', borderRadius: 11, marginTop: 8 }}>
              <input type="checkbox" checked={!!edit.bookable_online} onChange={(e) => setEdit((d) => ({ ...d, bookable_online: e.target.checked }))} style={{ marginTop: 2 }} />
              <span>
                <span style={{ fontWeight: 600, fontSize: 13.5, display: 'block' }}>{t('Prenotabile dall\'app delle clienti', 'Bookable from the client app')}</span>
                <span className="t-sm" style={{ color: 'var(--muted)' }}>{t('Le clienti potranno scegliere questa sede quando prenotano. La sede predefinita lo è sempre.', 'Clients will be able to pick this location when booking. The default location always is.')}</span>
              </span>
            </label>
          )}
          {/* Orari di apertura della sede: quelli del salone o i suoi (Mare
            * aperta la domenica, il Centro no). Limitano prenotazioni e turni
            * di questa sede come gli orari del salone. */}
          {withHours && (
            <div style={{ marginTop: 14 }}>
              <div className="t-meta" style={{ marginBottom: 8 }}>{t('Orari di apertura', 'Opening hours')}</div>
              <DkSeg value={edit.hoursMode} onChange={(v) => setEdit((d) => ({ ...d, hoursMode: v }))}
                options={[{ value: 'salon', label: t('Come il salone', 'Same as the salon') }, { value: 'own', label: t('Propri', 'Its own') }]} />
              {edit.hoursMode === 'own' && (
                <div style={{ display: 'grid', gridTemplateColumns: '46px 1fr', gap: '6px 10px', alignItems: 'center', marginTop: 10 }}>
                  {WEEKDAYS.map((day, d) => (
                    <React.Fragment key={d}>
                      <span style={{ fontWeight: 700, fontSize: 13, color: 'var(--ink-2)' }}>{t(...day)}</span>
                      <input value={edit.hoursTexts[d]} aria-label={t('Orari', 'Hours') + ' · ' + t(...day)}
                        onChange={(e) => setEdit((x) => ({ ...x, hoursTexts: x.hoursTexts.map((v, k) => (k === d ? e.target.value : v)) }))}
                        placeholder={t('9–13, 14–19 o vuoto = chiuso', '9–13, 14–19 or empty = closed')} style={{ ...inputCss, width: '100%', boxSizing: 'border-box', padding: '7px 10px' }} />
                    </React.Fragment>
                  ))}
                </div>
              )}
              <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 8 }}>
                {edit.hoursMode === 'own'
                  ? t('In questa sede si prenota solo in questi orari, anche con le operatrici in turno. Un giorno vuoto è chiuso.',
                    'At this location bookings are only possible within these hours, even with stylists on shift. An empty day is closed.')
                  : t('La sede segue gli orari di apertura del salone (Impostazioni → Orari di apertura).',
                    'This location follows the salon opening hours (Settings → Opening hours).')}
              </div>
            </div>
          )}
        </DkModal>
      )}
      <DkConfirm
        open={!!confirmDel}
        busy={deleting}
        onClose={() => setConfirmDel(null)}
        onConfirm={del}
        title={t('Eliminare la sede?', 'Delete this location?')}
        message={t(`«${confirmDel?.name || ''}» non si potrà più scegliere in agenda, in cassa e nell'app.`,
          `“${confirmDel?.name || ''}” can no longer be picked in the calendar, the register and the app.`)}
        detail={t('Se ci sono già state visite o vendite la sede viene chiusa: la sua storia resta nei conti e la puoi riaprire da questa pagina. Se è vuota viene eliminata.',
          'If it already had visits or sales the location is closed: its history stays in the books and you can reopen it from this page. If it is empty it is deleted.')}
        confirmLabel={t('Elimina', 'Delete')}
        cancelLabel={t('Annulla', 'Cancel')}
      />
    </div>
  );
}
