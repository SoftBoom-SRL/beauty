// L'accesso e la registrazione delle clienti (schermo AuthFlow) e il passo del
// codice della prenotazione senza sessione (StepOtp): gli schermi veri col
// React finto e il login finto di test/fake-app.mjs.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { BRAND, fakeCtx, loadScreen, pending, reply, tap, text } from './fake-app.mjs';
import { expand, findAll, mount, textOf } from './load.mjs';

const { default: AuthFlow } = await loadScreen('src/screens/auth/AuthFlow.jsx');
const { renderOtp } = await loadScreen('src/screens/prenota/StepOtp.jsx');

const brand = { ...BRAND, privacyUrl: '/the-parlour/privacy' };
const privacyLinks = (tree) => findAll(tree, (el) => el.type === 'a' && el.props.href === brand.privacyUrl);

test('chi si registra dall’app trova il link all’informativa privacy del salone (07-13 della revisione del 22/12/2026)', async () => {
  fakeCtx({ brand });
  const s = mount(AuthFlow);
  try {
    findAll(s.tree, (el) => el.type?.name === 'PhoneInput')[0].props.onChange('333 884 1120');
    s.render();
    // chi accede ha già la sua scheda: niente da dire
    assert.equal(privacyLinks(s.tree).length, 0);
    await tap(s, 'Ricevi il codice');
    await reply(pending('requestOtp', null)[0], { ok: true });
    s.render();
    await tap(s, 'È la prima volta? Registrati');
    assert.match(text(s), /Crea il tuo profilo/);
    const [link] = privacyLinks(s.tree);
    assert.equal(textOf(link), 'informativa privacy');
    assert.equal(link.props.target, '_blank');   // il modulo resta com'era
  } finally { s.unmount(); }
});

test('lo stesso prenotando senza sessione, accanto a «Registrati»', () => {
  fakeCtx({ brand });
  const step = (extra) => expand(renderOtp({
    t: (it) => it, brand, head: (h) => h, ident: { phone: '333 884 1120' }, otp: '', setOtp() {}, otpErr: null,
    blocked: false, codeSurelySent: false, booking: false, sendBookingOtp() {}, registerAndOtp() {}, verifyAndBook() {}, ...extra,
  }));
  assert.equal(privacyLinks(step()).length, 1);
  // registrata: il codice è partito, resta solo da scriverlo
  assert.equal(privacyLinks(step({ codeSurelySent: true })).length, 0);
});
