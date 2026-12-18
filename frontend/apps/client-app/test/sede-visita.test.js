// Rilievo #34: dopo la prenotazione la web app dice in quale sede è la visita.
// La sede compariva solo nel riepilogo della prenotazione: il giorno dopo la
// Home e «Le tue prenotazioni» non la dicevano, e «Indicazioni» cercava il
// nome del salone (di solito la sede principale). Il server manda `location`
// solo quando le sedi prenotabili online sono più di una: senza, le schermate
// sono quelle di prima.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { addDays, isoAtMin, parseISO, todayStr, toDateStr } from '@youty/shared';
import { fakeCtx, loadScreen, pending, reply, text } from './fake-app.mjs';
import { findAll, mount, renderHook } from './load.mjs';

const { default: Home } = await loadScreen('src/screens/Home.jsx', ['DepositDue.jsx']);
const { default: Prenotazioni } = await loadScreen('src/screens/Prenotazioni.jsx', ['DepositDue.jsx']);

const day = toDateStr(addDays(parseISO(todayStr()), 3));
const APPT = {
  id: 12, start: isoAtMin(day, 600), end: isoAtMin(day, 630), status: 'confirmed',
  services: [{ service_id: 10, operator_id: 5, name: 'Taglio' }],
  operator: { id: 5, name: 'Sole' }, deposit_status: 'none', deposit_amount: '0.00', gifts: [],
};
const MARE = { id: 2, name: 'Mare', address: 'Lungomare 5', phone: '' };
const SESSION = { session: { access: 'x' }, client: { first_name: 'Giada' } };
/* Con la sessione la Home disegna la sua parte «loggata», che ha gli hook:
 * si monta quella, come uno schermo a sé. */
function mountLoggedHome() {
  const outer = renderHook(Home, {});
  const logged = outer.result.type;
  outer.unmount();
  return mount(logged);
}
const directions = (s) => findAll(s.tree, (el) => el.type === 'a' && /Indicazioni/.test(JSON.stringify(el.props.children ?? '')));

test('Home: il prossimo appuntamento dice la sede, e «Indicazioni» porta lì', async () => {
  fakeCtx(SESSION);
  const s = mountLoggedHome();
  try {
    await reply(pending('get', '/api/agenda/client/appointments')[0], { upcoming: [{ ...APPT, location: MARE }], past: [] });
    s.render();
    assert.match(text(s), /SoleMare · Lungomare 5/);
    const [link] = directions(s);
    assert.equal(link.props.href, 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent('The Parlour, Mare, Lungomare 5'));
  } finally { s.unmount(); }
});

test('Home e Prenotazioni senza `location` (una sede sola): come prima', async () => {
  fakeCtx(SESSION);
  const s = mountLoggedHome();
  try {
    await reply(pending('get', '/api/agenda/client/appointments')[0], { upcoming: [{ ...APPT, location: null }], past: [] });
    s.render();
    assert.doesNotMatch(text(s), /Lungomare/);
    assert.equal(directions(s)[0].props.href, 'https://www.google.com/maps/search/?api=1&query=The%20Parlour');
  } finally { s.unmount(); }
  fakeCtx(SESSION);
  const p = mount(Prenotazioni);
  try {
    await reply(pending('get', '/api/agenda/client/appointments')[0], { upcoming: [APPT], past: [] });
    p.render();
    assert.match(text(p), /10:00 · 30mSole/);
    assert.doesNotMatch(text(p), /Mare/);
  } finally { p.unmount(); }
});

test('Prenotazioni: ogni visita dice la sua sede', async () => {
  fakeCtx(SESSION);
  const s = mount(Prenotazioni);
  try {
    await reply(pending('get', '/api/agenda/client/appointments')[0], {
      upcoming: [{ ...APPT, location: MARE }],
      past: [{ ...APPT, id: 3, status: 'closed', location: { id: 1, name: 'Centro', address: '', phone: '' } }],
    });
    s.render();
    assert.match(text(s), /SoleMare · Lungomare 5/);
    assert.match(text(s), /SoleCentro/);
  } finally { s.unmount(); }
});
