// api/consents.js — moduli e consensi (/api/consents): moduli da firmare con le
// versioni, firme, dichiarazione di salute, preferenze marketing per canale,
// avvisi per la visita. (Regole comuni ai moduli di api/: vedi l'intestazione
// di core.js; le prove di contratto in apps/dashboard/test/consensi.test.js.)
import { api } from '@youty/shared';

const doc = (id) => `/api/consents/documents/${id}`;
const client = (id) => `/api/consents/clients/${id}`;

export const consentSettingsApi = {
  /* { app_enabled, app_health, updated_at }: «Privacy e consensi» e la dichiarazione di salute nell'app. */
  get: () => api.get('/api/consents/settings'),
  /* Solo il titolare; solo i campi mandati. */
  update: (body) => api.put('/api/consents/settings', body),
};

export const consentDocsApi = {
  /* `{ archived: true }` per vedere anche gli archiviati. */
  list: (params) => api.get('/api/consents/documents', params ? { params } : undefined),
  get: (id) => api.get(doc(id)),
  versions: (id) => api.get(`${doc(id)}/versions`),
  create: (body) => api.post('/api/consents/documents', body),
  /* → { document, new_version }: una versione già firmata non cambia, ne nasce una nuova. */
  update: (id, body) => api.put(doc(id), body),
  /* → { ok, archived }: mai firmato = eliminato, firmato = archiviato. */
  remove: (id) => api.del(doc(id)),
};

export const clientConsentsApi = {
  /* { documents, signatures, health, preferences, events } */
  get: (clientId) => api.get(client(clientId)),
  signature: (clientId, signatureId) => api.get(`${client(clientId)}/signatures/${signatureId}`),
  sign: (clientId, body) => api.post(`${client(clientId)}/signatures`, body),
  revoke: (clientId, signatureId, body) => api.post(`${client(clientId)}/signatures/${signatureId}/revoke`, body),
  updateHealth: (clientId, body) => api.put(`${client(clientId)}/health`, body),
  healthRevisions: (clientId) => api.get(`${client(clientId)}/health/revisions`),
  /* { marketing?, channels?: { whatsapp|email|sms|phone: bool } } */
  updatePreferences: (clientId, body) => api.put(`${client(clientId)}/preferences`, body),
};
