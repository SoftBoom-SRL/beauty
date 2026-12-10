import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  TREATWELL_EXTENSION_ID, linkState, mappingChanges, opLabel, sendCodeToPlugin, stateText, unmappedCount,
} from '../src/sections/impostazioni/treatwell.js';

const t = (it) => it;

test('lo stato del collegamento: non collegato, spento, senza login, a posto', () => {
  assert.equal(linkState(null), 'loading');
  assert.equal(linkState({ paired: false }), 'unpaired');
  assert.equal(linkState({ paired: true, online: false }), 'offline');
  assert.equal(linkState({ paired: true, online: true, treatwell_logged_in: false }), 'no_login');
  assert.equal(linkState({ paired: true, online: true, treatwell_logged_in: true }), 'ok');
  assert.equal(stateText({ paired: true, online: false, last_seen_at: 'x' }, t, () => 'ieri').tone, 'danger');
  assert.match(stateText({ paired: true, online: false, last_seen_at: 'x' }, t, () => 'ieri').sub, /ieri/);
});

test('si salvano solo gli abbinamenti cambiati, compreso quello tolto', () => {
  const original = {
    staff: [{ treatwell_id: 1, operator_id: 10 }, { treatwell_id: 2, operator_id: null }],
    services: [{ treatwell_id: 5, service_id: 50 }],
  };
  const draft = {
    staff: [{ treatwell_id: 1, operator_id: 10 }, { treatwell_id: 2, operator_id: 20 }],
    services: [{ treatwell_id: 5, service_id: null }],
  };
  assert.deepEqual(mappingChanges(original, draft), {
    staff: [{ treatwell_id: 2, operator_id: 20 }],
    services: [{ treatwell_id: 5, service_id: null }],
  });
  assert.equal(unmappedCount(draft), 1);
});

test('le operazioni da guardare: non riuscite, ferme o con un conflitto', () => {
  assert.equal(opLabel({ kind: 'book', status: 'done' }, t).bad, false);
  assert.equal(opLabel({ kind: 'book', status: 'done', conflict: 'già occupato' }, t).bad, true);
  assert.equal(opLabel({ kind: 'cancel', status: 'blocked' }, t).kind, 'Disdici');
});

test('il codice va al plugin di questo Chrome; senza plugin si mostra il codice', async () => {
  const sent = [];
  const chromeWithPlugin = {
    runtime: {
      lastError: undefined,
      sendMessage(id, msg, cb) { sent.push([id, msg]); cb({ ok: true }); },
    },
  };
  assert.equal(await sendCodeToPlugin('123456', 'https://api', chromeWithPlugin), true);
  assert.deepEqual(sent, [[TREATWELL_EXTENSION_ID, { type: 'pair', code: '123456', api: 'https://api' }]]);

  const chromeWithout = { runtime: { lastError: { message: 'no receiver' }, sendMessage(id, msg, cb) { cb(undefined); } } };
  assert.equal(await sendCodeToPlugin('123456', 'https://api', chromeWithout), false);
  assert.equal(await sendCodeToPlugin('123456', 'https://api', undefined), false);
});
