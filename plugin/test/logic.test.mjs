import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { wsUrl } from '../lib/portal.js';
import { DEFAULT_CONFIG } from '../lib/config.js';

// rules.js è uno script classico (lo carica la scheda di Treatwell): lo si valuta qui.
vm.runInThisContext(readFileSync(new URL('../lib/rules.js', import.meta.url), 'utf8'));
const { allowed, pick, fill, isLogout } = globalThis.TWRules;
const calls = DEFAULT_CONFIG.calls;

test('only the agenda calls of the logged-in venue are allowed', () => {
  assert.ok(allowed('GET', '/venues/27405.json', 27405, calls));
  assert.ok(allowed('GET', '/venues/27405/staff_members.json', 27405, calls));
  assert.ok(allowed('PUT', '/venues/27405/appointments/465/book.json', 27405, calls));
  assert.ok(allowed('PUT', '/venues/27405/customers/9/move_appointments.json', 27405, calls));
  // Un'altra venue, un metodo non previsto, un percorso fuori dall'agenda: no.
  assert.ok(!allowed('GET', '/venues/11111/staff_members.json', 27405, calls));
  assert.ok(!allowed('DELETE', '/venues/27405/customers/9.json', 27405, calls));
  assert.ok(!allowed('GET', '/users/me.json', 27405, calls));
  assert.ok(!allowed('GET', '/venues/27405/../11111.json', 27405, calls));
  // Anche una configurazione «larga» dal portale resta dentro la venue del login.
  const wide = [['GET', '.*']];
  assert.ok(!allowed('GET', '/admin/all.json', 27405, wide));
  assert.ok(allowed('GET', '/venues/27405/x.json', 27405, wide));
  // Solo percorsi già nella forma finale: il browser ne riscrive di più di quelli che si riconoscono a occhio.
  for (const path of ['%2e%2e/x.json', '.%2E/x.json', '..\\x.json', './x.json', '/x.json', 'x.json?y=1', 'x.json#y', 'x.json;y', 'x .json', '']) {
    assert.ok(!allowed('GET', `/venues/27405/${path}`, 27405, wide), path);
  }
});

test('config helpers', () => {
  assert.equal(pick({ data: { auth_token: 'abc' } }, 'data.auth_token'), 'abc');
  assert.deepEqual(fill({ user: { email: '{email}', password: '{password}' } }, { email: 'a@b.it', password: 'x' }), { user: { email: 'a@b.it', password: 'x' } });
  assert.equal(fill('WEBB2B_{email}_{ts}', { email: 'a@b.it', ts: 1 }), 'WEBB2B_a@b.it_1');
  assert.equal(isLogout(401, { errors: 'unauthorized' }, 'too long'), true);
  assert.equal(isLogout(401, { errors: { error: 'This is taking way too long.' } }, 'too long'), false);
  assert.equal(isLogout(500, {}, 'too long'), false);
});

test('the portal WebSocket address', () => {
  assert.equal(wsUrl('https://beautyapi.yourang.ai'), 'wss://beautyapi.yourang.ai/ws/treatwell');
  assert.equal(wsUrl('http://localhost:8010/'), 'ws://localhost:8010/ws/treatwell');
});
