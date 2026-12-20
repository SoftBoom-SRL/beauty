// consents.js — gli endpoint di «Privacy e consensi» (/api/consents/client/…),
// una funzione per endpoint come client.js: i moduli da firmare e firmati, la
// firma, le preferenze marketing per canale, la dichiarazione di salute.
// Stanno in un modulo a parte perché sono un dominio a sé (apps.consents).
import { api } from '@youty/shared';

/** { app_enabled, health_enabled }: cosa il salone ha acceso nell'app (spento =
 *  nessuna voce «Privacy e consensi» nel Profilo, come prima). */
export const getConsentSettings = () => api.get('/api/consents/client/settings');

/** { documents, signatures, health | null, preferences } (404 se il salone non l'ha acceso) */
export const getConsents = () => api.get('/api/consents/client/overview');

/** Il testo di un modulo (in uso, o una versione che ha firmato). */
export const getConsentDocument = (id) => api.get(`/api/consents/client/documents/${id}`);

/** Una sua firma, con il testo firmato. */
export const getConsentSignature = (id) => api.get(`/api/consents/client/signatures/${id}`);

/** { document_id, lang, signer_name, signature_png | accepted, health? } */
export const signConsent = (body) => api.post('/api/consents/client/signatures', body);

/** { marketing?, channels?: { whatsapp|email|sms|phone: bool } } */
export const updateConsentPreferences = (body) => api.put('/api/consents/client/preferences', body);

/** I campi della dichiarazione di salute da cambiare. */
export const updateHealth = (body) => api.put('/api/consents/client/health', body);
