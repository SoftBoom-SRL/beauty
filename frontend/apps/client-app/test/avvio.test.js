// L'avvio dell'app cliente (ctx.jsx, AppProvider): il branding del salone.
// Il provider vero (loadProvider di test/fake-app.mjs) con lingua, toast e
// sessione finti; le chiamate rispondono quando lo dice la prova. Si guarda il
// valore del contesto (`brandError`), che App.jsx scrive sotto «Impossibile
// caricare il salone».
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { boot, fail, loadProvider, lost, net, pending } from './fake-app.mjs';
import { renderHook } from './load.mjs';

const { AppProvider } = await loadProvider();

const BRANDING = '/api/core/public/branding';
/** Il valore che il provider mette nel contesto. */
const value = (h) => h.result.props.value;

test('salone che non si carica senza rete: «Errore di rete» nella lingua dell\'app (voce 31)', async () => {
  for (const [lang, want] of [['it', 'Errore di rete'], ['en', 'Network error']]) {
    net.log.length = 0;
    boot.lang = lang;
    const h = renderHook(AppProvider, { children: null });
    try {
      assert.equal(value(h).brandError, null);
      // fetch senza rete rifiuta con il testo del browser: «Failed to fetch»
      await lost(pending('get', BRANDING)[0]);
      h.render();
      assert.equal(value(h).brandError, want);
      assert.equal(value(h).brand, null);
    } finally { h.unmount(); }
  }
});

test('salone che non si carica per una risposta del server: il suo messaggio; «Riprova» lo toglie', async () => {
  net.log.length = 0;
  boot.lang = 'it';
  const h = renderHook(AppProvider, { children: null });
  try {
    await fail(pending('get', BRANDING)[0], 404, 'Salone non trovato');
    h.render();
    assert.equal(value(h).brandError, 'Salone non trovato');
    value(h).reloadBrand();
    h.render();
    assert.equal(value(h).brandError, null);
    assert.equal(pending('get', BRANDING).length, 2);
  } finally { h.unmount(); }
});
