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
 * { paired, online, treatwell_logged_in, writes_enabled, ops, connection_id,
 * connections, … }; `pairing` { code, expires_at }, il codice di 6 cifre da dare
 * al plugin. Con più sedi collegate (un collegamento per sede) le chiamate del
 * pannello dicono su quale collegamento lavorano (`connectionId`, in
 * ?connection_id=); senza, il server usa il primo del salone, come prima. */
const onConnection = (connectionId) => (connectionId == null ? undefined : { params: { connection_id: connectionId } });
export const treatwellApi = {
  status: (connectionId) => api.get('/api/treatwell/status', onConnection(connectionId)),
  pairing: (connectionId) => api.post('/api/treatwell/pairing', undefined, onConnection(connectionId)),
  disconnect: (connectionId) => api.del('/api/treatwell/connection', onConnection(connectionId)),
  setWrites: (enabled, connectionId) => api.put('/api/treatwell/settings', { writes_enabled: enabled }, onConnection(connectionId)),
  /* la sede collegata al gestionale (null = non scelta, come finora): risponde lo stato */
  setLocation: (locationId, connectionId) => api.put('/api/treatwell/location', { location_id: locationId }, onConnection(connectionId)),
  /* what: 'import' (operatrici, servizi, rubrica) | 'catalog' | 'resync' */
  request: (what, connectionId) => api.post('/api/treatwell/request', { what }, onConnection(connectionId)),
  mapping: (connectionId) => api.get('/api/treatwell/mapping', onConnection(connectionId)),
  saveMapping: (body, connectionId) => api.put('/api/treatwell/mapping', body, onConnection(connectionId)),
  ops: (connectionId) => api.get('/api/treatwell/ops', onConnection(connectionId)),
  retryOp: (id) => api.post(`/api/treatwell/ops/${id}/retry`),
  /* un'altra sede collegata a un'altra venue: risponde lo stato del collegamento nuovo */
  addConnection: (locationId) => api.post('/api/treatwell/connections', { location_id: locationId }),
  removeConnection: (connectionId) => api.del(`/api/treatwell/connections/${connectionId}`),
};
