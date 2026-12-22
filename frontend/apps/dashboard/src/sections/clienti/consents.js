// consents.js — logica pura della scheda «Moduli e salute» e degli avvisi in
// agenda (provata in test/consensi.test.js): etichette di moduli, canali e
// fonti, stato della cliente rispetto a un modulo, la dichiarazione di salute
// in evidenza, il corpo dei salvataggi, cosa manca per poter firmare.
import { mediaUrl } from '@youty/shared';
import { dateLabel } from './helpers.js';

export const CHANNELS = ['whatsapp', 'email', 'sms', 'phone'];
export const HEALTH_FIELDS = ['allergies', 'sensitivities', 'contraindications', 'medications', 'pregnancy', 'notes'];

export const kindLabel = (kind, t) => ({
  privacy: t('Informativa privacy', 'Privacy notice'),
  informed: t('Consenso informato', 'Informed consent'),
  marketing: t('Consenso marketing', 'Marketing consent'),
  other: t('Altro modulo', 'Other form'),
}[kind] || kind);

export const channelLabel = (channel, t) => ({
  whatsapp: 'WhatsApp',
  email: 'Email',
  sms: 'SMS',
  phone: t('Telefono', 'Phone'),
}[channel] || channel);

/** Da dove è arrivato un consenso: la fonte vuota sono le righe scritte prima
 *  che scheda cliente e modulo contatti la dicessero. */
export const sourceLabel = (source, t) => ({
  dashboard: t('Dashboard', 'Dashboard'),
  app: t('App cliente', 'Client app'),
  signature: t('Firma di un modulo', 'Form signature'),
  import: 'Import',
  form: t('Modulo contatti', 'Contact form'),
}[source] || t('Scheda cliente o modulo contatti', 'Client card or contact form'));

export const signChannelLabel = (channel, t) => ({
  tablet: t('Tablet in salone', 'Salon tablet'),
  app: t('App cliente', 'Client app'),
  paper: t('Modulo cartaceo', 'Paper form'),
  staff: t('Registrato dallo staff', 'Recorded by staff'),
}[channel] || channel);

/**
 * La linguetta «Moduli e salute» della scheda: solo per chi ha il permesso
 * Clienti, che è quello che il server chiede per leggerla. Chi aveva solo
 * l'Agenda la apriva e riceveva un 403 con la pagina bianca; le allergie le
 * vede già nell'avviso del dettaglio della visita.
 */
export const formsTabVisible = (hasScope) => !!hasScope?.('clients');

/**
 * Per chi firma: { id, full_name, lang }. Nel dettaglio della visita la
 * cliente arriva ridotta (senza lingua) e il modulo si apriva sempre in
 * italiano; `detail` è la scheda completa, con la lingua della cliente.
 */
export const signerOf = (mini, detail) => ({
  id: mini?.id ?? detail?.id,
  full_name: mini?.full_name || detail?.full_name || '',
  lang: detail?.lang || mini?.lang || 'it',
});

/**
 * Lo stato da mostrare per un modulo: privacy e marketing si spengono anche
 * dalla scheda o dall'app e la firma resta. «Firmato» in verde diceva il
 * contrario di quello che leggono gli invii, e a chi ci ripensava non si
 * poteva più far firmare (07-08 della revisione del 22/12/2026).
 */
export const docStatus = (d) => (d?.status === 'signed' && d.consent_withdrawn ? 'withdrawn' : d?.status);

/** «firmato, poi consenso tolto il 3 mar 2026», o '' se il consenso c'è. */
export function withdrawnNote(d, t, lang) {
  if (!d?.consent_withdrawn) return '';
  const day = dateLabel(d.consent_withdrawn_at, lang);
  return day ? t(`firmato, poi consenso tolto il ${day}`, `signed, then consent withdrawn on ${day}`) : t('firmato, poi consenso tolto', 'signed, then consent withdrawn');
}

/** Stato della cliente rispetto alla versione in uso di un modulo (`docStatus`). */
export function docStatusMeta(status, t) {
  if (status === 'signed') return { label: t('Firmato', 'Signed'), color: 'var(--ok)', tint: 'var(--ok-tint)' };
  if (status === 'withdrawn') return { label: t('Consenso tolto', 'Consent withdrawn'), color: 'var(--muted)', tint: 'var(--surface-2)' };
  if (status === 'outdated') return { label: t('Da rinnovare', 'To renew'), color: 'var(--warn)', tint: 'var(--warn-tint)' };
  return { label: t('Da firmare', 'To sign'), color: 'var(--muted)', tint: 'var(--surface-2)' };
}

/** La riga del registro dei consensi, in parole. */
export function eventSentence(e, t, lang) {
  const title = (lang === 'en' && e.document_title_en) || e.document_title_it || '';
  if (e.kind === 'channel') {
    const ch = channelLabel(e.channel, t);
    return e.granted ? t(`Marketing via ${ch} attivato`, `Marketing via ${ch} enabled`) : t(`Marketing via ${ch} revocato`, `Marketing via ${ch} revoked`);
  }
  if (e.kind === 'document') {
    return e.granted ? t(`Firmato «${title}»`, `Signed “${title}”`) : t(`Firma revocata: «${title}»`, `Signature revoked: “${title}”`);
  }
  if (e.kind === 'privacy') {
    return e.granted ? t('Informativa privacy accettata', 'Privacy notice accepted') : t('Informativa privacy revocata', 'Privacy notice revoked');
  }
  if (e.kind === 'reminders') {
    return e.granted ? t('Promemoria WhatsApp attivati', 'WhatsApp reminders enabled') : t('Promemoria WhatsApp disattivati', 'WhatsApp reminders disabled');
  }
  return e.granted ? t('Consenso marketing concesso', 'Marketing consent given') : t('Consenso marketing revocato', 'Marketing consent revoked');
}

const PREGNANCY = (t) => ({
  '': t('Non dichiarato', 'Not declared'),
  no: t('No', 'No'),
  pregnant: t('In gravidanza', 'Pregnant'),
  breastfeeding: t('In allattamento', 'Breastfeeding'),
});
export const pregnancyOptions = (t) => Object.entries(PREGNANCY(t));
export const pregnancyLabel = (value, t) => PREGNANCY(t)[value || ''] || value;

export const healthFieldLabel = (name, t) => ({
  allergies: t('Allergie', 'Allergies'),
  sensitivities: t('Sensibilità', 'Sensitivities'),
  contraindications: t('Controindicazioni', 'Contraindications'),
  medications: t('Farmaci', 'Medications'),
  pregnancy: t('Gravidanza / allattamento', 'Pregnancy / breastfeeding'),
  notes: t('Note', 'Notes'),
}[name] || name);

/**
 * Quello che chi fa il trattamento deve vedere subito: allergie, sensibilità,
 * controindicazioni, gravidanza o allattamento. [{ field, label, text }]
 */
export function healthAlerts(health, t) {
  if (!health) return [];
  const out = [];
  for (const field of ['allergies', 'sensitivities', 'contraindications']) {
    const text = (health[field] || '').trim();
    if (text) out.push({ field, label: healthFieldLabel(field, t), text });
  }
  if (health.pregnancy === 'pregnant' || health.pregnancy === 'breastfeeding') {
    out.push({ field: 'pregnancy', label: healthFieldLabel('pregnancy', t), text: pregnancyLabel(health.pregnancy, t) });
  }
  return out;
}

/** Il modulo della dichiarazione a partire da quella salvata (tutti i campi, mai undefined). */
export const healthForm = (health) => Object.fromEntries(HEALTH_FIELDS.map((f) => [f, (health && health[f]) || '']));

/**
 * Il corpo del salvataggio: solo i campi cambiati, più la data della copia da
 * cui si parte (se l'app l'ha cambiata nel frattempo il server risponde 412,
 * non sovrascrive). null se non è cambiato niente.
 */
export function healthBody(form, health) {
  const before = healthForm(health);
  const body = {};
  for (const f of HEALTH_FIELDS) {
    const value = f === 'pregnancy' ? (form[f] || '') : (form[f] || '').trim();
    if (value !== (before[f] || '').trim()) body[f] = value;
  }
  if (!Object.keys(body).length) return null;
  if (health?.updated_at) body.expected_updated_at = health.updated_at;
  return body;
}

/**
 * Si può firmare? Ritorna '' se sì, altrimenti cosa manca (per il toast del
 * pulsante che non si spegne in silenzio).
 */
export function signBlocker({ document, channel, valid, accepted }, t) {
  if (!document) return t('Scegli il modulo da firmare', 'Choose the form to sign');
  const needsDrawing = document.requires_signature && channel !== 'paper';
  if (needsDrawing && !valid) return t('Manca la firma: firma nel riquadro', 'Signature missing: sign in the box');
  if (!needsDrawing && !accepted) {
    return channel === 'paper'
      ? t('Conferma che il modulo cartaceo è firmato', 'Confirm the paper form is signed')
      : t('Spunta la conferma di accettazione', 'Tick the acceptance box');
  }
  return '';
}

/** Il corpo della firma raccolta in salone. `content_hash` è l'impronta del
 *  testo mostrato: se nel frattempo il modulo è stato corretto il server
 *  risponde 409 invece di legare la firma a un testo che la cliente non ha letto. */
export function signBody({ document, channel, lang, signerName, png, accepted, appointmentId, health }) {
  const body = { document_id: document.id, channel, lang, signer_name: (signerName || '').trim(), accepted: !!accepted };
  if (document.content_hash) body.content_hash = document.content_hash;
  if (png && channel !== 'paper') body.signature_png = png;
  if (appointmentId) body.appointment_id = appointmentId;
  if (health) body.health = health;
  return body;
}

/**
 * L'immagine della firma raccolta. Il server la dà come percorso relativo
 * (/media/…?t=…, URL firmato): senza il dominio dell'API il browser la chiedeva
 * alla dashboard, che risponde con la sua pagina, e l'immagine restava rotta.
 */
export const signatureImageSrc = (sig) => (sig?.image_url ? mediaUrl(sig.image_url) : null);

/**
 * Cosa succede revocando la firma, per la conferma: la revoca non si annulla
 * (la cliente deve firmare di nuovo) e per i moduli marketing e privacy tocca
 * anche i consensi della scheda.
 */
export function revokeConsequence(signature, t) {
  const always = t('Non si annulla: per rimediare la cliente deve firmare di nuovo. La firma resta nello storico come revocata.', 'It cannot be undone: the client will have to sign again. The signature stays in the history as revoked.');
  if (signature?.document_kind === 'marketing') {
    return t('Toglie anche il consenso marketing della cliente: esce dagli invii programmati (a meno che abbia firmato un altro modulo marketing in uso).', 'It also removes the client’s marketing consent: she leaves scheduled sends (unless she signed another marketing form in use).') + ' ' + always;
  }
  if (signature?.document_kind === 'privacy') {
    return t('Spegne anche il consenso privacy della scheda (a meno che abbia firmato un’altra informativa in uso).', 'It also turns off the privacy consent on the card (unless she signed another privacy notice in use).') + ' ' + always;
  }
  return always;
}

/** Il testo del modulo nella lingua scelta, con l'italiano come ripiego. */
export function docText(doc, lang) {
  const pick = (it, en) => (lang === 'en' && (en || '').trim() ? en : it) || '';
  return {
    title: pick(doc.title_it, doc.title_en),
    body: pick(doc.body_it, doc.body_en),
    warnings: pick(doc.warnings_it, doc.warnings_en),
  };
}

/**
 * Gli avvisi del dettaglio visita (GET /api/consents/appointments/{id}/check):
 * le righe da mostrare, vuote se non c'è niente. `services` = catalogo per
 * i nomi dei trattamenti.
 */
export function visitAlerts(check, services, t, lang) {
  if (!check) return { consents: [], health: [] };
  const byId = new Map((services || []).map((s) => [s.id, s]));
  const consents = (check.missing || []).map((m) => {
    const names = (m.service_ids || []).map((id) => byId.get(id)).filter(Boolean)
      .map((s) => (lang === 'en' && s.name_en) || s.name_it);
    const title = (lang === 'en' && m.title_en) || m.title_it;
    return {
      id: m.document_id,
      text: m.status === 'outdated'
        ? t(`«${title}» da rinnovare: c'è una versione nuova`, `“${title}” to renew: there is a new version`)
        : t(`«${title}» non firmato`, `“${title}” not signed`),
      services: names.join(', '),
    };
  });
  return { consents, health: check.has_alerts ? healthAlerts(check.health, t) : [] };
}
