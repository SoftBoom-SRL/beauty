// ModuliTab.jsx — scheda «Moduli e salute» della cliente: la dichiarazione di
// salute con le allergie in evidenza (modificabile, con lo storico delle
// revisioni), i moduli in uso con il suo stato (firmato, da rinnovare, da
// firmare, consenso tolto dopo la firma) e «Fai firmare» a schermo intero, le
// firme raccolte (testo della versione firmata, immagine, data, ora e modalità;
// revoca). Dati da GET /api/consents/clients/{id}; logica pura in ../consents.js.
import React, { useState } from 'react';
import { Icon, toastApiError } from '@youty/shared';
import DkModal from '../../../ui/DkModal.jsx';
import DkConfirm from '../../../ui/DkConfirm.jsx';
import { useDash, useLive } from '../../../ctx.jsx';
import { useResource } from '../../../hooks/useResource.js';
import { clientConsentsApi } from '../../../api/consents.js';
import { dateTimeLabel } from '../helpers.js';
import SignModal from '../SignModal.jsx';
import {
  docStatus, docStatusMeta, docText, healthAlerts, healthBody, healthFieldLabel, healthForm, kindLabel,
  pregnancyLabel, pregnancyOptions, revokeConsequence, signChannelLabel, signatureImageSrc, withdrawnNote,
} from '../consents.js';

const fieldCss = {
  width: '100%', boxSizing: 'border-box', border: '1px solid var(--hair)', borderRadius: 10, padding: '9px 11px',
  fontSize: 13.5, fontFamily: 'var(--sans)', background: 'var(--surface)', color: 'var(--ink)', resize: 'vertical',
};

export default function ModuliTab({ c }) {
  const { t, lang, fireToast, hasScope } = useDash();
  const canWrite = hasScope('clients');
  const [tick, setTick] = useState(0);
  const reload = () => setTick((n) => n + 1);
  const { data, loading } = useResource(() => clientConsentsApi.get(c.id), [c.id, tick], {
    onError: (err) => toastApiError(err, fireToast, t),
  });
  // La cliente firma dall'app o aggiorna la dichiarazione mentre la scheda è aperta.
  useLive(/^client\.(consent_|health_)/, (events) => {
    if ((events || []).some((e) => e.payload?.client_id === c.id)) reload();
  });

  const [signing, setSigning] = useState(null);     // { documentId? }
  const [editHealth, setEditHealth] = useState(null); // modulo in modifica
  const [savingHealth, setSavingHealth] = useState(false);
  const [revisions, setRevisions] = useState(null);
  const [viewing, setViewing] = useState(null);     // dettaglio di una firma
  const [revokeReason, setRevokeReason] = useState('');
  // La revoca non si annulla e può togliere i consensi della scheda: chiede
  // conferma, e il pulsante resta fermo finché la richiesta non torna (un
  // doppio clic mandava due revoche, con un toast d'errore dopo quello di successo).
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [revoking, setRevoking] = useState(false);

  if (loading && !data) {
    return <div style={{ maxWidth: 680, display: 'flex', flexDirection: 'column', gap: 12 }}>{[0, 1, 2].map((i) => <div key={i} className="skel" style={{ height: 90, borderRadius: 14 }} />)}</div>;
  }
  if (!data) return null;
  const { documents, signatures, health } = data;
  const alerts = healthAlerts(health, t);

  const saveHealth = async () => {
    const body = healthBody(editHealth, health);
    if (!body) { setEditHealth(null); return; }
    setSavingHealth(true);
    try {
      await clientConsentsApi.updateHealth(c.id, body);
      fireToast({ msg: t('Dichiarazione di salute salvata', 'Health declaration saved'), icon: 'check' });
      setEditHealth(null);
      setRevisions(null);
      reload();
    } catch (err) {
      toastApiError(err, fireToast, t);
      // 412: la cliente l'ha cambiata dall'app nel frattempo → si rilegge.
      if (err?.status === 412) { setEditHealth(null); reload(); }
    } finally { setSavingHealth(false); }
  };

  const loadRevisions = async () => {
    if (revisions) { setRevisions(null); return; }
    try { setRevisions(await clientConsentsApi.healthRevisions(c.id)); }
    catch (err) { toastApiError(err, fireToast, t); }
  };

  const openSignature = async (id) => {
    try { setRevokeReason(''); setViewing(await clientConsentsApi.signature(c.id, id)); }
    catch (err) { toastApiError(err, fireToast, t); }
  };
  const revoke = async () => {
    if (revoking || !viewing) return;
    setRevoking(true);
    try {
      const updated = await clientConsentsApi.revoke(c.id, viewing.id, { reason: revokeReason.trim() });
      setViewing(updated);
      setConfirmRevoke(false);
      fireToast({ msg: t('Firma revocata', 'Signature revoked'), icon: 'check' });
      reload();
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setRevoking(false); }
  };

  return (
    <div style={{ maxWidth: 680 }}>
      {/* ---- dichiarazione di salute ---- */}
      <div className="t-meta" style={{ marginBottom: 8 }}>{t('Dichiarazione di salute', 'Health declaration')}</div>
      {alerts.length > 0 && (
        <div style={{ display: 'flex', gap: 10, padding: '12px 14px', background: 'var(--danger-tint, var(--warn-tint))', border: '1px solid color-mix(in srgb, var(--danger) 30%, transparent)', borderRadius: 12, marginBottom: 10 }}>
          <Icon name="alert" size={18} color="var(--danger)" style={{ flexShrink: 0, marginTop: 1 }} />
          <div style={{ minWidth: 0 }}>
            {alerts.map((a) => (
              <div key={a.field} style={{ fontSize: 13.5, lineHeight: 1.45 }}><b>{a.label}:</b> {a.text}</div>
            ))}
          </div>
        </div>
      )}
      <div className="dk-card" style={{ padding: '14px 16px', boxShadow: 'none', border: '1px solid var(--hair)', marginBottom: 22 }}>
        {editHealth ? (
          <React.Fragment>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 10 }}>
              {['allergies', 'sensitivities', 'contraindications', 'medications', 'notes'].map((f) => (
                <label key={f} style={{ display: 'block' }}>
                  <div className="t-sm" style={{ fontWeight: 600, marginBottom: 4 }}>{healthFieldLabel(f, t)}</div>
                  <textarea rows={2} maxLength={2000} value={editHealth[f]} onChange={(e) => setEditHealth((h) => ({ ...h, [f]: e.target.value }))} style={fieldCss} />
                </label>
              ))}
              <label style={{ display: 'block' }}>
                <div className="t-sm" style={{ fontWeight: 600, marginBottom: 4 }}>{healthFieldLabel('pregnancy', t)}</div>
                <select value={editHealth.pregnancy} onChange={(e) => setEditHealth((h) => ({ ...h, pregnancy: e.target.value }))} style={fieldCss}>
                  {pregnancyOptions(t).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </label>
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 12 }}>
              <button className="dk-btn dk-btn--ghost" onClick={() => setEditHealth(null)}>{t('Annulla', 'Cancel')}</button>
              <button className="dk-btn dk-btn--clay" aria-disabled={savingHealth} onClick={savingHealth ? undefined : saveHealth}><Icon name="check" size={16} color="#fff" />{t('Salva', 'Save')}</button>
            </div>
          </React.Fragment>
        ) : (
          <React.Fragment>
            {health.declared ? (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '8px 16px' }}>
                {['allergies', 'sensitivities', 'contraindications', 'medications', 'pregnancy', 'notes'].map((f) => (
                  <div key={f}>
                    <div className="t-sm" style={{ color: 'var(--muted)', fontSize: 11.5 }}>{healthFieldLabel(f, t)}</div>
                    <div style={{ fontSize: 13.5, fontWeight: 600, whiteSpace: 'pre-wrap' }}>{(f === 'pregnancy' ? pregnancyLabel(health[f], t) : health[f]) || '—'}</div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="t-sm" style={{ color: 'var(--muted)' }}>
                {data.app_health
                  ? t('Nessuna dichiarazione: la cliente può darla dall’app o firmando un consenso informato.', 'No declaration yet: the client can give it in the app or when signing an informed consent.')
                  : t('Nessuna dichiarazione: compilala qui o falla confermare firmando un consenso informato in salone.', 'No declaration yet: fill it in here or have it confirmed when signing an informed consent in the salon.')}
              </div>
            )}
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
              {health.updated_at && <span className="t-sm" style={{ color: 'var(--muted-2)', flex: 1 }}>{t('Aggiornata il', 'Updated on')} {dateTimeLabel(health.updated_at, lang)}{health.updated_by_name ? ' · ' + health.updated_by_name : ''}</span>}
              {health.updated_at && <button className="dk-btn dk-btn--ghost" style={{ height: 32, fontSize: 12.5 }} onClick={loadRevisions}><Icon name="clock" size={14} />{revisions ? t('Nascondi storico', 'Hide history') : t('Storico', 'History')}</button>}
              {canWrite && <button className="dk-btn dk-btn--soft" style={{ height: 32, fontSize: 12.5, marginLeft: health.updated_at ? 0 : 'auto' }} onClick={() => setEditHealth(healthForm(health))}><Icon name="edit" size={14} />{health.declared ? t('Modifica', 'Edit') : t('Compila', 'Fill in')}</button>}
            </div>
            {revisions && (
              <div style={{ marginTop: 10, borderTop: '1px solid var(--hair)', paddingTop: 8 }}>
                {revisions.map((r) => (
                  <div key={r.id} className="t-sm" style={{ padding: '5px 0', color: 'var(--ink-2)' }}>
                    <b>{dateTimeLabel(r.changed_at, lang)}</b> · {r.changed_fields.map((f) => healthFieldLabel(f, t)).join(', ') || t('dichiarazione confermata', 'declaration confirmed')}
                    <span style={{ color: 'var(--muted)' }}> · {r.changed_by_name || ({ app: t('dalla cliente (app)', 'by the client (app)'), signature: t('alla firma', 'at signing') }[r.source] || '')}</span>
                  </div>
                ))}
              </div>
            )}
          </React.Fragment>
        )}
      </div>

      {/* ---- moduli in uso ---- */}
      <div style={{ display: 'flex', alignItems: 'center', marginBottom: 8 }}>
        <div className="t-meta" style={{ flex: 1 }}>{t('Moduli', 'Forms')}</div>
        {canWrite && documents.length > 0 && (
          <button className="dk-btn dk-btn--clay" style={{ height: 34, fontSize: 13 }} onClick={() => setSigning({})}><Icon name="edit" size={15} color="#fff" />{t('Fai firmare', 'Get it signed')}</button>
        )}
      </div>
      <div className="dk-card" style={{ padding: 6, boxShadow: 'none', border: '1px solid var(--hair)', marginBottom: 22 }}>
        {documents.map((d, i) => {
          const status = docStatus(d);
          const meta = docStatusMeta(status, t);
          const note = withdrawnNote(d, t, lang);
          return (
            <div key={d.document_id} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '11px 12px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 600, fontSize: 14 }}>{(lang === 'en' && d.title_en) || d.title_it}</div>
                <div className="t-sm" style={{ color: 'var(--muted-2)', fontSize: 11.5 }}>{kindLabel(d.kind, t)} · v{d.version}{note ? ` · ${note}` : ''}</div>
              </div>
              <span style={{ fontSize: 11.5, fontWeight: 700, color: meta.color, background: meta.tint, padding: '3px 9px', borderRadius: 99 }}>{meta.label}</span>
              {canWrite && status !== 'signed' && (
                <button className="dk-btn dk-btn--soft" style={{ height: 30, fontSize: 12.5, padding: '0 11px' }} onClick={() => setSigning({ documentId: d.document_id })}>{t('Fai firmare', 'Get it signed')}</button>
              )}
            </div>
          );
        })}
        {!documents.length && (
          <div className="t-sm" style={{ color: 'var(--muted)', padding: '11px 12px', lineHeight: 1.45 }}>{t('Nessun modulo in uso. I moduli da far firmare si creano in Impostazioni → Moduli e consensi.', 'No forms in use. Forms to sign are created in Settings → Forms & consents.')}</div>
        )}
      </div>

      {/* ---- firme raccolte ---- */}
      {signatures.length > 0 && (
        <React.Fragment>
          <div className="t-meta" style={{ marginBottom: 8 }}>{t('Firme raccolte', 'Collected signatures')}</div>
          <div className="dk-card" style={{ padding: 6, boxShadow: 'none', border: '1px solid var(--hair)' }}>
            {signatures.map((s, i) => (
              <button key={s.id} className="dk-row" onClick={() => openSignature(s.id)}
                style={{ width: '100%', display: 'flex', alignItems: 'center', gap: 10, padding: '11px 12px', border: 'none', borderTop: i ? '1px solid var(--hair)' : 'none', background: 'transparent', textAlign: 'left', cursor: 'pointer', opacity: s.valid ? 1 : 0.6 }}>
                <Icon name={s.valid ? 'check' : 'x'} size={16} color={s.valid ? 'var(--ok)' : 'var(--muted)'} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 600, fontSize: 13.5 }}>{(lang === 'en' && s.document_title_en) || s.document_title_it} <span style={{ color: 'var(--muted-2)', fontWeight: 500 }}>v{s.document_version}</span></div>
                  <div className="t-sm" style={{ color: 'var(--muted)', fontSize: 11.5 }}>
                    {dateTimeLabel(s.signed_at, lang)} · {signChannelLabel(s.channel, t)}{s.actor_name ? ' · ' + s.actor_name : ''}{!s.valid ? ' · ' + t('revocata', 'revoked') : ''}
                  </div>
                </div>
                <Icon name="chevR" size={15} color="var(--faint)" />
              </button>
            ))}
          </div>
        </React.Fragment>
      )}

      {signing && (
        <SignModal client={c} documents={documents} documentId={signing.documentId} health={health}
          onClose={() => setSigning(null)} onDone={reload} />
      )}

      {viewing && (
        <DkModal open onClose={() => { setViewing(null); setConfirmRevoke(false); }} width={620}
          title={docText(viewing.document, viewing.lang).title}
          sub={`v${viewing.document_version} · ${dateTimeLabel(viewing.signed_at, lang)} · ${signChannelLabel(viewing.channel, t)}`}>
          <div style={{ whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.55, color: 'var(--ink-2)', marginBottom: 12 }}>{docText(viewing.document, viewing.lang).body}</div>
          {docText(viewing.document, viewing.lang).warnings && (
            <div style={{ whiteSpace: 'pre-wrap', padding: '10px 12px', background: 'var(--warn-tint)', borderRadius: 10, fontSize: 13.5, marginBottom: 12 }}>{docText(viewing.document, viewing.lang).warnings}</div>
          )}
          {viewing.image_url && <img src={signatureImageSrc(viewing)} alt={t('Firma', 'Signature')} style={{ display: 'block', maxWidth: '100%', maxHeight: 180, border: '1px solid var(--hair)', borderRadius: 10, background: '#fff', marginBottom: 10 }} />}
          <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.6 }}>
            <div>{t('Firmato da', 'Signed by')} <b>{viewing.signer_name || '—'}</b>{viewing.actor_name ? ' · ' + t('raccolta da', 'collected by') + ' ' + viewing.actor_name : ''}</div>
            {viewing.ip && <div>IP {viewing.ip}{viewing.user_agent ? ' · ' + viewing.user_agent.slice(0, 80) : ''}</div>}
            <div title={viewing.content_hash}>{viewing.hash_matches ? t('Impronta del testo verificata (sha256)', 'Text fingerprint verified (sha256)') : t('Attenzione: l’impronta del testo non coincide', 'Warning: the text fingerprint does not match')}</div>
            {Object.keys(viewing.health_snapshot || {}).length > 0 && healthAlerts(viewing.health_snapshot, t).length > 0 && (
              <div>{t('Dichiarato alla firma', 'Declared at signing')}: {healthAlerts(viewing.health_snapshot, t).map((a) => `${a.label} ${a.text}`).join(' · ')}</div>
            )}
            {!viewing.valid && <div style={{ color: 'var(--danger)', fontWeight: 600 }}>{t('Revocata il', 'Revoked on')} {dateTimeLabel(viewing.revoked_at, lang)}{viewing.revoked_reason ? ' · ' + viewing.revoked_reason : ''}</div>}
          </div>
          {canWrite && viewing.valid && (
            <div style={{ display: 'flex', gap: 8, marginTop: 14, borderTop: '1px solid var(--hair)', paddingTop: 12 }}>
              <input value={revokeReason} onChange={(e) => setRevokeReason(e.target.value)} maxLength={300} placeholder={t('Motivo della revoca (facoltativo)', 'Reason for revoking (optional)')} style={{ ...fieldCss, flex: 1 }} />
              <button className="dk-btn dk-btn--ghost" style={{ color: 'var(--danger)' }} onClick={() => setConfirmRevoke(true)}><Icon name="x" size={15} color="var(--danger)" />{t('Revoca', 'Revoke')}</button>
            </div>
          )}
        </DkModal>
      )}

      <DkConfirm
        open={!!viewing && confirmRevoke}
        onClose={() => setConfirmRevoke(false)}
        onConfirm={revoke}
        busy={revoking}
        title={t('Revocare la firma?', 'Revoke the signature?')}
        message={viewing ? docText(viewing.document, viewing.lang).title : ''}
        detail={revokeConsequence(viewing, t)}
        confirmLabel={t('Revoca', 'Revoke')}
        cancelLabel={t('Annulla', 'Cancel')}
      />
    </div>
  );
}
