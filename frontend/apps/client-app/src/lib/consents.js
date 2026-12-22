// consents.js — logica pura di «Privacy e consensi» (provata in
// test/consensi.test.js): cosa c'è da firmare, i canali con il loro stato,
// la dichiarazione di salute da salvare, quando si può firmare.

export const CHANNELS = ['whatsapp', 'email', 'sms', 'phone'];
const HEALTH_FIELDS = ['allergies', 'sensitivities', 'contraindications', 'medications', 'pregnancy', 'notes'];
const KIND_ORDER = { privacy: 0, informed: 1, other: 2, marketing: 3 };

/** La voce «Privacy e consensi» nel Profilo: solo se il salone l'ha accesa
 *  (senza risposta, o con un errore, non c'è: la web app resta quella di prima). */
export const consentsEntryVisible = (settings) => !!settings?.app_enabled;

/** Le domande sulla salute dentro la firma: solo per un consenso informato e
 *  solo se il salone raccoglie la dichiarazione dall'app (`health` non null). */
export const asksHealthAtSigning = (doc, health) => doc?.kind === 'informed' && !!health;

/** I moduli ancora da firmare (mai firmati o con una versione nuova), privacy per prima. */
export function toSign(documents) {
  return (documents || [])
    .filter((d) => d.status !== 'signed')
    .sort((a, b) => (KIND_ORDER[a.kind] ?? 9) - (KIND_ORDER[b.kind] ?? 9));
}

/** Le firme valide, dalla più recente (le revocate non si mostrano come firmate). */
export const signedList = (signatures) => (signatures || []).filter((s) => s.valid);

/**
 * Ha firmato il modulo marketing e poi ha spento le promozioni: la firma resta
 * nello storico, ma «Firmato» da solo faceva credere che gli invii continuassero
 * (07-08 della revisione del 22/12/2026).
 */
export const promosOff = (signature, preferences) => signature?.document_kind === 'marketing' && !!preferences && !preferences.marketing;

export const channelLabel = (channel, t) => ({
  whatsapp: 'WhatsApp', email: 'Email', sms: 'SMS', phone: t('Telefonate', 'Phone calls'),
}[channel] || channel);

/**
 * I canali con il loro interruttore: acceso se la cliente non l'ha spento;
 * senza consenso alle promozioni gli interruttori non contano (disabled).
 */
export function channelRows(preferences, t) {
  const main = !!preferences?.marketing;
  const byChannel = Object.fromEntries((preferences?.channels || []).map((c) => [c.channel, c]));
  return CHANNELS.map((channel) => ({
    channel,
    label: channelLabel(channel, t),
    on: byChannel[channel] ? byChannel[channel].allowed !== false : true,
    disabled: !main,
  }));
}

/** Il modulo della dichiarazione (tutti i campi, mai undefined). */
export const healthForm = (health) => Object.fromEntries(HEALTH_FIELDS.map((f) => [f, (health && health[f]) || '']));

/** Solo i campi cambiati (null se niente), con la data della copia da cui si parte. */
export function healthChanges(form, health) {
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

/** '' se si può firmare, altrimenti cosa manca. */
export function signProblem(doc, { valid, accepted }, t) {
  if (!doc) return t('Modulo non disponibile', 'Form not available');
  if (doc.requires_signature && !valid) return t('Firma nel riquadro col dito', 'Sign in the box with your finger');
  if (!doc.requires_signature && !accepted) return t('Spunta «Ho letto e accetto»', 'Tick “I have read and accept”');
  return '';
}

/**
 * Il corpo della firma dall'app: il disegno o la spunta, e l'impronta del testo
 * che la cliente ha letto (`content_hash`): se nel frattempo il salone l'ha
 * corretto il server risponde 409 e lei rilegge quello nuovo.
 */
export function appSignBody(doc, { lang, name, png, accepted, health }) {
  const body = { document_id: doc.id, lang, signer_name: (name || '').trim(), accepted: !doc.requires_signature && !!accepted };
  if (doc.requires_signature) body.signature_png = png;
  if (doc.content_hash) body.content_hash = doc.content_hash;
  if (health) body.health = health;
  return body;
}

/** Il testo nella lingua della cliente, con l'italiano come ripiego. */
export function docText(doc, lang) {
  const pick = (it, en) => (lang === 'en' && (en || '').trim() ? en : it) || '';
  return {
    title: pick(doc.title_it, doc.title_en),
    body: pick(doc.body_it, doc.body_en),
    warnings: pick(doc.warnings_it, doc.warnings_en),
  };
}
