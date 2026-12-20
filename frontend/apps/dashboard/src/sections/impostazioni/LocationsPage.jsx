// LocationsPage.jsx — sedi CRUD on /api/core/locations.
// Reads: any staff. Writes: owner-only (lock state otherwise).
// Deleting the only location → 400 from the API, surfaced as toast.
// Con più sedi, ogni sede segue gli orari di apertura del salone o ha i suoi
// (`opening_hours_week`, logica in locationHours.js).
import React, { useCallback, useEffect, useState } from 'react';
import { Icon, PhoneInput, toastApiError } from '@youty/shared';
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
  const withHours = !!edit && showLocationHours(list, edit);

  const load = useCallback(async () => {
    try { setList(await locationsApi.list()); }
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

  // Eliminare una sede tocca operatrici e appuntamenti collegati: si chiede
  // prima, perché partiva al primo clic e non si torna indietro.
  const [confirmDel, setConfirmDel] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const del = async () => {
    const target = confirmDel;
    if (!target || deleting) return;
    setDeleting(true);
    try {
      await locationsApi.remove(target.id);
      await Promise.all([load(), reload.salon()]);
      setEdit(null);
      setConfirmDel(null);
      fireToast({ msg: t('Sede eliminata', 'Location deleted'), icon: 'x' });
    } catch (err) { toastApiError(err, fireToast, t); } // 400 "only one" → toast
    finally { setDeleting(false); }
  };

  return (
    <div className="dk-page" style={{ maxWidth: 760 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 18 }}>
        <button className="dk-iconbtn" onClick={onBack} style={{ width: 38, height: 38, borderRadius: 10, display: 'grid', placeItems: 'center', border: '1px solid var(--hair)', background: 'var(--surface)' }}><Icon name="chevL" size={18} /></button>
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
          {list.map((l) => (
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
          {!list.length && <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '10px 2px' }}>{t('Nessuna sede.', 'No locations.')}</div>}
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
          <input value={edit.name} autoFocus onChange={(e) => setEdit((d) => ({ ...d, name: e.target.value }))} placeholder={t('es. Firenze centro', 'e.g. Downtown')} style={{ ...inputCss, width: '100%', boxSizing: 'border-box', marginBottom: 14 }} />
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Indirizzo', 'Address')}</div>
          <input value={edit.address || ''} onChange={(e) => setEdit((d) => ({ ...d, address: e.target.value }))} placeholder={t('Via, numero, città', 'Street, number, city')} style={{ ...inputCss, width: '100%', boxSizing: 'border-box', marginBottom: 14 }} />
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Telefono', 'Phone')}</div>
          <div style={{ marginBottom: 16 }}>
            <PhoneInput value={edit.phone || ''} onChange={(v) => setEdit((d) => ({ ...d, phone: v }))} lang={lang} ariaLabel={t('Telefono', 'Phone')} />
          </div>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', padding: '11px 13px', background: 'var(--surface-2)', borderRadius: 11 }}>
            <input type="checkbox" checked={!!edit.is_default} onChange={(e) => setEdit((d) => ({ ...d, is_default: e.target.checked }))} />
            <span style={{ fontWeight: 600, fontSize: 13.5 }}>{t('Sede predefinita', 'Default location')}</span>
          </label>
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
        message={t(`«${confirmDel?.name || ''}» verrà eliminata.`, `“${confirmDel?.name || ''}” will be deleted.`)}
        detail={t('Le operatrici assegnate e gli appuntamenti di questa sede resteranno senza sede.',
          'Stylists assigned here and this location’s appointments will be left without a location.')}
        confirmLabel={t('Elimina', 'Delete')}
        cancelLabel={t('Annulla', 'Cancel')}
      />
    </div>
  );
}
