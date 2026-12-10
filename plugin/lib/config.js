// Configurazione predefinita: la stessa che manda il portale
// (backend/apps/treatwell/plugin_config.py). Il plugin usa sempre l'ultima
// ricevuta dal portale (salvata), e questa solo finché non ne ha una.

export const DEFAULT_CONFIG = {
  version: 1,
  api: {
    config_js: '/config.js',
    key_var: 'UALA_API_KEY',
    endpoint_var: 'UALA_API_ENDPOINT',
    endpoint_default: 'https://api.uala.it/api/v1',
    auth_header: 'Authorization',
    auth_format: 'Token {token}',
    client_header: 'x-client-auth',
    language: 'it',
  },
  login: {
    method: 'POST',
    path: '/sessions.json',
    body: { user: { email: '{email}', password: '{password}' } },
    token: 'data.auth_token',
    email: 'data.email',
    venue: 'data.venue_id',
    name: 'data.full_name',
  },
  session: {
    idb: 'localforage',
    store: 'keyvaluepairs',
    key_prefix: 'persist:uala',
    root: 'sessions',
    token: 'currentUser.auth_token',
    email: 'currentUser.email',
    venue: 'currentVenueId',
    name: 'currentUser.full_name',
  },
  mqtt: {
    host_var: 'UALA_MQTT_HOST',
    port_var: 'UALA_MQTT_PORT',
    ssl_var: 'UALA_MQTT_SSL',
    host_default: 'mqtt.uala.com',
    port_default: 8084,
    path: '/mqtt',
    client_id: 'WEBB2B_{email}_{ts}_{rand}',
    topics: ['/api/venues/{venue}/sync'],
    ping_topic: '/api/ping',
    silence_ms: 60000,
  },
  calls: [
    ['GET', '^/venues/{venue}\\.json$'],
    ['GET', '^/venues/{venue}/[a-z_]+\\.json$'],
    ['GET', '^/venues/{venue}/(appointments|customers)/\\d+\\.json$'],
    ['POST', '^/venues/{venue}/(appointments|customers)\\.json$'],
    ['PUT', '^/venues/{venue}/appointments/\\d+(/(book|cancel))?\\.json$'],
    ['PUT', '^/venues/{venue}/customers/\\d+/move_appointments\\.json$'],
    ['DELETE', '^/venues/{venue}/appointments/\\d+\\.json$'],
  ],
  not_logout_text: 'too long',
};

export async function currentConfig() {
  const { pluginConfig } = await chrome.storage.local.get('pluginConfig');
  return pluginConfig && pluginConfig.version ? pluginConfig : DEFAULT_CONFIG;
}

export async function saveConfig(config) {
  if (config && config.version) await chrome.storage.local.set({ pluginConfig: config });
}
