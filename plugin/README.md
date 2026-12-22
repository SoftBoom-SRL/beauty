# YouRang Collegamento Agenda (plugin per Chrome)

Tiene allineata l'agenda del portale con il gestionale della reception. Esegue soltanto: login al gestionale,
ascolto del canale in tempo reale, una chiamata alla volta quando il portale la chiede. Tutta la logica sta nel
portale (`backend/apps/treatwell/driver.py`, configurazione in `plugin_config.py`): se il gestionale cambia, si
corregge il portale e i plugin già installati si adeguano da soli.

- **Distribuzione**: la dashboard offre lo zip da Impostazioni → Collegamento agenda esterna, con le istruzioni
  passo per passo. Dopo ogni cambio qui: alza `version` in `manifest.json` e lancia `python3 tools/plugin_zip.py`
  (un test della dashboard controlla che lo zip sia fatto con i file di adesso). Il pannello propone
  l'aggiornamento a chi ha una versione più vecchia.
- **Sorveglianza**: il canale in tempo reale vive nella scheda del gestionale, che la reception ricarica e chiude
  quando vuole. Ogni mezzo minuto `watch()` (`background.js`) chiede alle schede se è vivo davvero, e se non lo è
  riapre la scheda, rifà il login e lo riaccende; a ogni ripresa lo dice al portale, che legge ciò che si è perso.
- **ID fisso** `gpbpahfphnpbiedkclaeojfeckdfbepm` (chiave pubblica nel manifest): la dashboard gli parla
  direttamente per il collegamento in un clic e per sapere se è installato. La chiave privata non sta nel
  repository: serve solo per pubblicarlo sul Chrome Web Store con lo stesso ID.
- **Prove**: `node --test plugin/test/*.test.mjs` (le lancia anche `npm test` in `frontend/`). `fake-chrome.mjs` è un
  Chrome finto con dentro un gestionale e un portale finti: le prove fanno girare gli script veri, e ci si ricarica
  una scheda, si fa cadere la rete, scade un login.
- `vendor/paho-mqtt.js`: Eclipse Paho MQTT 1.1.0 (licenze EPL/EDL accanto).
