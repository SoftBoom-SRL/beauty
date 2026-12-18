// api/integrations.js — endpoint delle integrazioni (/api/integrations):
// stato del collegamento Yourang e il flusso OAuth della finestra di servizio
// (oauth/OAuthPopup.jsx). (Regole comuni ai moduli di api/: vedi core.js.)
import { api } from '@youty/shared';

export const yourangApi = {
  status: () => api.get('/api/integrations/yourang/status'),
  /* avvio del flusso: `oauthStart` collega il salone (serve lo staff),
   * `loginStart` entra dalla pagina di accesso; entrambi rispondono
   * { authorize_url, nonce } */
  oauthStart: () => api.get('/api/integrations/yourang/oauth/start'),
  loginStart: () => api.get('/api/integrations/yourang/oauth/login/start'),
  exchange: (body) => api.post('/api/integrations/yourang/oauth/exchange', body),
};

/* Assistente vocale (prenotazioni al telefono): il backend installa da sé gli
 * strumenti sull'org Yourang. Tutte e tre rispondono
 * { active, created_at, connected, needs_reconnect, tools, tools_outdated }
 * (`tools_outdated`: più sedi, strumenti di quando ce n'era una: reinstallare). */
export const voiceApi = {
  status: () => api.get('/api/integrations/voice/assistant'),
  install: () => api.post('/api/integrations/voice/assistant'),
  uninstall: () => api.del('/api/integrations/voice/assistant'),
  /* cosa l'agente può leggere e fare: nomi di impostazioni/voiceTools.js */
  setTools: (tools) => api.put('/api/integrations/voice/assistant/tools', { tools }),
};

/* Chiave per n8n / Make / Zapier: rispondono { active, created_at }, e
 * `rotate` anche { key }, l'unica volta che la chiave si vede. */
export const automationKeyApi = {
  status: () => api.get('/api/integrations/automation/key'),
  rotate: () => api.post('/api/integrations/automation/key'),
  revoke: () => api.del('/api/integrations/automation/key'),
};

/* Collegamento Treatwell Pro (/api/treatwell): il plugin Chrome del computer
 * della reception tiene allineata l'agenda con Treatwell. `status` risponde
 * { paired, online, treatwell_logged_in, writes_enabled, ops, … }; `pairing`
 * { code, expires_at }, il codice di 6 cifre da dare al plugin. */
export const treatwellApi = {
  status: () => api.get('/api/treatwell/status'),
  pairing: () => api.post('/api/treatwell/pairing'),
  disconnect: () => api.del('/api/treatwell/connection'),
  setWrites: (enabled) => api.put('/api/treatwell/settings', { writes_enabled: enabled }),
  /* la sede collegata al gestionale (null = non scelta, come finora): risponde lo stato */
  setLocation: (locationId) => api.put('/api/treatwell/location', { location_id: locationId }),
  /* what: 'import' (operatrici, servizi, rubrica) | 'catalog' | 'resync' */
  request: (what) => api.post('/api/treatwell/request', { what }),
  mapping: () => api.get('/api/treatwell/mapping'),
  saveMapping: (body) => api.put('/api/treatwell/mapping', body),
  ops: () => api.get('/api/treatwell/ops'),
  retryOp: (id) => api.post(`/api/treatwell/ops/${id}/retry`),
};
