// StaffPage — per-operator page (port of prototype DkStaffPage).
// Tabs: Anagrafica (basics + colour + assignable services, PUT /api/staff/{id}),
// Turni e ferie (weekly pattern PUT /{id}/shifts + absences CRUD),
// Performance (GET /{id}/performance bar chart), Clienti serviti (GET /{id}/clients),
// HR (solo col permesso «team»: ferie, permessi, malattia, contratti — HrTab).
import { useRef, useState } from 'react';
import { Avatar, Icon, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { HIDDEN, bookedNotice, eur, opName } from './lib.js';
import { useOperatorEditor } from './useOperatorEditor.js';
import { useLeaveGuard } from '../../hooks/useLeaveGuard.js';
import { staffApi } from '../../api/staff.js';
import { canEditOperator } from '../../app/locationAccess.js';
import ProfileTab from './ProfileTab.jsx';
import ShiftPattern from './ShiftPattern.jsx';
import AbsenceCalendar from './AbsenceCalendar.jsx';
import PerformancePanel from './PerformancePanel.jsx';
import ServedClients from './ServedClients.jsx';
import HrTab from './HrTab.jsx';
import SubTabs from '../../ui/SubTabs.jsx';
import DkConfirm from '../../ui/DkConfirm.jsx';
import UnsavedDialog from '../../ui/UnsavedDialog.jsx';

/** `initialTab`: la linguetta con cui si apre (da «Turni del team», i turni);
 *  `onSwitch(id)`: passa a un'altra operatrice restando sulla stessa linguetta. */
export default function StaffPage({ id, onBack, initialTab = null, onSwitch = null }) {
  const { t, lang, services, serviceCategories, locations, allLocations, fireToast, hasScope, showRevenue, setSelClient, setTab, opPalette, operators, session } = useDash();
  const canTeam = hasScope('team');
  const canPricing = hasScope('pricing'); // creare servizi dal profilo operatrice
  // null = importo non mandato dal server a chi non ha il permesso (C6)
  const rev = (v) => (showRevenue && v != null ? eur(v, lang) : HIDDEN);

  const {
    detail, form, setForm, weeks, setWeeks, perf, absences, clients, clientQ, setClientQ,
    saving, basicsDirty, shiftsDirty, saveAll, saveShifts, reloadAbsences, toggleSvc, onServiceCreated,
    canEditProfile, conflict, confirmShifts, dropConflict,
  } = useOperatorEditor({ id, onBack, canTeam });
  const [staffTab, setStaffTab] = useState(initialTab || 'anagrafica');
  const [hrDraft, setHrDraft] = useState(false);   // un contratto o un monte in scrittura (HrTab)
  const saveHr = useRef(null);
  /* Chi se ne va (la freccia «indietro», un'altra operatrice, una cliente, la
   * barra laterale) con qualcosa di non salvato lo sente chiedere: la freccia
   * usciva e basta, e i turni appena scritti sparivano (11-08 della revisione
   * del 22/12/2026). */
  const unsaved = [
    basicsDirty && t('anagrafica', 'profile'), shiftsDirty && t('turni', 'shifts'), hrDraft && t('HR', 'HR'),
  ].filter(Boolean);
  const { asking, stay, discard, leave } = useLeaveGuard(() => unsaved.length > 0, { page: true, about: id });
  /* Il «Salva» in alto e quello della domanda: tutto ciò che è cambiato. */
  const [savingAll, setSavingAll] = useState(false);
  const saveEverything = async () => {
    setSavingAll(true);
    let ok = basicsDirty || shiftsDirty ? await saveAll() : true;
    if (ok && hrDraft && !(await saveHr.current())) { ok = false; setStaffTab('hr'); }
    setSavingAll(false);
    return ok;
  };
  /* Salvato tutto si va da sé (useLeaveGuard). I turni che lasciano fuori
   * visite chiedono la loro conferma, e intanto questa domanda si fa da parte;
   * se qualcosa non si salva si resta, e l'avviso dice perché. */
  const saveAndLeave = async () => { if (await saveEverything() === false) stay(); };

  /* Le operatrici attive in fila, per passare dall'una all'altra senza tornare
   * all'elenco: controllare i turni del team voleva dire aprire e chiudere
   * nove schede (il titolare, 16/10). */
  const team = operators || [];
  const at = team.findIndex((o) => o.id === id);
  const neighbour = (step) => (at < 0 || team.length < 2 ? null : team[(at + step + team.length) % team.length]);
  const switchTo = (o) => { if (o && onSwitch) leave(() => onSwitch(o.id)); };

  const openClient = (cid) => leave(() => { setSelClient(cid); setTab('clienti'); });

  /* Elimina: senza storico la scheda sparisce; con appuntamenti o vendite
   * resta archiviata fra le non attive, perché incassi e visite passate
   * restino a suo nome. Le visite ancora da fare restano in agenda: prima la
   * conferma diceva solo «Non comparirà più in agenda». */
  const removeOperator = async () => {
    const name = [form.first_name, form.last_name].filter(Boolean).join(' ');
    const booked = bookedNotice(detail, t, lang);
    const ask = booked
      ? t(`Eliminare ${name}? Non comparirà più nel team e nelle prenotazioni.`, `Delete ${name}? She will no longer appear in the team or bookings.`) + '\n\n' + booked
      : t(`Eliminare ${name}? Non comparirà più in agenda, nel team e nelle prenotazioni.`, `Delete ${name}? She will no longer appear in the calendar, team or bookings.`);
    if (!window.confirm(ask)) return;
    try {
      const res = await staffApi.remove(id);
      fireToast({
        msg: res.deleted ? t(`${name} eliminata`, `${name} deleted`) : t(`${name} archiviata: il suo storico resta`, `${name} archived: her history stays`),
        icon: 'check',
      });
      onBack();
    } catch (err) { toastApiError(err, fireToast, t); }
  };

  /* ---- loading skeleton ---- */
  if (!detail || !form) {
    return (
      <div className="dk-page" style={{ maxWidth: 1180 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 22 }}>
          <div className="skel" style={{ width: 42, height: 42, borderRadius: 12 }} />
          <div className="skel" style={{ width: 56, height: 56, borderRadius: 99 }} />
          <div style={{ flex: 1 }}><div className="skel" style={{ height: 26, width: 260, marginBottom: 8 }} /><div className="skel" style={{ height: 14, width: 140 }} /></div>
        </div>
        <div className="skel" style={{ height: 42, width: 480, marginBottom: 22 }} />
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 18 }}>
          {[...Array(4)].map((_, i) => <div key={i} className="skel" style={{ height: 220, borderRadius: 16 }} />)}
        </div>
      </div>
    );
  }

  const initials = ((form.first_name[0] || '') + (form.last_name[0] || '')).toUpperCase() || detail.initials;
  const color = form.color;

  return (
    <div className="dk-page" style={{ maxWidth: 1180 }}>
      {/* header */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 22 }}>
        <button className="dk-iconbtn" onClick={() => leave(onBack)} aria-label={t('Torna all’elenco', 'Back to the list')}><Icon name="chevL" size={20} /></button>
        <Avatar initials={initials} size={56} color={color} ring />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontFamily: 'var(--serif)', fontSize: 26, fontWeight: 500, lineHeight: 1.1 }}>{opName(form)}</div>
          <div className="t-sm" style={{ color: 'var(--muted)' }}>
            {form.role_title || t('Operatrice', 'Stylist')}
            {!form.active && <span style={{ marginLeft: 8, fontSize: 11.5, fontWeight: 700, color: 'var(--danger)', background: 'var(--danger-tint)', padding: '2px 8px', borderRadius: 99 }}>{t('Non attiva', 'Inactive')}</span>}
          </div>
        </div>
        {/* l'operatrice prima e quella dopo, sulla stessa linguetta */}
        {onSwitch && neighbour(1) && (
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <button type="button" className="dk-iconbtn" onClick={() => switchTo(neighbour(-1))} aria-label={t('Operatrice precedente', 'Previous stylist')} title={t('Prima: ', 'Previous: ') + opName(neighbour(-1))}><Icon name="chevL" size={17} /></button>
            <span className="t-sm tabnum" style={{ color: 'var(--muted)', fontWeight: 600, minWidth: 34, textAlign: 'center' }}>{at + 1}/{team.length}</span>
            <button type="button" className="dk-iconbtn" onClick={() => switchTo(neighbour(1))} aria-label={t('Operatrice successiva', 'Next stylist')} title={t('Dopo: ', 'Next: ') + opName(neighbour(1))}><Icon name="chevR" size={17} /></button>
          </div>
        )}
        {/* prototype clock in/out + commissions have no API backing yet */}
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600, color: 'var(--muted)', background: 'var(--paper-2)', padding: '7px 13px', borderRadius: 99 }}>
          <Icon name="clock" size={13} color="var(--muted-2)" />{t('Timbrature e commissioni: fase 2', 'Time clock & commissions: phase 2')}
        </span>
        {canTeam && (
          <button className="dk-btn dk-btn--clay" onClick={saveEverything} disabled={!!saving || savingAll || !unsaved.length}
            title={unsaved.length ? undefined : t('Nessuna modifica da salvare', 'Nothing to save')}
            style={{ opacity: saving || savingAll || !unsaved.length ? 0.6 : 1 }}>
            <Icon name="check" size={17} color="#fff" />{savingAll ? t('Salvataggio…', 'Saving…') : t('Salva', 'Save')}
          </button>
        )}
      </div>

      {/* sub-tabs */}
      <SubTabs value={staffTab} onChange={setStaffTab} tabStyle={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
        tabs={[
          ['anagrafica', t('Anagrafica', 'Profile')],
          ['turni', t('Turni e ferie', 'Shifts & time off')],
          ['performance', t('Performance', 'Performance')],
          ['clienti', t('Clienti serviti', 'Clients served')],
          // in coda, e solo a chi vede il costo orario: le linguette di prima restano dov'erano
          ...(canTeam ? [['hr', t('HR', 'HR')]] : []),
        ]}
        extra={(k) => {
          const pending = (k === 'anagrafica' && basicsDirty) || (k === 'turni' && shiftsDirty) || (k === 'hr' && hrDraft);
          return pending && <span title={t('Modifiche non salvate', 'Unsaved changes')} style={{ width: 7, height: 7, borderRadius: 99, background: 'var(--clay)' }} />;
        }} />

      {/* ── ANAGRAFICA ── */}
      {staffTab === 'anagrafica' && (
        <ProfileTab
          form={form} setForm={setForm} canTeam={canEditProfile} canPricing={canPricing}
          lockedNote={canTeam && !canEditProfile}
          allLocationsChoice={canEditOperator(session, { location_id: null })}
          locations={locations} initials={initials} color={color} opPalette={opPalette}
          services={services} serviceCategories={serviceCategories}
          toggleSvc={toggleSvc} onServiceCreated={onServiceCreated}
          firstWorkDay={detail.first_work_day || null}
          operator={detail} onDelete={canEditProfile ? removeOperator : null}
          t={t} lang={lang} fireToast={fireToast}
        />
      )}

      {/* ── TURNI E FERIE ── */}
      {staffTab === 'turni' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10, padding: '13px 16px', background: 'var(--clay-tint)', borderRadius: 12 }}>
            <Icon name="sparkle" size={16} color="var(--clay-ink)" />
            <span className="t-sm" style={{ color: 'var(--clay-ink)', lineHeight: 1.5 }}>
              {t("Turni e disponibilità alimentano la pianificazione automatica degli appuntamenti. Imposta il pattern ricorrente e programma le eccezioni con largo anticipo: l'agenda proporrà slot solo quando l'operatrice è effettivamente presente.",
                 'Shifts and availability feed automatic appointment planning. Set the recurring pattern and plan exceptions well ahead: the calendar offers slots only when the stylist is actually in.')}
            </span>
          </div>
          <ShiftPattern weeks={weeks} setWeeks={setWeeks} onSave={saveShifts} saving={!!saving} canEdit={canTeam} t={t}
            locations={allLocations} operatorLocationId={detail.location_id ?? null} />
          <div>
            <div className="t-meta" style={{ marginBottom: 12 }}>{t('Calendario · turni e assenze', 'Calendar · shifts and time off')}</div>
            {absences == null
              ? <div className="skel" style={{ height: 320, borderRadius: 16 }} />
              : <AbsenceCalendar operatorId={id} absences={absences} onChanged={reloadAbsences} canEdit={canTeam} weeks={weeks} draft={shiftsDirty}
                period={{ from: form.employed_from, until: form.employed_until }} />}
          </div>
        </div>
      )}

      {/* ── PERFORMANCE ── */}
      {staffTab === 'performance' && (
        perf == null
          ? <div className="skel" style={{ height: 320, borderRadius: 16 }} />
          : <PerformancePanel perf={perf} operatorId={id} clients={clients} color={color} hourlyCost={form.hourly_cost} rev={rev} t={t} lang={lang} />
      )}

      {/* ── CLIENTI SERVITI ── */}
      {staffTab === 'clienti' && (
        <ServedClients clients={clients} q={clientQ} setQ={setClientQ} onOpen={openClient} rev={rev} t={t} lang={lang} />
      )}

      {/* ── HR: ferie, permessi, malattia, contratti ──
        * Con un contratto a metà resta montata anche dietro un'altra linguetta. */}
      {canTeam && (staffTab === 'hr' || hrDraft) && (
        <div hidden={staffTab !== 'hr'}>
          <HrTab operatorId={id} onDraft={setHrDraft} saveRef={saveHr} t={t} lang={lang} fireToast={fireToast} />
        </div>
      )}

      <UnsavedDialog open={asking && !conflict} busy={!!saving || savingAll} t={t} onStay={stay} onDiscard={discard} onSave={saveAndLeave}
        message={t(`Nella scheda di ${opName(form)} ci sono modifiche non salvate: ${unsaved.join(', ')}.`, `${opName(form)}: there are unsaved changes (${unsaved.join(', ')}).`)} />

      {/* i turni nuovi lasciano fuori visite già prenotate: si salva solo confermando */}
      <DkConfirm open={!!conflict} onClose={() => { dropConflict(); stay(); }} onConfirm={confirmShifts} busy={!!saving} danger={false}
        title={t('Visite fuori dai turni nuovi', 'Visits outside the new shifts')} message={conflict}
        confirmLabel={t('Salva comunque', 'Save anyway')} cancelLabel={t('Annulla', 'Cancel')} />
    </div>
  );
}
