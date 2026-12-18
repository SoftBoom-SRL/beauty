// «Note per il salone» al passo di conferma: facoltative, al massimo 500
// caratteri, nel POST come `client_note` solo se scritte. Senza nota la
// richiesta resta quella di sempre ({ items, start }).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isoAtMin, todayStr } from '@youty/shared';
import { CLIENT_NOTE_MAX, bookingBody } from '../src/screens/prenota/note.js';
import { fakeCtx, loadScreen, pending, reply, tap } from './fake-app.mjs';
import { button, findAll, mount } from './load.mjs';

const { default: Prenota } = await loadScreen('src/screens/prenota/index.jsx', ['DepositDue.jsx']);

const CATS = [
  { id: 2, name_it: 'Unghie', name_en: 'Nails', services: [
    { id: 20, name_it: 'Manicure', name_en: 'Manicure', price: '25.00', duration_min: 30 },
  ] },
];
const OPS = [{ id: 6, first_name: 'Luna', last_name: 'Bianchi', initials: 'LB', color: '#ddd', service_ids: [20] }];
const ITEMS = [{ service_id: 20, operator_id: null }];

test('il corpo della prenotazione: la nota solo se scritta, ripulita e tagliata', () => {
  assert.deepEqual(bookingBody(ITEMS, 'S', ''), { items: ITEMS, start: 'S' });
  assert.deepEqual(bookingBody(ITEMS, 'S', '   '), { items: ITEMS, start: 'S' });
  assert.deepEqual(bookingBody(ITEMS, 'S', undefined), { items: ITEMS, start: 'S' });
  assert.deepEqual(bookingBody(ITEMS, 'S', '  Arrivo tardi '), { items: ITEMS, start: 'S', client_note: 'Arrivo tardi' });
  assert.equal(bookingBody(ITEMS, 'S', 'x'.repeat(600)).client_note.length, CLIENT_NOTE_MAX);
});

async function toReview(s) {
  await reply(pending('get', '/api/catalog/public/services')[0], CATS);
  await reply(pending('get', '/api/staff/public/operators')[0], OPS);
  s.render();
  await tap(s, /Prenota nell’app/);
  await tap(s, /^Manicure/);
  await tap(s, /^Continua/);
  const req = pending('get', '/api/agenda/client/availability');
  const start = isoAtMin(todayStr(), 600);
  await reply(req.at(-1), [{ start, assignment: [] }]);
  s.render();
  await tap(s, '10:00');
  await tap(s, 'Continua');
  return start;
}

test('la nota scritta al riepilogo arriva al salone', async () => {
  fakeCtx({ session: { access: 'jwt', client: { id: 1 } } });
  const s = mount(Prenota);
  try {
    const start = await toReview(s);
    const field = findAll(s.tree, (el) => el.type === 'textarea' && el.props.id === 'client-note')[0];
    assert.ok(field, 'il campo «Note per il salone» c’è');
    assert.equal(field.props.maxLength, CLIENT_NOTE_MAX);
    field.props.onChange({ target: { value: 'Arrivo con il passeggino' } });
    s.render();
    button(s.tree, /Conferma prenotazione/).props.onClick();
    const post = pending('post', '/api/agenda/client/appointments');
    assert.deepEqual(post[0].args, [{ items: ITEMS, start, client_note: 'Arrivo con il passeggino' }]);
  } finally { s.unmount(); }
});

test('senza nota la prenotazione è quella di sempre', async () => {
  fakeCtx({ session: { access: 'jwt', client: { id: 1 } } });
  const s = mount(Prenota);
  try {
    const start = await toReview(s);
    button(s.tree, /Conferma prenotazione/).props.onClick();
    const post = pending('post', '/api/agenda/client/appointments');
    assert.deepEqual(post[0].args, [{ items: ITEMS, start }]);
  } finally { s.unmount(); }
});
