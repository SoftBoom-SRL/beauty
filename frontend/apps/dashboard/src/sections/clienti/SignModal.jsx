// SignModal.jsx — «Fai firmare»: il modulo a schermo intero da dare in mano
// alla cliente sul tablet del salone. Si sceglie il modulo (se non arriva già
// scelto), la cliente legge il testo nella sua lingua con le avvertenze in
// evidenza, conferma la dichiarazione di salute e firma col dito nel
// riquadro (SignaturePad di @youty/shared). In alternativa lo staff registra
// il modulo cartaceo o l'accettazione con la spunta. Le regole su cosa manca
// per firmare e sul corpo da mandare sono in consents.js.
import React, { useEffect, useState } from 'react';
import { Icon, SignaturePad, healthBody, healthDraft, rebaseHealth, toastApiError, writeHealth } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { useEscLayer } from '../../ui/layers.js';
import DkSeg from '../../ui/DkSeg.jsx';
import { clientConsentsApi, consentDocsApi } from '../../api/consents.js';
import HealthFields from './HealthFields.jsx';
import { docStatus, docStatusMeta, docText, kindLabel, signBlocker, signBody } from './consents.js';

const fieldCss = {
  width: '100%', boxSizing: 'border-box', border: '1px solid var(--hair)', borderRadius: 10, padding: '9px 11px',
  fontSize: 14, fontFamily: 'var(--sans)', background: 'var(--surface)', color: 'var(--ink)', resize: 'vertical',
};

const NO_DRAWING = { valid: false, png: null }; // il riquadro della firma ancora vuoto

/**
 * `client`: { id, full_name, lang }; `documents`: righe di stato del server
 * ({ document_id, title_it, status, … }); `documentId` per partire da un
 * modulo; `health`: la dichiarazione salvata; `appointmentId` per legare la
 * firma alla visita. `onDone()` dopo la firma.
 */
export default function SignModal({ client, documents, documentId, health, appointmentId, onClose, onDone }) {
  const { t, fireToast } = useDash();
  const [rows, setRows] = useState(documents || []);
  const [doc, setDoc] = useState(null);           // il modulo completo, col testo
  const [loadingDoc, setLoadingDoc] = useState(false);
  const [readLang, setReadLang] = useState(client?.lang === 'en' ? 'en' : 'it');
  const [channel, setChannel] = useState('tablet');
  const [signerName, setSignerName] = useState(client?.full_name || '');
  const [pad, setPad] = useState(NO_DRAWING);
  const [accepted, setAccepted] = useState(false);
  const [draft, setDraft] = useState(() => healthDraft(health));
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  useEscLayer(true, () => { if (!busy) onClose(); });

  const pick = async (id) => {
    setLoadingDoc(true);
    try {
      const full = await consentDocsApi.get(id);
      setDoc(full);
      setChannel(full.requires_signature ? 'tablet' : 'staff');
      setPad(NO_DRAWING);
      setAccepted(false);
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setLoadingDoc(false); }
  };
  const pickChannel = (v) => {
    if (v === channel) return;
    setChannel(v);
    setAccepted(false);
    // Tornando da «Modulo cartaceo» il riquadro è nuovo e bianco, ma «Firma»
    // restava accesa e registrava il disegno di prima, che nessuno vedeva più
    // (11-11 della revisione del 22/12/2026).
    setPad(NO_DRAWING);
  };
  // Il modulo indicato da chi apre: lo si carica all'apertura.
  useEffect(() => { if (documentId) pick(documentId); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // La dichiarazione cambiata altrove mentre lei legge entra nella bozza.
  useEffect(() => { setDraft((d) => rebaseHealth(d, health)); }, [health]);
  useEffect(() => { setRows(documents || []); }, [documents]);
  /* Il modulo o la dichiarazione sono cambiati mentre lei leggeva: si rileggono. */
  const refresh = async () => {
    const now = await clientConsentsApi.get(client.id);
    setRows(now.documents);
    setDraft((d) => rebaseHealth(d, now.health));
  };

  const submit = async () => {
    if (busy || !doc) return;
    const blocker = signBlocker({ document: doc, channel, valid: pad.valid, accepted }, t);
    if (blocker) { fireToast({ msg: blocker, icon: 'info' }); return; }
    setBusy(true);
    try {
      // Firmando si conferma la dichiarazione che si ha davanti: parte sempre la
      // sua data, e se nel frattempo è cambiata il server si ferma (412). Senza,
      // la firma portava la copia di un'allergia che lei non aveva visto, o ne
      // cancellava una appena scritta (11-02 della revisione del 22/12/2026).
      await clientConsentsApi.sign(client.id, signBody({
        document: doc, channel, lang: readLang, signerName, png: pad.png, accepted,
        appointmentId, health: showHealth ? healthBody(draft, { always: true }) : null,
      }));
      setDone(true);
      onDone && onDone();
    } catch (err) {
      const changed = err?.status === 412;     // la dichiarazione di salute
      if (!changed) toastApiError(err, fireToast, t);
      if (changed || err?.status === 409) {
        try {
          await refresh();
          // Il modulo aperto e la firma nel riquadro restano dove sono.
          if (changed) fireToast({ msg: tc('La dichiarazione di salute è cambiata: controllala e premi di nuovo «Firma»', 'The health declaration has changed: check it and press “Sign” again'), icon: 'info' });
        } catch (e) { toastApiError(e, fireToast, t); }
      }
      // 409: il modulo è cambiato mentre lo si leggeva → si torna alla scelta,
      // riletta: la versione nuova ha un altro id, e dall'elenco di prima si
      // riapriva la vecchia, che non si può più firmare (12-05, 22/12/2026).
      if (err?.status === 409) setDoc(null);
    } finally { setBusy(false); }
  };

  // I testi per la cliente seguono la lingua in cui legge il modulo, non
  // quella della dashboard: il tablet passa a lei.
  const tc = (it, en) => (readLang === 'en' ? en : it);
  const text = doc ? docText(doc, readLang) : null;
  const needsDrawing = doc && doc.requires_signature && channel !== 'paper';
  const channelOptions = doc?.requires_signature
    ? [{ value: 'tablet', label: t('Firma sul tablet', 'Sign on tablet') }, { value: 'paper', label: t('Modulo cartaceo', 'Paper form') }]
    : [{ value: 'staff', label: t('Accettazione', 'Acceptance') }, { value: 'paper', label: t('Modulo cartaceo', 'Paper form') }];
  const showHealth = doc && (doc.kind === 'informed' || doc.kind === 'other');

  return (
    <div role="dialog" aria-modal="true" style={{ position: 'fixed', inset: 0, zIndex: 400, background: 'var(--paper, #faf7f2)', display: 'flex', flexDirection: 'column' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '14px 22px', borderBottom: '1px solid var(--hair)', background: 'var(--surface)' }}>
        {doc && !done && !documentId && (
          <button className="dk-iconbtn" onClick={() => setDoc(null)} aria-label={t('Indietro', 'Back')}><Icon name="chevL" size={18} /></button>
        )}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontFamily: 'var(--serif)', fontSize: 21, fontWeight: 500 }}>{done ? t('Firmato', 'Signed') : text ? text.title : t('Fai firmare', 'Get it signed')}</div>
          <div className="t-sm" style={{ color: 'var(--muted)' }}>{client?.full_name}</div>
        </div>
        {doc && !done && <DkSeg value={readLang} onChange={setReadLang} options={[{ value: 'it', label: 'Italiano' }, { value: 'en', label: 'English' }]} />}
        <button className="dk-iconbtn" onClick={onClose} disabled={busy} aria-label={t('Chiudi', 'Close')}><Icon name="x" size={19} /></button>
      </div>

      <div style={{ flex: 1, overflowY: 'auto' }}>
        <div style={{ maxWidth: 760, margin: '0 auto', padding: '22px 22px 40px' }}>
          {done && (
            <div style={{ textAlign: 'center', padding: '60px 10px' }}>
              <div style={{ width: 64, height: 64, borderRadius: 99, background: 'var(--ok-tint)', display: 'grid', placeItems: 'center', margin: '0 auto 16px' }}><Icon name="check" size={30} color="var(--ok)" /></div>
              <div style={{ fontSize: 20, fontWeight: 700, marginBottom: 6 }}>{t('Grazie, modulo firmato', 'Thank you, form signed')}</div>
              <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 22 }}>{t('La firma è salvata nella scheda cliente con data, ora e testo firmato.', 'The signature is saved on the client card with date, time and signed text.')}</div>
              <button className="dk-btn dk-btn--clay" onClick={onClose}>{t('Chiudi', 'Close')}</button>
            </div>
          )}

          {!done && !doc && (
            loadingDoc ? <div className="skel" style={{ height: 220, borderRadius: 16 }} /> : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div className="t-meta" style={{ marginBottom: 4 }}>{t('Quale modulo?', 'Which form?')}</div>
                {rows.map((d) => {
                  const meta = docStatusMeta(docStatus(d), t);
                  return (
                    <button key={d.document_id} className="dk-card dk-row" onClick={() => pick(d.document_id)}
                      style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '15px 17px', border: '1px solid var(--hair)', boxShadow: 'none', textAlign: 'left', cursor: 'pointer' }}>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontWeight: 700 }}>{(readLang === 'en' && d.title_en) || d.title_it}</div>
                        <div className="t-sm" style={{ color: 'var(--muted)' }}>{kindLabel(d.kind, t)} · v{d.version}</div>
                      </div>
                      <span style={{ fontSize: 11.5, fontWeight: 700, color: meta.color, background: meta.tint, padding: '3px 9px', borderRadius: 99 }}>{meta.label}</span>
                      <Icon name="chevR" size={15} color="var(--faint)" />
                    </button>
                  );
                })}
                {!rows.length && <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Nessun modulo da firmare: creali da Impostazioni → Moduli e consensi.', 'No forms to sign: create them in Settings → Forms & consents.')}</div>}
              </div>
            )
          )}

          {!done && doc && (
            <React.Fragment>
              <div className="dk-card" style={{ padding: '20px 22px', boxShadow: 'none', border: '1px solid var(--hair)', whiteSpace: 'pre-wrap', fontSize: 15.5, lineHeight: 1.6, color: 'var(--ink)', marginBottom: 14 }}>
                {text.body}
              </div>
              {text.warnings && (
                <div style={{ display: 'flex', gap: 10, padding: '14px 16px', background: 'var(--warn-tint)', borderRadius: 14, marginBottom: 18 }}>
                  <Icon name="alert" size={18} color="var(--warn)" style={{ flexShrink: 0, marginTop: 2 }} />
                  <div style={{ whiteSpace: 'pre-wrap', fontSize: 14.5, lineHeight: 1.55, color: 'var(--ink-2)' }}>
                    <div style={{ fontWeight: 700, marginBottom: 3 }}>{tc('Avvertenze e controindicazioni', 'Warnings and contraindications')}</div>
                    {text.warnings}
                  </div>
                </div>
              )}

              {showHealth && (
                <div style={{ marginBottom: 18 }}>
                  <div className="t-meta" style={{ marginBottom: 8 }}>{tc('Dichiarazione di salute (conferma o aggiorna)', 'Health declaration (confirm or update)')}</div>
                  <HealthFields draft={draft} onWrite={(f, v) => setDraft((d) => writeHealth(d, f, v))} t={tc} inputStyle={fieldCss} minWidth={220}
                    placeholder={tc('Nessuna', 'None')} fields={['allergies', 'sensitivities', 'contraindications', 'medications', 'pregnancy']} />
                </div>
              )}

              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
                <DkSeg value={channel} onChange={pickChannel} options={channelOptions} />
                <input value={signerName} onChange={(e) => setSignerName(e.target.value)} maxLength={160}
                  placeholder={tc('Nome e cognome', 'Full name')} aria-label={tc('Nome e cognome', 'Full name')}
                  style={{ ...fieldCss, width: 'auto', flex: 1, minWidth: 180 }} />
              </div>

              {needsDrawing ? (
                <SignaturePad height={220} onChange={setPad}
                  labels={{ clear: tc('Cancella', 'Clear'), hint: tc('Firma qui col dito o con la penna', 'Sign here with your finger or pen') }} />
              ) : (
                <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', padding: '13px 15px', background: 'var(--surface-2)', borderRadius: 12 }}>
                  <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />
                  <span style={{ fontWeight: 600, fontSize: 14 }}>
                    {channel === 'paper'
                      ? t('La cliente ha firmato il modulo cartaceo (il foglio resta al salone)', 'The client signed the paper form (the salon keeps the sheet)')
                      : tc('Ho letto e accetto', 'I have read and accept')}
                  </span>
                </label>
              )}

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 18 }}>
                <button className="dk-btn dk-btn--ghost" onClick={onClose} disabled={busy}>{t('Annulla', 'Cancel')}</button>
                <button className="dk-btn dk-btn--clay" aria-disabled={busy || !!signBlocker({ document: doc, channel, valid: pad.valid, accepted }, t)} onClick={submit} style={{ minWidth: 150 }}>
                  <Icon name="check" size={17} color="#fff" />{tc('Firma', 'Sign')}
                </button>
              </div>
            </React.Fragment>
          )}
        </div>
      </div>
    </div>
  );
}
