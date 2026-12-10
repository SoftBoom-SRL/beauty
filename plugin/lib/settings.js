// Impostazioni del plugin, in chrome.storage.local. Tutto ciò che riguarda
// Treatwell e le regole del salone sta nel portale: qui c'è solo come
// collegarsi al portale e a Treatwell.

export const DEFAULT_PORTAL = 'https://beautyapi.yourang.ai';

export const DEFAULTS = {
  enabled: true,
  portalUrl: DEFAULT_PORTAL,
  // Chiave del plugin, ricevuta dal portale in cambio del codice di collegamento.
  bridgeKey: '',
  // Dove si collega il WebSocket: lo dice il portale al collegamento (servizio a parte in produzione).
  wsUrl: '',
  salonName: '',
  // Credenziali Treatwell per rientrare da solo se la sessione cade. La
  // password è cifrata con una chiave che non esce dal browser (secret.js).
  twEmail: '',
  twPasswordSealed: '',
};

export async function getSettings() {
  return chrome.storage.local.get(DEFAULTS);
}

export async function setSettings(patch) {
  await chrome.storage.local.set(patch);
}
