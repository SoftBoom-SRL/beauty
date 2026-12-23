// ConsentDocsPage.jsx — Impostazioni → «Moduli e consensi»: i moduli che le
// clienti firmano (informativa privacy, consenso informato per trattamento,
// consenso marketing, altro), con l'editor, le versioni e i servizi collegati.
// Un modulo già firmato non cambia: salvando un testo diverso il server crea la
// versione successiva (consentDocs.js spiega cosa si manda). Lettura e
// scrittura con il permesso «clienti» (il titolare ce l'ha). In cima gli
// interruttori della web app, spenti di serie e cambiati solo dal titolare:
// «Privacy e consensi nell'app» e «Dichiarazione di salute dall'app».
import React, { useCallback, useEffect, useState } from 'react';
import { Icon, Toggle, fmtDate, nameIn, toastApiError } from '@youty/shared';
import DkModal from '../../ui/DkModal.jsx';
import DkConfirm from '../../ui/DkConfirm.jsx';
import DkSeg from '../../ui/DkSeg.jsx';
import { useDash } from '../../ctx.jsx';
import { inputCss, LockNote } from './lib.jsx';
import { consentDocsApi, consentSettingsApi } from '../../api/consents.js';
import { kindLabel } from '../clienti/consents.js';
import {
  appOffNotice, appSwitches, changesSignedText, docBody, docForm, docProblems, emptyDocForm, listState, versionNotice,
} from './consentDocs.js';
import { counted } from '../../ui/counted.js';

const areaCss = { ...inputCss, width: '100%', boxSizing: 'border-box', resize: 'vertical', lineHeight: 1.5 };

export default function ConsentDocsPage({ onBack }) {
  const { t, lang, hasScope, session, services, fireToast } = useDash();
  const canWrite = hasScope('clients');
  const isOwner = !!session?.is_owner;
  const [appSettings, setAppSettings] = useState(null); // null = non ancora letti
  const [savingSwitch, setSavingSwitch] = useState(false);
  const [list, setList] = useState(null);         // null = caricamento, 'error' = non caricato
  const [archived, setArchived] = useState(false);
  const [edit, setEdit] = useState(null);         // { original | null, form }
  const [textLang, setTextLang] = useState('it');
  const [saving, setSaving] = useState(false);
  const [confirmDel, setConfirmDel] = useState(null);
  const [versions, setVersions] = useState(null); // { doc, list, open: id | null }

  const load = useCallback(async () => {
    if (!canWrite) { setList([]); return; }
    setList(null);
    try { setList(await consentDocsApi.list(archived ? { archived: true } : undefined)); }
    catch (err) { toastApiError(err, fireToast, t); setList('error'); }
  }, [archived, canWrite, fireToast, t]);
  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (!canWrite) return undefined;
    let alive = true;
    consentSettingsApi.get()
      .then((s) => { if (alive) setAppSettings(s); })
      .catch((err) => { if (alive) toastApiError(err, fireToast, t); });
    return () => { alive = false; };
  }, [canWrite]); // eslint-disable-line react-hooks/exhaustive-deps -- si leggono una volta all'apertura

  const switches = appSwitches(appSettings);
  const setSwitch = async (field, value) => {
    if (!isOwner || savingSwitch || !appSettings) return;
    setSavingSwitch(true);
    try {
      setAppSettings(await consentSettingsApi.update({ [field]: value }));
      fireToast({ msg: value ? t('Acceso nell’app delle clienti', 'Turned on in the client app') : t('Spento nell’app delle clienti', 'Turned off in the client app'), icon: 'check' });
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setSavingSwitch(false); }
  };

  const serviceName = (id) => {
    const s = (services || []).find((x) => x.id === id);
    return s ? nameIn(s, lang) : `#${id}`;
  };

  const openNew = () => {
    // Senza elenco non si sa se il modulo c'è già: prima si riprova a caricarlo.
    if (listState(list) === 'error') {
      fireToast({ msg: t('Prima ricarica l’elenco dei moduli: potrebbe esserci già', 'Reload the forms list first: it may already exist'), icon: 'info' });
      return;
    }
    setTextLang('it'); setEdit({ original: null, form: emptyDocForm() });
  };
  const openDoc = (doc) => { setTextLang('it'); setEdit({ original: doc, form: docForm(doc) }); };
  const setForm = (patch) => setEdit((e) => ({ ...e, form: { ...e.form, ...patch } }));

  const save = async () => {
    if (!edit || saving) return;
    const problem = docProblems(edit.form, t);
    if (problem) { fireToast({ msg: problem, icon: 'info' }); return; }
    const body = docBody(edit.form, edit.original);
    if (!body) { setEdit(null); return; }
    setSaving(true);
    try {
      if (edit.original) {
        const res = await consentDocsApi.update(edit.original.id, body);
        fireToast({
          msg: res.new_version
            ? t(`Salvata la versione ${res.document.version}: chi ha firmato prima resta con la sua`, `Version ${res.document.version} saved: earlier signers keep theirs`)
            : t('Modulo salvato', 'Form saved'),
          icon: 'check',
        });
      } else {
        await consentDocsApi.create(body);
        fireToast({ msg: t('Modulo creato', 'Form created'), icon: 'check' });
      }
      setEdit(null);
      load();
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setSaving(false); }
  };

  const setActive = async (doc, active) => {
    try {
      await consentDocsApi.update(doc.id, { is_active: active });
      fireToast({ msg: active ? t('Modulo di nuovo in uso', 'Form back in use') : t('Modulo archiviato', 'Form archived'), icon: 'check' });
      setEdit(null);
      load();
    } catch (err) { toastApiError(err, fireToast, t); }
  };

  const remove = async () => {
    const target = confirmDel;
    if (!target) return;
    try {
      const res = await consentDocsApi.remove(target.id);
      fireToast({ msg: res.archived ? t('Già firmato: archiviato con le sue firme', 'Already signed: archived with its signatures') : t('Modulo eliminato', 'Form deleted'), icon: 'check' });
      setConfirmDel(null);
      setEdit(null);
      load();
    } catch (err) { toastApiError(err, fireToast, t); }
  };

  const openVersions = async (doc) => {
    try { setVersions({ doc, list: await consentDocsApi.versions(doc.id), open: null }); }
    catch (err) { toastApiError(err, fireToast, t); }
  };

  const f = edit?.form;
  const bodyPreview = edit ? docBody(edit.form, edit.original) : null;
  const willVersion = !!edit?.original?.signatures_count && changesSignedText(bodyPreview);
  const activeServices = (services || []).filter((s) => s.active !== false);

  return (
    <div className="dk-page" style={{ maxWidth: 760 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 18 }}>
        <button className="dk-iconbtn" aria-label={t('Indietro', 'Back')} onClick={onBack} style={{ width: 38, height: 38, borderRadius: 10, display: 'grid', placeItems: 'center', border: '1px solid var(--hair)', background: 'var(--surface)' }}><Icon name="chevL" size={18} /></button>
        <div style={{ flex: 1 }}>
          <div style={{ fontFamily: 'var(--serif)', fontSize: 26, fontWeight: 500 }}>{t('Moduli e consensi', 'Forms & consents')}</div>
          <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>{t('Informativa privacy, consenso informato per trattamento, consenso marketing: le clienti li firmano sul tablet o dall’app.', 'Privacy notice, per-treatment informed consent, marketing consent: clients sign them on the tablet or in the app.')}</div>
        </div>
        {canWrite && (
          <button className="dk-btn dk-btn--clay" aria-disabled={listState(list) === 'error'} onClick={openNew}>
            <Icon name="plus" size={16} color="#fff" />{t('Nuovo modulo', 'New form')}
          </button>
        )}
      </div>

      {!canWrite && <LockNote t={t} msg={t('Serve il permesso Clienti per gestire i moduli.', 'The Clients permission is needed to manage forms.')} />}

      {canWrite && appSettings && (
        <div className="dk-card" style={{ padding: '6px 16px', boxShadow: 'none', border: '1px solid var(--hair)', marginBottom: 14 }}>
          {[
            ['app_enabled', switches.app, t('Privacy e consensi nell’app', 'Privacy & consents in the app'),
              t('Nel Profilo dell’app le clienti firmano i moduli col dito, rileggono quelli firmati e scelgono i canali delle promozioni (WhatsApp, email, SMS, telefono).', 'In the app Profile clients sign forms with a finger, re-read signed ones and choose promotion channels (WhatsApp, email, SMS, phone).')],
            ['app_health', switches.health, t('Dichiarazione di salute dall’app', 'Health declaration from the app'),
              t('Le clienti scrivono allergie, farmaci, gravidanza o allattamento dall’app (anche firmando un consenso informato). Sono dati sanitari: accendila se la tua informativa privacy li copre.', 'Clients enter allergies, medications, pregnancy or breastfeeding in the app (also when signing an informed consent). This is health data: turn it on if your privacy notice covers it.')],
          ].map(([field, on, title, micro], i) => {
            const locked = !isOwner || (field === 'app_health' && !switches.app);
            return (
              <div key={field} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '11px 0', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 14 }}>{title}</div>
                  <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.45 }}>{micro}</div>
                </div>
                <span style={{ opacity: locked || savingSwitch ? 0.55 : 1, pointerEvents: locked || savingSwitch ? 'none' : 'auto' }}>
                  <Toggle on={on} label={title} onChange={(v) => setSwitch(field, v)} />
                </span>
              </div>
            );
          })}
          {!isOwner && <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '0 0 10px' }}>{t('Solo il titolare può accenderli o spegnerli.', 'Only the owner can turn them on or off.')}</div>}
        </div>
      )}

      {canWrite && appOffNotice(appSettings, list, t) && (
        <div style={{ display: 'flex', gap: 9, padding: '10px 13px', background: 'var(--warn-tint)', borderRadius: 11, marginBottom: 14 }}>
          <Icon name="info" size={16} color="var(--warn)" style={{ flexShrink: 0, marginTop: 1 }} />
          <span className="t-sm" style={{ color: 'var(--ink-2)', lineHeight: 1.45 }}>{appOffNotice(appSettings, list, t)}</span>
        </div>
      )}

      {canWrite && (
        <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, marginBottom: 12, cursor: 'pointer' }} className="t-sm">
          <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} />
          {t('Mostra anche gli archiviati', 'Show archived too')}
        </label>
      )}

      {canWrite && listState(list) === 'error' && (
        <div className="dk-card" style={{ padding: '22px 20px', boxShadow: 'none', border: '1px solid var(--hair)', textAlign: 'center' }}>
          <div style={{ fontWeight: 700, marginBottom: 4 }}>{t('Elenco dei moduli non caricato', 'Forms list not loaded')}</div>
          <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.5, marginBottom: 12 }}>{t('Non sappiamo quali moduli ci sono: prima di crearne uno nuovo riprova, per non fare un doppione.', 'We do not know which forms exist: try again before creating a new one, to avoid a duplicate.')}</div>
          <button className="dk-btn dk-btn--soft" onClick={load}><Icon name="refresh" size={15} />{t('Riprova', 'Retry')}</button>
        </div>
      )}

      {canWrite && listState(list) !== 'error' && (list === null ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {[0, 1].map((i) => <div key={i} className="skel" style={{ height: 72, borderRadius: 14 }} />)}
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {list.map((d) => (
            <div key={d.id} className="dk-card dk-row" onClick={() => openDoc(d)}
              style={{ display: 'flex', alignItems: 'center', gap: 13, padding: '15px 17px', boxShadow: 'none', border: '1px solid var(--hair)', cursor: 'pointer', opacity: d.is_active ? 1 : 0.6 }}>
              <div style={{ width: 40, height: 40, borderRadius: 11, background: 'var(--clay-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}><Icon name={d.kind === 'marketing' ? 'send' : 'edit'} size={18} color="var(--clay-ink)" /></div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span style={{ fontWeight: 700, fontSize: 14.5 }}>{(lang === 'en' && d.title_en) || d.title_it}</span>
                  <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--ink-2)', background: 'var(--surface-2)', padding: '1px 8px', borderRadius: 99 }}>{kindLabel(d.kind, t)}</span>
                  <span className="t-sm" style={{ color: 'var(--muted-2)' }}>v{d.version}</span>
                  {!d.is_active && <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--muted)', background: 'var(--surface-2)', padding: '1px 8px', borderRadius: 99 }}>{t('archiviato', 'archived')}</span>}
                </div>
                <div className="t-sm" style={{ color: 'var(--muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {[
                    d.signatures_count ? counted(d.signatures_count, t, ['firma su questa versione', 'signature on this version'], ['firme su questa versione', 'signatures on this version']) : t('Non ancora firmato', 'Not signed yet'),
                    d.service_ids.length ? d.service_ids.map(serviceName).join(', ') : null,
                  ].filter(Boolean).join(' · ')}
                </div>
              </div>
              <Icon name="chevR" size={15} color="var(--faint)" />
            </div>
          ))}
          {!list.length && (
            <div className="dk-card" style={{ padding: '22px 20px', boxShadow: 'none', border: '1px dashed var(--hair)', textAlign: 'center' }}>
              <div style={{ fontWeight: 700, marginBottom: 4 }}>{t('Nessun modulo', 'No forms')}</div>
              <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.5 }}>{t('Finché non ne crei uno niente cambia: i consensi della scheda cliente restano quelli di sempre.', 'Until you create one nothing changes: the client card consents stay as they are.')}</div>
            </div>
          )}
        </div>
      ))}

      {edit && (
        <DkModal open onClose={() => setEdit(null)} width={640}
          title={edit.original ? t('Modifica modulo', 'Edit form') : t('Nuovo modulo', 'New form')}
          sub={edit.original ? t(`Versione ${edit.original.version} · pubblicata il ${fmtDate(edit.original.published_at, 'it', { weekday: false })}`, `Version ${edit.original.version} · published on ${fmtDate(edit.original.published_at, 'en', { weekday: false })}`) : null}
          foot={<React.Fragment>
            {edit.original && (
              <button className="dk-btn dk-btn--ghost" style={{ marginRight: 'auto' }} onClick={() => (edit.original.is_active ? setConfirmDel(edit.original) : setActive(edit.original, true))}>
                <Icon name={edit.original.is_active ? 'archive' : 'refresh'} size={16} />{edit.original.is_active ? t('Archivia o elimina', 'Archive or delete') : t('Rimetti in uso', 'Use again')}
              </button>
            )}
            {edit.original && edit.original.version > 1 && (
              <button className="dk-btn dk-btn--ghost" onClick={() => openVersions(edit.original)}><Icon name="clock" size={16} />{t('Versioni', 'Versions')}</button>
            )}
            <button className="dk-btn dk-btn--ghost" onClick={() => setEdit(null)}>{t('Annulla', 'Cancel')}</button>
            <button className="dk-btn dk-btn--clay" aria-disabled={saving} onClick={save}><Icon name="check" size={17} color="#fff" />{willVersion ? t('Salva come nuova versione', 'Save as new version') : t('Salva', 'Save')}</button>
          </React.Fragment>}>
          {versionNotice(edit.original, t) && (
            <div style={{ display: 'flex', gap: 9, padding: '10px 13px', background: 'var(--warn-tint)', borderRadius: 11, marginBottom: 14 }}>
              <Icon name="info" size={16} color="var(--warn)" style={{ flexShrink: 0, marginTop: 1 }} />
              <span className="t-sm" style={{ color: 'var(--ink-2)', lineHeight: 1.45 }}>{versionNotice(edit.original, t)}</span>
            </div>
          )}
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Tipo', 'Type')}</div>
          <DkSeg style={{ marginBottom: 14, flexWrap: 'wrap' }} value={f.kind} onChange={(v) => setForm({ kind: v })}
            options={['privacy', 'informed', 'marketing', 'other'].map((k) => ({ value: k, label: kindLabel(k, t) }))} />

          <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8 }}>
            <div className="t-meta" style={{ flex: 1 }}>{t('Testo', 'Text')}</div>
            <DkSeg value={textLang} onChange={setTextLang} options={[{ value: 'it', label: 'IT' }, { value: 'en', label: 'EN' }]} />
          </div>
          <input value={f[`title_${textLang}`]} onChange={(e) => setForm({ [`title_${textLang}`]: e.target.value })} maxLength={200}
            placeholder={textLang === 'it' ? t('Titolo (obbligatorio)', 'Title (required)') : t('Titolo in inglese (facoltativo)', 'English title (optional)')}
            style={{ ...inputCss, width: '100%', boxSizing: 'border-box', marginBottom: 10, fontWeight: 600 }} />
          <textarea value={f[`body_${textLang}`]} onChange={(e) => setForm({ [`body_${textLang}`]: e.target.value })} rows={8}
            placeholder={textLang === 'it' ? t('Il testo che la cliente legge e firma (obbligatorio)', 'The text the client reads and signs (required)') : t('Testo in inglese (facoltativo: senza, la cliente legge l’italiano)', 'English text (optional: without it the client reads the Italian one)')}
            style={{ ...areaCss, marginBottom: 10 }} />
          <textarea value={f[`warnings_${textLang}`]} onChange={(e) => setForm({ [`warnings_${textLang}`]: e.target.value })} rows={3}
            placeholder={t('Avvertenze e controindicazioni (in evidenza sopra la firma)', 'Warnings and contraindications (highlighted above the signature)')}
            style={{ ...areaCss, marginBottom: 14 }} />

          <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', padding: '11px 13px', background: 'var(--surface-2)', borderRadius: 11, marginBottom: 14 }}>
            <input type="checkbox" checked={f.requires_signature} onChange={(e) => setForm({ requires_signature: e.target.checked })} />
            <span style={{ fontWeight: 600, fontSize: 13.5 }}>{t('Serve la firma disegnata', 'A drawn signature is required')}</span>
            <span className="t-sm" style={{ color: 'var(--muted)' }}>{t('(altrimenti basta la spunta)', '(otherwise a tick is enough)')}</span>
          </label>

          {(f.kind === 'informed' || f.service_ids.length > 0) && (
            <React.Fragment>
              <div className="t-meta" style={{ marginBottom: 6 }}>{t('Trattamenti che lo richiedono', 'Treatments that require it')}</div>
              <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 8, lineHeight: 1.45 }}>{t('In agenda la visita con uno di questi servizi mostra un avviso se la cliente non l’ha firmato. Solo un avviso: niente si blocca.', 'In the agenda, a visit with one of these services shows a warning if the client has not signed it. Only a warning: nothing is blocked.')}</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {activeServices.map((s) => {
                  const on = f.service_ids.includes(s.id);
                  return (
                    <button key={s.id} className={'dk-pill' + (on ? ' dk-pill--on' : '')}
                      onClick={() => setForm({ service_ids: on ? f.service_ids.filter((x) => x !== s.id) : [...f.service_ids, s.id] })}>
                      {on && <Icon name="check" size={12} />}{nameIn(s, lang)}
                    </button>
                  );
                })}
                {!activeServices.length && <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Nessun servizio nel listino.', 'No services in the price list.')}</span>}
              </div>
            </React.Fragment>
          )}
        </DkModal>
      )}

      {versions && (
        <DkModal open onClose={() => setVersions(null)} width={600}
          title={t('Versioni del modulo', 'Form versions')}
          sub={(lang === 'en' && versions.doc.title_en) || versions.doc.title_it}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {versions.list.map((v) => (
              <div key={v.id} style={{ border: '1px solid var(--hair)', borderRadius: 12 }}>
                <button className="dk-row" onClick={() => setVersions((s) => ({ ...s, open: s.open === v.id ? null : v.id }))}
                  style={{ width: '100%', display: 'flex', alignItems: 'center', gap: 10, padding: '11px 13px', background: 'transparent', border: 'none', cursor: 'pointer', textAlign: 'left' }}>
                  <span style={{ fontWeight: 700 }}>v{v.version}</span>
                  {v.is_current && <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--ok)', background: 'var(--ok-tint)', padding: '1px 8px', borderRadius: 99 }}>{t('in uso', 'in use')}</span>}
                  <span className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>{fmtDate(v.published_at, lang, { weekday: false })} · {counted(v.signatures_count, t, ['firma', 'signature'], ['firme', 'signatures'])}</span>
                  <Icon name={versions.open === v.id ? 'chevU' : 'chevD'} size={15} color="var(--muted)" />
                </button>
                {versions.open === v.id && (
                  <div style={{ padding: '0 13px 13px', whiteSpace: 'pre-wrap', fontSize: 13.5, lineHeight: 1.5, color: 'var(--ink-2)' }}>
                    <div style={{ fontWeight: 700, marginBottom: 6 }}>{v.title_it}</div>
                    {v.body_it}
                    {v.warnings_it && <div style={{ marginTop: 10, padding: '9px 11px', background: 'var(--warn-tint)', borderRadius: 10 }}>{v.warnings_it}</div>}
                  </div>
                )}
              </div>
            ))}
          </div>
        </DkModal>
      )}

      <DkConfirm
        open={!!confirmDel}
        onClose={() => setConfirmDel(null)}
        onConfirm={remove}
        title={t('Togliere il modulo?', 'Remove this form?')}
        message={confirmDel?.signatures_count || (confirmDel?.version || 1) > 1
          ? t('È già stato firmato: viene archiviato, non eliminato.', 'It has already been signed: it is archived, not deleted.')
          : t('Non è mai stato firmato: viene eliminato.', 'It has never been signed: it is deleted.')}
        detail={t('Le firme raccolte restano nella scheda delle clienti, con il testo che hanno firmato.', 'Collected signatures stay on the client cards, with the text they signed.')}
        confirmLabel={t('Togli', 'Remove')}
        cancelLabel={t('Annulla', 'Cancel')}
      />
    </div>
  );
}
