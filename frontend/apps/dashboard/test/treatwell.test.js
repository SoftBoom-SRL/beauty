import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  TREATWELL_EXTENSION_ID, browserKind, compareVersions, hasLocationChoice, installSteps, linkState, locationHint,
  locationOptions, mappingChanges, opLabel, pingPlugin, sendCodeToPlugin, stateText, unmappedCount,
} from '../src/sections/impostazioni/treatwell.js';

const t = (it) => it;

test('la sede collegata: la scelta c’è solo con più sedi, e si dice cosa succede', () => {
  const locs = [{ id: 1, name: 'Centro', is_default: true }, { id: 2, name: 'Mare', is_default: false }];
  assert.equal(hasLocationChoice([locs[0]]), false);
  assert.equal(hasLocationChoice(locs), true);
  assert.deepEqual(locationOptions(locs, t).map((o) => [o.value, o.label]), [
    [null, 'Non scelta (come finora)'], [1, 'Centro · principale'], [2, 'Mare'],
  ]);
  // non scelta: come finora, e cosa cambierebbe
  assert.match(locationHint({ location_id: null }, locs, t), /arrivano nella sede principale.*tutte le sedi/);
  assert.match(locationHint({}, locs, t), /tutte le sedi/);
  assert.match(locationHint({ location_id: 2 }, locs, t), /arrivano in Mare; sul gestionale si scrivono solo le visite di Mare\. .*restano allineate/);
  assert.match(locationHint({ location_id: 1 }, locs, t), /le visite di Centro e quelle senza sede/);
  for (const id of [null, 1, 2]) assert.doesNotMatch(locationHint({ location_id: id }, locs, t), /treatwell/i);
});

test('lo stato del collegamento: non collegato, spento, senza login, a posto', () => {
  assert.equal(linkState(null), 'loading');
  assert.equal(linkState({ paired: false }), 'unpaired');
  assert.equal(linkState({ paired: true, online: false }), 'offline');
  assert.equal(linkState({ paired: true, online: true, treatwell_logged_in: false }), 'no_login');
  assert.equal(linkState({ paired: true, online: true, treatwell_logged_in: true }), 'ok');
  assert.equal(stateText({ paired: true, online: false, last_seen_at: 'x' }, t, () => 'ieri').tone, 'danger');
  assert.match(stateText({ paired: true, online: false, last_seen_at: 'x' }, t, () => 'ieri').sub, /ieri/);
});

test('agli utenti il gestionale esterno non si nomina', () => {
  const states = [null, { paired: false }, { paired: true, online: false }, { paired: true, online: true }, { paired: true, online: true, treatwell_logged_in: true }];
  for (const s of states) {
    const { title, sub } = stateText(s, t);
    assert.doesNotMatch(`${title} ${sub}`, /treatwell/i);
  }
});

test('i passi dell’installazione si spuntano da soli', () => {
  const none = installSteps({ browser: 'chrome', plugin: null, status: { paired: false } });
  assert.deepEqual(none.map((s) => s.done), [true, false, false, false, false, false]);
  const installed = installSteps({ browser: 'chrome', plugin: { version: '3.1.0' }, status: { paired: false } });
  assert.deepEqual(installed.map((s) => s.done), [true, true, true, false, false, false]);
  const all = installSteps({ browser: 'chrome', plugin: { version: '3.1.0' }, status: { paired: true, online: true, treatwell_logged_in: true } });
  assert.ok(all.every((s) => s.done));
  // Guardando il pannello da un altro computer (o browser) il plugin non si vede,
  // ma se è collegato e acceso i passi sono fatti lo stesso.
  const elsewhere = installSteps({ browser: 'other', plugin: null, status: { paired: true, online: true, treatwell_logged_in: true } });
  assert.ok(elsewhere.every((s) => s.done));
});

test('browser e versioni', () => {
  assert.equal(browserKind('Mozilla/5.0 (Macintosh) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'), 'chrome');
  assert.equal(browserKind('Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0'), 'edge');
  assert.equal(browserKind('Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15'), 'other');
  assert.equal(browserKind('Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0'), 'other');
  assert.equal(compareVersions('3.0.0', '3.1.0'), -1);
  assert.equal(compareVersions('3.1.0', '3.1.0'), 0);
  assert.equal(compareVersions('3.10.0', '3.9.9'), 1);
});

test('si salvano solo gli abbinamenti cambiati, compreso quello tolto', () => {
  const original = { staff: [{ treatwell_id: 1, operator_id: 10 }, { treatwell_id: 2, operator_id: null }], services: [{ treatwell_id: 5, service_id: 50 }] };
  const draft = { staff: [{ treatwell_id: 1, operator_id: 10 }, { treatwell_id: 2, operator_id: 20 }], services: [{ treatwell_id: 5, service_id: null }] };
  assert.deepEqual(mappingChanges(original, draft), { staff: [{ treatwell_id: 2, operator_id: 20 }], services: [{ treatwell_id: 5, service_id: null }] });
  assert.equal(unmappedCount(draft), 1);
});

test('le operazioni da guardare: non riuscite, ferme o con un conflitto', () => {
  assert.equal(opLabel({ kind: 'book', status: 'done' }, t).bad, false);
  assert.equal(opLabel({ kind: 'book', status: 'done', conflict: 'già occupato' }, t).bad, true);
  assert.equal(opLabel({ kind: 'cancel', status: 'blocked' }, t).kind, 'Disdici');
});

test('il pannello parla con il plugin di questo Chrome; senza plugin non si blocca', async () => {
  const sent = [];
  const chromeWithPlugin = {
    runtime: {
      lastError: undefined,
      sendMessage(id, msg, cb) { sent.push([id, msg]); cb(msg.type === 'ping' ? { ok: true, version: '3.1.0', paired: false } : { ok: true }); },
    },
  };
  assert.deepEqual(await pingPlugin(chromeWithPlugin), { ok: true, version: '3.1.0', paired: false });
  assert.equal(await sendCodeToPlugin('123456', 'https://api', chromeWithPlugin), true);
  assert.deepEqual(sent.map(([id]) => id), [TREATWELL_EXTENSION_ID, TREATWELL_EXTENSION_ID]);
  assert.deepEqual(sent[1][1], { type: 'pair', code: '123456', api: 'https://api' });

  const chromeWithout = { runtime: { lastError: { message: 'no receiver' }, sendMessage(id, msg, cb) { cb(undefined); } } };
  assert.equal(await pingPlugin(chromeWithout), null);
  assert.equal(await sendCodeToPlugin('123456', 'https://api', chromeWithout), false);
  assert.equal(await pingPlugin(undefined), null);
});
