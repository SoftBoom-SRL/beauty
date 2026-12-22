// La lingua scelta dalla cliente (ctx.jsx): a schermo subito, e sulla scheda se ha la
// sessione aperta, perché i messaggi WhatsApp partono nella lingua della scheda.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { boot, fail, loadProvider, lost, net, pending, reply, setSession } from './fake-app.mjs';
import { renderHook } from './load.mjs';

const { AppProvider } = await loadProvider();
const GIADA = { access: 'x', client: { id: 1, first_name: 'Giada', last_name: 'Neri', lang: 'it' } };
const puts = () => pending('put', '/api/auth/client/me');
const sent = () => puts().map((c) => c.args[0].lang);

/** L'app aperta; `tap(l)` tocca una lingua, `now()` è [lingua a schermo, lingua della scheda]. */
async function withApp(session, body) {
  net.log.length = 0;
  Object.assign(boot, { lang: 'it', session, toasts: [] });
  const h = renderHook(AppProvider, { children: null });
  const ctx = () => { h.render(); return h.result.props.value; };
  try {
    await body({ ctx, tap: (l) => ctx().setLang(l), now: () => { const c = ctx(); return [c.lang, c.cardLang]; } });
  } finally { h.unmount(); }
}

test('dal pulsante in alto la lingua si salva anche sulla scheda (12-07)', () => withApp(GIADA, async ({ tap, now }) => {
  // Cambiava solo lo schermo: l'app in inglese, conferme e promemoria in italiano.
  tap('en');
  assert.deepEqual([now(), sent()], [['en', 'en'], ['en']]);
  await reply(puts()[0], { lang: 'en' });
  assert.deepEqual([now(), boot.toasts], [['en', 'en'], []]);
}));

test('EN e subito dopo IT: una richiesta alla volta, e sulla scheda resta l’ultima (voce 34)', () => withApp(GIADA, async ({ tap, now }) => {
  tap('en');
  tap('it');
  assert.deepEqual([now()[0], sent()], ['it', ['en']]);
  await reply(puts()[0], { lang: 'en' });
  assert.deepEqual(sent(), ['en', 'it']);
  await reply(puts()[1], { lang: 'it' });
  assert.deepEqual([now(), puts().length], [['it', 'it'], 2]);
  // EN, IT e di nuovo EN col primo EN in volo: l'ultima scelta è già quella salvata
  tap('en');
  tap('it');
  tap('en');
  await reply(puts()[2], { lang: 'en' });
  assert.deepEqual([now(), sent()], [['en', 'en'], ['en', 'it', 'en']]);
}));

test('se non si salva, a schermo torna la lingua di prima, con l’errore', () => withApp(GIADA, async ({ ctx, tap, now }) => {
  ctx().setCardLang('it');                                 // letta dal Profilo
  tap('en');
  await fail(puts()[0], 500, 'Non salvato');
  assert.deepEqual([now(), boot.toasts], [['it', 'it'], [{ msg: 'Non salvato', icon: 'alert' }]]);
  // salvato EN ma non l'IT toccato dopo: si torna a EN, che è quello della scheda
  tap('en');
  tap('it');
  await reply(puts()[1], { lang: 'en' });
  await lost(puts()[2]);
  assert.deepEqual([now(), boot.toasts.length], [['en', 'en'], 2]);
  // e il tocco dopo riparte
  tap('it');
  assert.deepEqual(sent(), ['en', 'en', 'it', 'it']);
}));

test('scelta prima di entrare: si salva all’accesso, se la scheda ne ha un’altra', () => withApp(null, async ({ ctx, tap, now }) => {
  tap('en');
  assert.deepEqual([now(), sent()], [['en', null], []]);
  setSession(GIADA);
  ctx();
  assert.deepEqual(sent(), ['en']);
  await reply(puts()[0], { lang: 'en' });
  assert.deepEqual([now(), boot.toasts], [['en', 'en'], []]);
  // uscita e rientrata senza toccare niente: la scheda resta com'è
  setSession(null);
  assert.deepEqual([ctx().cardLang, sent()], ['en', ['en']]);
  assert.equal(ctx().cardLang, null);
  setSession(GIADA);
  ctx();
  assert.deepEqual(sent(), ['en']);
}));

test('scelta prima di entrare e non salvata: l’app resta com’è, senza errori a video', () => withApp(null, async ({ ctx, tap, now }) => {
  tap('en');
  setSession(GIADA);
  ctx();
  await lost(puts()[0]);
  assert.deepEqual([now(), boot.toasts], [['en', 'it'], []]);   // il Profilo dice che i messaggi sono in italiano
}));

test('sessione scaduta toccando la lingua: resta quella scelta, e si salva al prossimo accesso', () => withApp(GIADA, async ({ ctx, tap }) => {
  tap('en');
  setSession(null);                                        // come il 401 di clientAuth
  await fail(puts()[0], 401, 'Unauthorized');
  assert.deepEqual([ctx().lang, boot.toasts], ['en', []]);
  setSession(GIADA);
  ctx();
  assert.deepEqual(sent(), ['en', 'en']);
}));
