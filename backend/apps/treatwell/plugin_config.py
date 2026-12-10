"""La configurazione che il portale manda al plugin a ogni collegamento.

Il plugin ha questi stessi valori come predefiniti, ma usa quelli che riceve da
qui: se Treatwell cambia il login, il canale in tempo reale, il modo in cui
salva la sessione o un percorso delle API, si corregge questo file, si fa il
deploy e tutti i plugin si adeguano al collegamento successivo, senza
reinstallare niente. Codice no: le regole di Chrome per le estensioni vietano
di eseguire codice scaricato, e il plugin non lo farebbe comunque.

Le chiamate restano chiuse in due recinti che da qui non si allargano: l'host
delle API di Treatwell letto dalla pagina e la venue del login.
"""

CONFIG_VERSION = 1

PLUGIN_CONFIG = {
    "version": CONFIG_VERSION,
    # Come si leggono chiave dell'app ed endpoint dalla pagina (config.js del gestionale).
    "api": {
        "config_js": "/config.js",
        "key_var": "UALA_API_KEY",
        "endpoint_var": "UALA_API_ENDPOINT",
        "endpoint_default": "https://api.uala.it/api/v1",
        "auth_header": "Authorization",
        "auth_format": "Token {token}",
        "client_header": "x-client-auth",
        "language": "it",
    },
    # Login con le credenziali salvate nel plugin.
    "login": {
        "method": "POST",
        "path": "/sessions.json",
        "body": {"user": {"email": "{email}", "password": "{password}"}},
        "token": "data.auth_token",
        "email": "data.email",
        "venue": "data.venue_id",
        "name": "data.full_name",
    },
    # Dove il gestionale tiene la sessione aperta dalla reception (IndexedDB).
    "session": {
        "idb": "localforage",
        "store": "keyvaluepairs",
        "key_prefix": "persist:uala",
        "root": "sessions",
        "token": "currentUser.auth_token",
        "email": "currentUser.email",
        "venue": "currentVenueId",
        "name": "currentUser.full_name",
    },
    # Canale in tempo reale: lo stesso del gestionale (Paho MQTT su WebSocket).
    "mqtt": {
        "host_var": "UALA_MQTT_HOST",
        "port_var": "UALA_MQTT_PORT",
        "ssl_var": "UALA_MQTT_SSL",
        "host_default": "mqtt.uala.com",
        "port_default": 8084,
        "path": "/mqtt",
        "client_id": "WEBB2B_{email}_{ts}_{rand}",
        "topics": ["/api/venues/{venue}/sync"],
        "ping_topic": "/api/ping",
        "silence_ms": 60000,
    },
    # Chiamate consentite, dentro /venues/<venue del login>. {venue} è sostituito dal plugin.
    "calls": [
        ["GET", r"^/venues/{venue}\.json$"],
        ["GET", r"^/venues/{venue}/[a-z_]+\.json$"],
        ["GET", r"^/venues/{venue}/(appointments|customers)/\d+\.json$"],
        ["POST", r"^/venues/{venue}/(appointments|customers)\.json$"],
        ["PUT", r"^/venues/{venue}/appointments/\d+(/(book|cancel))?\.json$"],
        ["PUT", r"^/venues/{venue}/customers/\d+/move_appointments\.json$"],
        ["DELETE", r"^/venues/{venue}/appointments/\d+\.json$"],
    ],
    # Un 401 con questo testo non è un logout (synch.json su finestre troppo lunghe).
    "not_logout_text": "too long",
}
