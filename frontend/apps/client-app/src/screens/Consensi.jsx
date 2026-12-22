// Consensi.jsx — «Privacy e consensi», dal Profilo: i moduli da firmare (firma
// col dito nel riquadro, o la spunta per quelli che non chiedono la firma), i
// moduli firmati con il testo e la data, le comunicazioni promozionali per
// canale con la revoca in un tocco, la dichiarazione di salute (allergie,
// sensibilità, controindicazioni: solo se il salone la raccoglie dall'app,
// altrimenti `health` arriva null). Si apre dentro il Profilo (`onBack` torna
// lì), che mostra la voce solo se il salone l'ha accesa. Dati da
// /api/consents/client/… (api/consents.js); logica pura in lib/consents.js.
import React from 'react';
import {
  Icon, SignaturePad, Toggle, fmtTime, healthBody, healthDraft, mediaUrl, rebaseHealth, toastApiError, writeHealth,
} from '@youty/shared';
import { useApp } from '../ctx.jsx';
import { useApiData } from '../hooks/useApiData.js';
import { ClientSubHead } from '../components/ClientSubHead.jsx';
import { NotLoaded } from '../components/NotLoaded.jsx';
import { sessionName } from '../lib/client.js';
import { fmtDayMed } from '../lib/dates.js';
import {
  getConsentDocument, getConsentSignature, getConsents, signConsent, updateConsentPreferences, updateHealth,
} from '../api/consents.js';
import {
  appSignBody, asksHealthAtSigning, channelRows, docText, promosOff, signProblem, signedList, toSign,
} from '../lib/consents.js';

const fieldCss = {
  width: '100%', boxSizing: 'border-box', border: '1px solid var(--hair)', borderRadius: 12, padding: '10px 12px',
  fontSize: 15, fontFamily: 'inherit', background: 'var(--surface, #fff)', color: 'var(--ink)', resize: 'vertical',
};

const HEALTH_LABELS = (t) => ({
  allergies: t('Allergie', 'Allergies'),
  sensitivities: t('Sensibilità (pelle, prodotti…)', 'Sensitivities (skin, products…)'),
  contraindications: t('Controindicazioni o patologie', 'Contraindications or conditions'),
  medications: t('Farmaci che assumi', 'Medications you take'),
  pregnancy: t('Gravidanza o allattamento', 'Pregnancy or breastfeeding'),
  notes: t('Altro da sapere', 'Anything else'),
});
const PREGNANCY = (t) => [
  ['', t('Preferisco non dirlo', 'Prefer not to say')],
  ['no', t('No', 'No')],
  ['pregnant', t('Sono in gravidanza', 'I am pregnant')],
  ['breastfeeding', t('Sto allattando', 'I am breastfeeding')],
];

export default function Consensi({ onBack }) {
  const { t, lang, brand, fireToast } = useApp();
  const { data, error, setData, reload } = useApiData(getConsents, [], { onError: (e) => toastApiError(e, fireToast, t) });
  const [open, setOpen] = React.useState(null); // { kind: 'doc' | 'sig' | 'health', id? }
  const [busy, setBusy] = React.useState(false);
  // Il modulo o la dichiarazione sono cambiati mentre lei era dentro: si rilegge
  // sotto lo schermo aperto. La bozza prende la dichiarazione nuova senza perdere
  // niente (`useHealthDraft`), l'elenco i moduli di adesso.
  const refresh = async () => setData(await getConsents());
  // Il salone ha pubblicato una versione nuova del modulo aperto: ha un altro id.
  // Si torna all'elenco riletto; con quello di prima si riapriva la versione
  // vecchia, che non c'è più, e lo schermo restava in caricamento (12-05 della
  // revisione del 22/12/2026).
  const outdated = (id) => refresh().catch(() => {})
    .then(() => setOpen((o) => (o?.kind === 'doc' && o.id === id ? null : o)));

  const setPrefs = async (body, okMsg) => {
    if (busy) return;
    setBusy(true);
    try {
      const prefs = await updateConsentPreferences(body);
      setData((d) => (d ? { ...d, preferences: prefs } : d));
      fireToast({ msg: okMsg, icon: 'check' });
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setBusy(false); }
  };

  if (open?.kind === 'doc') {
    return <DocSign id={open.id} health={data?.health} refresh={refresh} onOutdated={() => outdated(open.id)}
      onBack={() => setOpen(null)} onSigned={() => { setOpen(null); reload(); }} />;
  }
  if (open?.kind === 'sig') return <SignedDoc id={open.id} onBack={() => setOpen(null)} />;
  if (open?.kind === 'health') {
    return <HealthForm health={data?.health} refresh={refresh} onBack={() => setOpen(null)} onSaved={() => { setOpen(null); reload(); }} />;
  }

  const pending = toSign(data?.documents);
  const signed = signedList(data?.signatures);
  const prefs = data?.preferences;
  const health = data?.health;

  return (
    <div style={{ paddingBottom: 30 }}>
      <ClientSubHead brand={brand} title={t('Privacy e consensi', 'Privacy & consents')} onBack={onBack} />
      <div style={{ padding: '4px 22px' }} className="stagger">
        {!data && !error && <div className="skel" style={{ height: 160, borderRadius: 'var(--r-md)', marginBottom: 20 }} />}
        {!data && error && <NotLoaded what={t('questa pagina', 'this page')} onRetry={reload} t={t} />}

        {pending.length > 0 && (
          <React.Fragment>
            <div className="t-meta" style={{ marginBottom: 10 }}>{t('Da firmare', 'To sign')}</div>
            {pending.map((d) => (
              <button key={d.document_id} className="press card" onClick={() => setOpen({ kind: 'doc', id: d.document_id })}
                style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 12, padding: 16, marginBottom: 10 }}>
                <Icon name="edit" size={20} color="var(--brand)" />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 15 }}>{(lang === 'en' && d.title_en) || d.title_it}</div>
                  <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>
                    {d.status === 'outdated' ? t('Aggiornato: rileggi e firma di nuovo', 'Updated: read and sign again') : t('Leggi e firma', 'Read and sign')}
                  </div>
                </div>
                <Icon name="chevR" size={18} color="var(--muted)" />
              </button>
            ))}
            <div style={{ height: 10 }} />
          </React.Fragment>
        )}

        {prefs && (
          <React.Fragment>
            <div className="t-meta" style={{ marginBottom: 10 }}>{t('Offerte e promozioni', 'Offers and promotions')}</div>
            <div className="card" style={{ padding: 4, marginBottom: 8, boxShadow: 'none', border: '1px solid var(--hair)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '13px 13px' }}>
                <Icon name="gift" size={18} color="var(--brand)" />
                <span style={{ flex: 1, fontSize: 14.5, fontWeight: 600 }}>{t('Ricevo offerte e novità', 'I get offers and news')}</span>
                <Toggle on={prefs.marketing} label={t('Offerte e promozioni', 'Offers and promotions')}
                  onChange={(v) => setPrefs({ marketing: v }, v ? t('Riceverai offerte e novità dal salone', 'You will receive offers and news from the salon') : t('Non riceverai più offerte e promozioni', 'You will no longer receive offers and promotions'))} />
              </div>
              {channelRows(prefs, t).map((row) => (
                <div key={row.channel} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '11px 13px 11px 43px', borderTop: '1px solid var(--hair)', opacity: row.disabled ? 0.5 : 1 }}>
                  <span className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>{row.label}</span>
                  <Toggle on={row.on && !row.disabled} label={row.label}
                    onChange={(v) => (row.disabled ? null : setPrefs({ channels: { [row.channel]: v } }, v ? t(`${row.label}: attivato`, `${row.label}: on`) : t(`${row.label}: revocato`, `${row.label}: off`)))} />
                </div>
              ))}
            </div>
            <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 20, lineHeight: 1.45 }}>
              {t('Puoi cambiare idea quando vuoi: vale subito, anche per i messaggi già programmati. Conferme e promemoria degli appuntamenti non sono promozioni.', 'You can change your mind any time: it applies at once, even to messages already scheduled. Appointment confirmations and reminders are not promotions.')}
            </div>
          </React.Fragment>
        )}

        {health && (
          <React.Fragment>
            <div className="t-meta" style={{ marginBottom: 10 }}>{t('La tua salute', 'Your health')}</div>
            <button className="press card" onClick={() => setOpen({ kind: 'health' })}
              style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 12, padding: 16, marginBottom: 20 }}>
              <Icon name="heart" size={20} color="var(--brand)" />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 700, fontSize: 15 }}>{t('Allergie e controindicazioni', 'Allergies and contraindications')}</div>
                <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {health.declared
                    ? (health.allergies || health.contraindications || health.sensitivities || t('Nessuna allergia dichiarata', 'No allergies declared'))
                    : t('Dicci se hai allergie: il trattamento sarà più sicuro', 'Tell us about any allergies: your treatment will be safer')}
                </div>
              </div>
              <Icon name="chevR" size={18} color="var(--muted)" />
            </button>
          </React.Fragment>
        )}

        {signed.length > 0 && (
          <React.Fragment>
            <div className="t-meta" style={{ marginBottom: 10 }}>{t('Firmati', 'Signed')}</div>
            <div className="card" style={{ padding: 4, marginBottom: 20, boxShadow: 'none', border: '1px solid var(--hair)' }}>
              {signed.map((s, i) => (
                <button key={s.id} className="press" onClick={() => setOpen({ kind: 'sig', id: s.id })}
                  style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 12, padding: '13px 13px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                  <Icon name="check" size={18} color="var(--ok, #3F9D58)" />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: 14.5 }}>{(lang === 'en' && s.document_title_en) || s.document_title_it}</div>
                    <div className="t-sm" style={{ color: 'var(--muted)' }}>{fmtDayMed(s.signed_at, lang)} · {fmtTime(s.signed_at)}</div>
                    {promosOff(s, prefs) && <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Poi hai spento offerte e promozioni', 'You then turned off offers and promotions')}</div>}
                  </div>
                  <Icon name="chevR" size={16} color="var(--muted)" />
                </button>
              ))}
            </div>
          </React.Fragment>
        )}

        {data && !pending.length && !signed.length && (
          <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.5, marginBottom: 20 }}>
            {t('Nessun modulo da firmare.', 'No forms to sign.')}
          </div>
        )}
      </div>
    </div>
  );
}

/* La bozza della dichiarazione. Se il salone la cambia mentre lei scrive, le voci
 * che non ha toccato prendono il valore nuovo e le sue restano (health.js di
 * @youty/shared): 11-02 della revisione del 22/12/2026. */
function useHealthDraft(health) {
  const [draft, setDraft] = React.useState(() => healthDraft(health));
  React.useEffect(() => { setDraft((d) => rebaseHealth(d, health)); }, [health]);
  return [draft, (field, value) => setDraft((d) => writeHealth(d, field, value))];
}

/* I campi della dichiarazione, alla firma e nella sua pagina. */
function HealthInputs({ draft, onWrite, fields, t }) {
  const labels = HEALTH_LABELS(t);
  const pregnancy = PREGNANCY(t);
  return (
    <React.Fragment>
      {draft.news.length > 0 && (
        <div data-news role="status" style={{ display: 'flex', gap: 10, padding: '12px 14px', background: 'var(--warn-tint)', borderRadius: 'var(--r-md)', marginBottom: 14 }}>
          <Icon name="alert" size={18} color="var(--warn)" />
          <div className="t-sm" style={{ lineHeight: 1.45 }}>
            {t('Nel frattempo il salone ha aggiornato', 'Meanwhile the salon updated')}: {draft.news.map((f) => labels[f]).join(', ')}. {t('Controlla prima di proseguire.', 'Check before you go on.')}
          </div>
        </div>
      )}
      {fields.map((f) => {
        const other = draft.theirs[f];
        return (
          <label key={f} style={{ display: 'block', marginBottom: 12 }}>
            <div className="t-sm" style={{ fontWeight: 600, marginBottom: 4 }}>{labels[f]}</div>
            {f === 'pregnancy' ? (
              <select value={draft.form[f]} onChange={(e) => onWrite(f, e.target.value)} style={fieldCss}>
                {pregnancy.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            ) : (
              <textarea rows={2} maxLength={2000} value={draft.form[f]} placeholder={t('Nessuna', 'None')} onChange={(e) => onWrite(f, e.target.value)} style={fieldCss} />
            )}
            {other !== undefined && (
              <div data-theirs className="t-sm" style={{ color: 'var(--warn)', fontWeight: 600, marginTop: 4, whiteSpace: 'pre-wrap' }}>
                {other
                  ? t('Il salone ha scritto', 'The salon wrote') + ': ' + (f === 'pregnancy' ? (pregnancy.find(([v]) => v === other) || [])[1] : other)
                  : t('Il salone ha svuotato questo campo', 'The salon cleared this field')}
              </div>
            )}
          </label>
        );
      })}
    </React.Fragment>
  );
}

/* Leggere e firmare un modulo (esportato per i test). */
export function DocSign({ id, health, refresh, onBack, onOutdated, onSigned }) {
  const { t, lang, brand, client, fireToast } = useApp();
  const { data: doc, error, reload } = useApiData(() => getConsentDocument(id), [id], {
    onError: (e) => { toastApiError(e, fireToast, t); if (e?.status === 404) onOutdated(); },
  });
  const [pad, setPad] = React.useState({ valid: false, png: null });
  const [accepted, setAccepted] = React.useState(false);
  const [name, setName] = React.useState(() => sessionName(client));   // vuoto: il server mette quello della scheda
  const [draft, onWrite] = useHealthDraft(health);
  const [busy, setBusy] = React.useState(false);

  const submit = async () => {
    if (busy) return;
    const problem = signProblem(doc, { valid: pad.valid, accepted }, t);
    if (problem) { fireToast({ msg: problem, icon: 'info' }); return; }
    setBusy(true);
    try {
      // La data della dichiarazione che ha davanti parte sempre: firmando la conferma.
      const declared = asksHealthAtSigning(doc, health) ? healthBody(draft, { always: true }) : null;
      await signConsent(appSignBody(doc, { lang, name, png: pad.png, accepted, health: declared }));
      fireToast({ msg: t('Grazie, modulo firmato', 'Thank you, form signed'), icon: 'check' });
      onSigned();
    } catch (err) {
      if (err?.status === 412) {
        await refresh().then(
          () => fireToast({ msg: t('Le informazioni sulla tua salute sono cambiate: controllale e tocca di nuovo «Firma»', 'Your health information has changed: check it and tap “Sign” again'), icon: 'info' }),
          (e) => toastApiError(e, fireToast, t),
        );
      } else toastApiError(err, fireToast, t);
      if (err?.status === 409) await onOutdated();
    } finally { setBusy(false); }
  };

  const text = doc ? docText(doc, lang) : null;
  return (
    <div style={{ paddingBottom: 40 }}>
      <ClientSubHead brand={brand} title={text ? text.title : t('Modulo', 'Form')} onBack={onBack} />
      <div style={{ padding: '4px 22px' }}>
        {!doc && (!error || error.status === 404) && <div className="skel" style={{ height: 240, borderRadius: 'var(--r-md)' }} />}
        {!doc && error && error.status !== 404 && <NotLoaded what={t('il modulo', 'the form')} onRetry={reload} t={t} />}
        {doc && (
          <React.Fragment>
            <div className="card" style={{ padding: 18, whiteSpace: 'pre-wrap', fontSize: 15, lineHeight: 1.6, marginBottom: 14, boxShadow: 'none', border: '1px solid var(--hair)' }}>{text.body}</div>
            {text.warnings && (
              <div style={{ display: 'flex', gap: 10, padding: '13px 14px', background: 'var(--warn-tint)', borderRadius: 'var(--r-md)', marginBottom: 16 }}>
                <Icon name="alert" size={18} color="var(--warn)" />
                <div style={{ whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.5 }}>
                  <div style={{ fontWeight: 700, marginBottom: 2 }}>{t('Avvertenze e controindicazioni', 'Warnings and contraindications')}</div>
                  {text.warnings}
                </div>
              </div>
            )}

            {asksHealthAtSigning(doc, health) && (
              <div style={{ marginBottom: 16 }}>
                <div className="t-meta" style={{ marginBottom: 8 }}>{t('Conferma o aggiorna', 'Confirm or update')}</div>
                <HealthInputs draft={draft} onWrite={onWrite} t={t} fields={['allergies', 'sensitivities', 'contraindications', 'medications', 'pregnancy']} />
              </div>
            )}

            <label style={{ display: 'block', marginBottom: 12 }}>
              <div className="t-sm" style={{ fontWeight: 600, marginBottom: 4 }}>{t('Nome e cognome', 'Full name')}</div>
              <input value={name} maxLength={160} onChange={(e) => setName(e.target.value)} style={fieldCss} />
            </label>

            {doc.requires_signature ? (
              <SignaturePad height={180} onChange={setPad} labels={{ clear: t('Cancella', 'Clear'), hint: t('Firma qui col dito', 'Sign here with your finger') }} />
            ) : (
              <label style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '14px 14px', background: 'var(--paper-2)', borderRadius: 'var(--r-md)' }}>
                <input type="checkbox" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} style={{ width: 20, height: 20 }} />
                <span style={{ fontWeight: 600, fontSize: 14.5 }}>{t('Ho letto e accetto', 'I have read and accept')}</span>
              </label>
            )}

            <button className="btn btn--brand btn--block press" style={{ marginTop: 18 }} aria-disabled={busy} onClick={submit}>
              {t('Firma', 'Sign')}
            </button>
            <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 10, lineHeight: 1.45, textAlign: 'center' }}>
              {t('Firma elettronica semplice: salviamo il testo firmato con data, ora e dispositivo.', 'Simple electronic signature: we keep the signed text with date, time and device.')}
            </div>
          </React.Fragment>
        )}
      </div>
    </div>
  );
}

/* Un modulo firmato: testo, data e la sua firma (esportato per i test). */
export function SignedDoc({ id, onBack }) {
  const { t, lang, brand, fireToast } = useApp();
  const { data: sig, error, reload } = useApiData(() => getConsentSignature(id), [id], { onError: (e) => toastApiError(e, fireToast, t) });
  const text = sig ? docText(sig.document, sig.lang || lang) : null;
  return (
    <div style={{ paddingBottom: 40 }}>
      <ClientSubHead brand={brand} title={text ? text.title : t('Modulo firmato', 'Signed form')} onBack={onBack} />
      <div style={{ padding: '4px 22px' }}>
        {!sig && !error && <div className="skel" style={{ height: 240, borderRadius: 'var(--r-md)' }} />}
        {!sig && error && <NotLoaded what={t('il modulo firmato', 'the signed form')} onRetry={reload} t={t} />}
        {sig && (
          <React.Fragment>
            <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 10 }}>
              {t('Firmato il', 'Signed on')} {fmtDayMed(sig.signed_at, lang)} · {fmtTime(sig.signed_at)} · v{sig.document_version}
            </div>
            <div className="card" style={{ padding: 18, whiteSpace: 'pre-wrap', fontSize: 15, lineHeight: 1.6, marginBottom: 14, boxShadow: 'none', border: '1px solid var(--hair)' }}>{text.body}</div>
            {text.warnings && <div style={{ whiteSpace: 'pre-wrap', padding: '12px 14px', background: 'var(--warn-tint)', borderRadius: 'var(--r-md)', marginBottom: 14, fontSize: 14 }}>{text.warnings}</div>}
            {/* relativa (/media/…?t=…): va chiesta al dominio dell'API, non a quello dell'app */}
            {sig.image_url && <img src={mediaUrl(sig.image_url)} alt={t('La tua firma', 'Your signature')} style={{ display: 'block', maxWidth: '100%', maxHeight: 160, background: '#fff', border: '1px solid var(--hair)', borderRadius: 12 }} />}
          </React.Fragment>
        )}
      </div>
    </div>
  );
}

/* La dichiarazione di salute (esportata per i test). */
export function HealthForm({ health, refresh, onBack, onSaved }) {
  const { t, brand, fireToast } = useApp();
  const [draft, onWrite] = useHealthDraft(health);
  const [busy, setBusy] = React.useState(false);

  const save = async () => {
    if (busy) return;
    const body = healthBody(draft);
    if (!body) { onBack(); return; }
    setBusy(true);
    try {
      await updateHealth(body);
      fireToast({ msg: t('Grazie, salvato', 'Thank you, saved'), icon: 'check' });
      onSaved();
    } catch (err) {
      // 412: l'ha cambiata il salone nel frattempo. Si rilegge restando qui: prima
      // la pagina si chiudeva e quello che lei aveva scritto andava perso.
      if (err?.status === 412) {
        await refresh().then(
          () => fireToast({ msg: t('Nel frattempo il salone ha aggiornato queste informazioni: controlla e salva di nuovo', 'Meanwhile the salon updated this information: check it and save again'), icon: 'info' }),
          (e) => toastApiError(e, fireToast, t),
        );
      } else toastApiError(err, fireToast, t);
    } finally { setBusy(false); }
  };

  return (
    <div style={{ paddingBottom: 40 }}>
      <ClientSubHead brand={brand} title={t('Allergie e controindicazioni', 'Allergies and contraindications')} onBack={onBack} />
      <div style={{ padding: '4px 22px' }}>
        <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 14, lineHeight: 1.5 }}>
          {t('Le vede solo il personale del salone, per fare i trattamenti in sicurezza. Puoi aggiornarle quando vuoi.', 'Only the salon staff can see them, to carry out treatments safely. You can update them any time.')}
        </div>
        <HealthInputs draft={draft} onWrite={onWrite} t={t} fields={['allergies', 'sensitivities', 'contraindications', 'medications', 'notes', 'pregnancy']} />
        <button className="btn btn--brand btn--block press" style={{ marginTop: 6 }} aria-disabled={busy} onClick={save}>{t('Salva', 'Save')}</button>
      </div>
    </div>
  );
}
