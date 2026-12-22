// Spostare e annullare un appuntamento (schermi Sposta e Annulla), fino al
// POST: il giro del test di fumo si ferma prima. Gli schermi veri col React
// finto e l'API finta di test/fake-app.mjs: si guardano le chiamate, il testo
// a video, i toast e dove si va dopo.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isoAtMin, todayStr, toDateStr, addDays, parseISO } from '@youty/shared';
import { BRAND, calls, fail, fakeCtx, loadScreen, lost, pending, reply, tap, text } from './fake-app.mjs';
import { button, findAll, mount, textOf } from './load.mjs';

const { default: Sposta } = await loadScreen('src/screens/Sposta.jsx');
const { default: Annulla } = await loadScreen('src/screens/Annulla.jsx');

const today = todayStr();
const dayStr = (i) => toDateStr(addDays(parseISO(today), i));
const at = (day, min) => isoAtMin(day, min);
const AVAIL = '/api/agenda/client/availability';
// Taglio con l'operatrice dell'appuntamento, Colore con la sua (voce per voce)
const APPT = {
  id: 12, start: at(dayStr(3), 600), end: at(dayStr(3), 700), status: 'confirmed',
  services: [{ service_id: 10, operator_id: null, name: 'Taglio' }, { service_id: 11, operator_id: 7, name: 'Colore' }],
  operator: { id: 5, name: 'Sole' }, deposit_status: 'none', deposit_amount: '0.00',
};
const chips = (s) => findAll(s.tree, (el) => el.type === 'button' && /^\D+\d+$/.test(textOf(el)));

test('Sposta senza appuntamento: si torna alle prenotazioni, nessuna chiamata', async () => {
  const { views } = fakeCtx({ viewParams: {} });
  const s = mount(Sposta);
  try {
    assert.match(text(s), /Seleziona prima l’appuntamento da spostare\./);
    assert.deepEqual(calls(), []);
    await tap(s, 'Le tue prenotazioni');
    assert.deepEqual(views, [['prenotazioni', undefined]]);
  } finally { s.unmount(); }
});

test('Sposta: orari con le stesse operatrici e senza l\'appuntamento, poi il nuovo orario', async () => {
  const { views, toasts } = fakeCtx({ viewParams: { appt: APPT } });
  const s = mount(Sposta);
  try {
    assert.deepEqual(calls(), [['get', AVAIL, {
      params: { date: today, items: [{ service_id: 10, operator_id: 5 }, { service_id: 11, operator_id: 7 }], exclude_appointment_id: 12 },
    }]]);
    assert.match(text(s), /Taglio \+ Colore.*10:00 · 1h 40m/);
    // un altro giorno: la risposta del primo, arrivata dopo, non conta
    chips(s)[1].props.onClick();
    s.render();
    const reqs = pending('get', AVAIL);
    assert.equal(reqs[1].args[0].params.date, dayStr(1));
    await reply(reqs[1], [{ start: at(dayStr(1), 900) }]);
    await reply(reqs[0], [{ start: at(today, 480) }]);
    s.render();
    assert.match(text(s), /Pomeriggio15:00/);
    assert.doesNotMatch(text(s), /08:00/);
    await tap(s, '15:00');
    await tap(s, 'Conferma nuovo orario');
    const post = pending('post', '/api/agenda/client/appointments/12/move');
    assert.deepEqual(post.map((c) => c.args), [[{ start: at(dayStr(1), 900) }]]);
    await reply(post[0], { ...APPT, start: at(dayStr(1), 900), confirmation_on_whatsapp: true });
    s.render();
    assert.match(text(s), /Spostato!Ci vediamo .* alle 15:00\. Ti arriva la conferma su WhatsApp/);
    await tap(s, 'Torna alla home');
    assert.deepEqual(views, [['home', undefined]]);
    assert.deepEqual(toasts, []);
  } finally { s.unmount(); }
});

test('Sposta: il 400 della disponibilità si dice nel riquadro, senza «Nessun orario»', async () => {
  const { toasts } = fakeCtx({ viewParams: { appt: APPT } });
  const s = mount(Sposta);
  try {
    await fail(pending('get', AVAIL)[0], 400, 'Per spostare questa visita contatta il salone');
    s.render();
    assert.match(text(s), /Per spostare questa visita contatta il salone/);
    assert.doesNotMatch(text(s), /Nessun orario libero/);
    assert.deepEqual(toasts, []);
    assert.equal(button(s.tree, 'Conferma nuovo orario').props.disabled, true);
    // un altro errore invece è un toast; il riquadro di prima resta (il cambio
    // di giorno non lo toglie) e copre il «Nessun orario libero»
    chips(s)[2].props.onClick();
    s.render();
    await lost(pending('get', AVAIL)[1]);
    s.render();
    assert.deepEqual(toasts, [{ msg: 'Errore di rete', icon: 'alert' }]);
    assert.match(text(s), /Per spostare questa visita contatta il salone/);
    assert.doesNotMatch(text(s), /Nessun orario libero/);
  } finally { s.unmount(); }
});

test('Sposta: 400 del preavviso (riquadro e toast), 409 (orari ricaricati), altri errori', async () => {
  const { toasts } = fakeCtx({ viewParams: { appt: APPT } });
  const s = mount(Sposta);
  try {
    await reply(pending('get', AVAIL)[0], [{ start: at(today, 660) }, { start: at(today, 720) }]);
    s.render();
    await tap(s, '11:00');
    await tap(s, 'Conferma nuovo orario');
    await fail(pending('post', '/api/agenda/client/appointments/12/move')[0], 400, 'Mancano meno di 24 ore');
    s.render();
    assert.match(text(s), /Mancano meno di 24 ore/);
    assert.deepEqual(toasts, [{ msg: 'Mancano meno di 24 ore', icon: 'alert' }]);
    // 409: toast, orario tolto, gli orari del giorno chiesti di nuovo
    await tap(s, 'Conferma nuovo orario');
    await fail(pending('post', '/api/agenda/client/appointments/12/move')[1], 409, 'Occupato');
    s.render();
    assert.deepEqual(toasts[1], { msg: 'Questo orario è appena stato preso: scegline un altro.', icon: 'alert' });
    assert.equal(button(s.tree, 'Conferma nuovo orario').props.disabled, true);
    const reqs = pending('get', AVAIL);
    assert.equal(reqs.length, 2);
    assert.deepEqual(reqs[1].args, reqs[0].args);
    // il riquadro del preavviso sparisce appena si riprova a confermare
    assert.doesNotMatch(text(s), /Mancano meno di 24 ore/);
    await reply(reqs[1], [{ start: at(today, 720) }]);
    s.render();
    assert.match(text(s), /Pomeriggio12:00/);
    await tap(s, '12:00');
    await tap(s, 'Conferma nuovo orario');
    assert.match(text(s), /Spostamento…/);
    await lost(pending('post', '/api/agenda/client/appointments/12/move')[2]);
    s.render();
    assert.deepEqual(toasts[2], { msg: 'Errore di rete', icon: 'alert' });
  } finally { s.unmount(); }
});

test('Sposta: dopo un 409 gli orari riletti di un giorno non finiscono sotto un altro (voce 32)', async () => {
  const { toasts } = fakeCtx({ viewParams: { appt: APPT } });
  const s = mount(Sposta);
  try {
    await reply(pending('get', AVAIL)[0], [{ start: at(today, 660) }]);
    s.render();
    await tap(s, '11:00');
    await tap(s, 'Conferma nuovo orario');
    await fail(pending('post', '/api/agenda/client/appointments/12/move')[0], 409, 'Occupato');
    s.render();
    assert.deepEqual(toasts, [{ msg: 'Questo orario è appena stato preso: scegline un altro.', icon: 'alert' }]);
    // gli orari di oggi si rileggono; mentre la rilettura è in volo la
    // cliente tocca domani
    const reload = pending('get', AVAIL)[1];
    assert.equal(reload.args[0].params.date, today);
    chips(s)[1].props.onClick();
    s.render();
    const tomorrow = pending('get', AVAIL)[2];
    assert.equal(tomorrow.args[0].params.date, dayStr(1));
    // domani risponde prima; la rilettura di oggi arriva dopo e non conta:
    // i suoi orari portano la data di oggi, e toccandone uno sotto «domani»
    // la visita sarebbe finita oggi
    await reply(tomorrow, [{ start: at(dayStr(1), 900) }]);
    await reply(reload, [{ start: at(today, 480) }]);
    s.render();
    assert.match(text(s), /Pomeriggio15:00/);
    assert.doesNotMatch(text(s), /08:00/);
    await tap(s, '15:00');
    await tap(s, 'Conferma nuovo orario');
    assert.deepEqual(pending('post', '/api/agenda/client/appointments/12/move')[1].args, [{ start: at(dayStr(1), 900) }]);
    assert.equal(pending('get', AVAIL).length, 3);
  } finally { s.unmount(); }
});

test('Annulla senza appuntamento: si torna alle prenotazioni', async () => {
  const { views } = fakeCtx({ viewParams: {} });
  const s = mount(Annulla);
  try {
    assert.match(text(s), /Seleziona prima l’appuntamento da annullare\./);
    await tap(s, 'Le tue prenotazioni');
    assert.deepEqual(views, [['prenotazioni', undefined]]);
  } finally { s.unmount(); }
});

// La visita fra `h` ore, con la caparra versata o no.
const inHours = (h, extra = {}) => ({ ...APPT, start: new Date(Date.now() + h * 3600000).toISOString(), end: new Date(Date.now() + (h + 1) * 3600000).toISOString(), ...extra });
const PAID = { deposit_status: 'paid', deposit_amount: '20.00' };
const phone = (s) => findAll(s.tree, (el) => el.type === 'a').map((el) => el.props.href);

test('Annulla in tempo: la domanda, e la caparra versata che torna indietro (12-10)', async () => {
  // «Annullando a meno di 24h perderai il deposito»: lo leggeva chi era in tempo e la riceve indietro.
  fakeCtx({ viewParams: { appt: APPT } });
  let s = mount(Annulla);
  assert.match(text(s), /Sei sicura di voler annullare\?Taglio \+ Colore.*10:00 · 1h 40m.*Sole/);
  assert.doesNotMatch(text(s), /caparra|24/);
  s.unmount();
  const { toasts } = fakeCtx({ viewParams: { appt: { ...APPT, ...PAID } } });
  s = mount(Annulla);
  try {
    assert.match(text(s), /Sei sicura di voler annullare\? Sei in tempo: la caparra di €20,00 ti viene restituita\./);
    assert.match(text(s), / · €20,00/);
    await tap(s, 'Sì, annulla');
    await reply(pending('post', '/api/agenda/client/appointments/12/cancel')[0], { ...APPT, ...PAID, status: 'cancelled', deposit_status: 'refund_due' });
    s.render();
    assert.match(text(s), /Appuntamento annullato.*La caparra di €20,00 ti viene restituita\./);
    assert.deepEqual(toasts, []);
  } finally { s.unmount(); }
  fakeCtx({ viewParams: { appt: { ...APPT, deposit_status: 'required', deposit_amount: '20.00' } } });
  s = mount(Annulla);
  assert.match(text(s), /Sei sicura di voler annullare\? La caparra di €20,00 non sarà più da pagare\./);
  s.unmount();
});

test('Annulla sotto il preavviso: il telefono del salone al posto di «Sì, annulla» (APP-06)', async () => {
  // Il pulsante rosso restava acceso, e il server rispondeva sempre 400.
  const LATE = /Mancano meno di 24 ore: dall’app non si può più annullare\. Contatta il salone/;
  const cases = [
    [inHours(23), BRAND, LATE, `tel:${BRAND.phone}`],
    [inHours(23, PAID), BRAND, /Contatta il salone; la caparra di €20,00 potrebbe non essere restituita\./, `tel:${BRAND.phone}`],
    [inHours(23, { location: { id: 2, name: 'Mare', address: '', phone: '+39 0586 1' } }), BRAND, LATE, 'tel:+39 0586 1'],
    [inHours(47), { ...BRAND, cancelMinHours: 48 }, /Mancano meno di 48 ore/, `tel:${BRAND.phone}`],
    [inHours(1), { ...BRAND, phone: '' }, LATE, undefined],
  ];
  for (const [appt, brand, want, tel] of cases) {
    const { views } = fakeCtx({ viewParams: { appt }, brand });
    const s = mount(Annulla);
    try {
      assert.match(text(s), want);
      assert.throws(() => button(s.tree, 'Sì, annulla'), /0 trovati/);
      assert.deepEqual(phone(s), tel ? [tel] : []);
      await tap(s, 'Torna alla home');
      assert.deepEqual([views, calls()], [[['home', undefined]], []]);
    } finally { s.unmount(); }
  }
  fakeCtx({ viewParams: { appt: inHours(25) } });
  const s = mount(Annulla);
  try { button(s.tree, 'Sì, annulla'); } finally { s.unmount(); }
});

test('Sposta sotto il preavviso: niente orari da scegliere, si chiama il salone (APP-06)', async () => {
  const { views } = fakeCtx({ viewParams: { appt: inHours(23) } });
  const s = mount(Sposta);
  try {
    assert.match(text(s), /Taglio \+ Colore.*Mancano meno di 24 ore: dall’app non si può più spostare\. Contatta il salone\./);
    assert.deepEqual([calls(), chips(s).length, phone(s)], [[], 0, [`tel:${BRAND.phone}`]]);
    await tap(s, 'Torna alla home');
    assert.deepEqual(views, [['home', undefined]]);
  } finally { s.unmount(); }
});

test('Annulla: il POST senza corpo, poi «Prenota di nuovo»; il 400 nel riquadro e nel toast, e non si ritenta', async () => {
  const { views, toasts } = fakeCtx({ viewParams: { appt: APPT } });
  const s = mount(Annulla);
  try {
    assert.deepEqual(calls(), []);
    button(s.tree, 'Sì, annulla').props.onClick();
    s.render();
    assert.match(text(s), /Annullamento…/);
    const post = pending('post', '/api/agenda/client/appointments/12/cancel');
    assert.deepEqual(post.map((c) => c.args), [[]]);
    await lost(post[0]);
    s.render();
    assert.deepEqual(toasts, [{ msg: 'Errore di rete', icon: 'alert' }]);
    await tap(s, 'Sì, annulla');
    await reply(pending('post', '/api/agenda/client/appointments/12/cancel')[1], { ...APPT, status: 'cancelled' });
    s.render();
    assert.match(text(s), /Appuntamento annullatoCi dispiace non vederti! Prenota quando vuoi, ti aspettiamo/);
    assert.doesNotMatch(text(s), /caparra/);
    await tap(s, 'Prenota di nuovo');
    await tap(s, 'Torna alla home');
    assert.deepEqual(views, [['prenota', undefined], ['home', undefined]]);
  } finally { s.unmount(); }
  const again = fakeCtx({ viewParams: { appt: APPT } });
  const r = mount(Annulla);
  try {
    await tap(r, 'Sì, annulla');
    await fail(pending('post', '/api/agenda/client/appointments/12/cancel')[0], 400, 'Annullamento non consentito: contatta il salone');
    r.render();
    assert.match(text(r), /Annullamento non consentito: contatta il saloneChiama il salone/);
    assert.deepEqual(again.toasts, [{ msg: 'Annullamento non consentito: contatta il salone', icon: 'alert' }]);
    assert.throws(() => button(r.tree, 'Sì, annulla'), /0 trovati/);
  } finally { r.unmount(); }
});

test('Annulla: «No, mantieni» e la freccia tornano alla home', async () => {
  const { views } = fakeCtx({ viewParams: { appt: APPT } });
  const s = mount(Annulla);
  try {
    await tap(s, 'No, mantieni');
    findAll(s.tree, (el) => el.type === 'button' && findAll(el, (x) => x.props?.name === 'chevL').length)[0].props.onClick();
    assert.deepEqual(views, [['home', undefined], ['home', undefined]]);
    assert.deepEqual(calls(), []);
  } finally { s.unmount(); }
});

// Rilievo #34: con più sedi la visita porta la sua sede, e Sposta e Annulla la
// dicono (lo spostamento resta in quella sede); senza `location` nulla cambia.
test('Sposta e Annulla dicono la sede della visita solo se il server la manda', async () => {
  const atSea = { ...APPT, location: { id: 2, name: 'Mare', address: 'Lungomare 5', phone: '' } };
  fakeCtx({ viewParams: { appt: atSea } });
  let s = mount(Sposta);
  try {
    assert.match(text(s), /10:00 · 1h 40mMare · Lungomare 5/);
  } finally { s.unmount(); }
  fakeCtx({ viewParams: { appt: atSea } });
  s = mount(Annulla);
  try {
    assert.match(text(s), /SoleMare · Lungomare 5/);
    assert.deepEqual(calls(), []);
  } finally { s.unmount(); }
  fakeCtx({ viewParams: { appt: APPT } });
  s = mount(Annulla);
  try {
    assert.doesNotMatch(text(s), /Lungomare|Mare/);
  } finally { s.unmount(); }
});
