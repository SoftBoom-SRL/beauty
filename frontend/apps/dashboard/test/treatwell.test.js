import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  TREATWELL_EXTENSION_ID, addConnectionState, browserKind, compareVersions, connectionLabel, connectionRows,
  hasLocationChoice, installSteps, linkState, locationHint, locationOptions, mappingChanges, opLabel,
  overallLinkState, pingPlugin, pluginUpdate, sendCodeToPlugin, stateText, unmappedCount,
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

test('l’aggiornamento del plugin si propone anche da un altro computer', () => {
  const latest = { version: '3.2.0' };
  const reception = { paired: true, plugin_version: '3.1.0' };
  assert.deepEqual(pluginUpdate({ version: '3.1.0' }, reception, latest), { from: '3.1.0', to: '3.2.0', here: true });
  assert.deepEqual(pluginUpdate(null, reception, latest), { from: '3.1.0', to: '3.2.0', here: false });
  // Qui è già nuovo: resta indietro quello della reception.
  assert.equal(pluginUpdate({ version: '3.2.0' }, reception, latest).here, false);
  assert.equal(pluginUpdate(null, { paired: true, plugin_version: '3.2.0' }, latest), null);
  assert.equal(pluginUpdate(null, { paired: false, plugin_version: '3.1.0' }, latest), null);
  assert.equal(pluginUpdate(null, { paired: true, plugin_version: '' }, latest), null);
  assert.equal(pluginUpdate({ version: '3.1.0' }, reception, null), null);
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

test('più sedi collegate: un collegamento per sede, e «Collega un’altra sede» solo quando serve', () => {
  const locs = [{ id: 1, name: 'Centro', is_default: true }, { id: 2, name: 'Mare' }, { id: 3, name: 'Monte' }];
  const ok = { paired: true, online: true, treatwell_logged_in: true };
  // Una sede sola, o un collegamento solo non ancora fatto: niente di nuovo.
  assert.equal(addConnectionState({ connections: [{ id: 9, location_id: null, ...ok }] }, [locs[0]], t).show, false);
  assert.equal(addConnectionState({ connections: [{ id: 9, location_id: null, paired: false }] }, locs, t).show, false);
  assert.equal(addConnectionState({}, locs, t).show, false);
  // Il collegamento di sempre vale per tutte le sedi: prima se ne sceglie la sede.
  const allLocations = addConnectionState({ connections: [{ id: 9, location_id: null, ...ok }] }, locs, t);
  assert.equal(allLocations.show, true);
  assert.match(allLocations.blocked, /Prima scegli la sede/);
  // Con la sua sede: si collegano le altre, non quella.
  const centre = addConnectionState({ connections: [{ id: 9, location_id: 1, ...ok }] }, locs, t);
  assert.deepEqual([centre.blocked, centre.free.map((l) => l.name)], ['', ['Mare', 'Monte']]);
  // Tutte collegate: il pulsante sparisce.
  const all = locs.map((l, i) => ({ id: 10 + i, location_id: l.id, ...ok }));
  assert.equal(addConnectionState({ connections: all }, locs, t).show, false);
});

test('l’elenco dei collegamenti dice sede e stato di ognuno; la scelta della sede non propone quelle prese', () => {
  const locs = [{ id: 1, name: 'Centro', is_default: true }, { id: 2, name: 'Mare' }, { id: 3, name: 'Monte' }];
  const status = {
    connection_id: 11,
    connections: [
      { id: 10, primary: true, location_id: 1, paired: true, online: true, treatwell_logged_in: true, ops: { pending: 0, blocked: 1, failed: 1 } },
      { id: 11, primary: false, location_id: 2, paired: false, online: false },
    ],
  };
  assert.deepEqual(connectionRows(status, locs, t).map((r) => [r.label, r.state, r.tone, r.selected, r.problems]), [
    ['Centro', 'ok', 'ok', false, 2], ['Mare', 'unpaired', 'muted', true, 0],
  ]);
  assert.equal(connectionLabel({ location_id: null }, locs, t), 'Tutte le sedi');
  // Con più collegamenti niente «non scelta», e il Centro è già dell’altro.
  assert.deepEqual(locationOptions(locs, t, status).map((o) => o.value), [2, 3]);
  // Con uno solo resta tutto come prima.
  assert.deepEqual(locationOptions(locs, t, { connection_id: 10, connections: [status.connections[0]] }).map((o) => o.value), [null, 1, 2, 3]);
  assert.deepEqual(locationOptions(locs, t).map((o) => o.value), [null, 1, 2, 3]);
});

test('la riga in Impostazioni: con più sedi lo stato che chiede attenzione, con una come prima', () => {
  const ok = { paired: true, online: true, treatwell_logged_in: true };
  assert.equal(overallLinkState({ ...ok, connections: [{ id: 1, ...ok }] }), 'ok');
  assert.equal(overallLinkState({ paired: false, connections: [] }), 'unpaired');
  assert.equal(overallLinkState(null), 'loading');
  assert.equal(overallLinkState({ ...ok, connections: [{ id: 1, ...ok }, { id: 2, paired: false }] }), 'unpaired');
  assert.equal(overallLinkState({ ...ok, connections: [{ id: 1, ...ok }, { id: 2, paired: true, online: false }] }), 'offline');
  assert.equal(overallLinkState({ ...ok, connections: [{ id: 1, ...ok }, { id: 2, ...ok }] }), 'ok');
});
