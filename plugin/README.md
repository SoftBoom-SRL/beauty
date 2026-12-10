# YouRang Collegamento Agenda (plugin per Chrome)

Tiene allineata l'agenda del portale con il gestionale della reception. Esegue soltanto: login al gestionale,
ascolto del canale in tempo reale, una chiamata alla volta quando il portale la chiede. Tutta la logica sta nel
portale (`backend/apps/treatwell/driver.py`, configurazione in `plugin_config.py`): se il gestionale cambia, si
corregge il portale e i plugin già installati si adeguano da soli.

- **Distribuzione**: la dashboard offre lo zip da Impostazioni → Collegamento agenda esterna, con le istruzioni
  passo per passo. Dopo ogni cambio qui: alza `version` in `manifest.json` e lancia `python3 tools/plugin_zip.py`
  (un test della dashboard controlla che le versioni coincidano). Il pannello propone l'aggiornamento a chi ha
  una versione più vecchia.
- **ID fisso** `gpbpahfphnpbiedkclaeojfeckdfbepm` (chiave pubblica nel manifest): la dashboard gli parla
  direttamente per il collegamento in un clic e per sapere se è installato. La chiave privata non sta nel
  repository: serve solo per pubblicarlo sul Chrome Web Store con lo stesso ID.
- **Prove**: `node --test plugin/test/*.mjs`.
- `vendor/paho-mqtt.js`: Eclipse Paho MQTT 1.1.0 (licenze EPL/EDL accanto).
