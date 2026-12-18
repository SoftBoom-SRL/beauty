// Staff e HR: l'orario di un giorno dal pannello dell'agenda (testo ↔
// finestre, stato del giorno), i tipi di assenza nuovi, il giorno cambiato in
// «Turni del team». Le funzioni pure di sections/staff/lib.js.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  ABSENCE_TYPES, AVAIL_META, dayLong, dayStatus, dayTextFromWindows, dayWindowsFromText, todayStatus,
} from '../src/sections/staff/lib.js';
import { offLabel } from '../src/sections/agenda/lib/week.js';
import { loadComponent } from './grid-harness.mjs';

const { cellLook } = await loadComponent('apps/dashboard/src/sections/staff/TeamRoster.jsx');

const t = (it) => it;

test('orario del giorno: «10–16» con la pausa diventa due finestre', () => {
  assert.deepEqual(dayWindowsFromText('10–16', ''), { ok: true, windows: [{ start_min: 600, end_min: 960 }] });
  assert.deepEqual(dayWindowsFromText('9-19', '13–14'), {
    ok: true, windows: [{ start_min: 540, end_min: 780 }, { start_min: 840, end_min: 1140 }],
  });
  assert.deepEqual(dayWindowsFromText('9:30–18', ''), { ok: true, windows: [{ start_min: 570, end_min: 1080 }] });
});

test('orario del giorno: testi sbagliati dicono che cosa non va', () => {
  assert.equal(dayWindowsFromText('', '').reason, 'empty');
  assert.equal(dayWindowsFromText('19–9', '').reason, 'hours');
  assert.equal(dayWindowsFromText('9–19', 'pranzo').reason, 'break');
  assert.equal(dayWindowsFromText('9–13', '13–14').reason, 'break_out');
});

test('le finestre del server riempiono il modulo come il pattern', () => {
  assert.deepEqual(dayTextFromWindows([['09:00', '13:00'], ['14:00', '19:00']]), { hours: '9–19', brk: '13–14' });
  assert.deepEqual(dayTextFromWindows([['10:30', '16:00']]), { hours: '10:30–16', brk: '' });
  assert.deepEqual(dayTextFromWindows([]), { hours: '', brk: '' });
});

test('lo stato del giorno in una riga', () => {
  const base = { windows: [['09:00', '19:00']], override: null, absence: null, out_of_team: null };
  assert.equal(dayStatus(base, t, 'it').kind, 'pattern');
  assert.equal(dayStatus({ ...base, override: { windows: [['10:00', '16:00']] }, windows: [['10:00', '16:00']] }, t, 'it').label, 'Orario di questo giorno: 10–16');
  assert.equal(dayStatus({ ...base, override: { windows: [] }, windows: [] }, t, 'it').kind, 'rest');
  assert.equal(dayStatus({ ...base, absence: { type: 'sick' }, windows: [] }, t, 'it').label, 'Assente: Malattia');
  assert.equal(dayStatus({ ...base, out_of_team: 'after', windows: [] }, t, 'it').kind, 'out');
  assert.equal(dayStatus({ ...base, windows: [] }, t, 'it').kind, 'off');
  assert.equal(dayStatus(null, t, 'it'), null);
});

test('malattia e formazione hanno colore e parola, in staff e in agenda', () => {
  assert.deepEqual(ABSENCE_TYPES.slice(0, 2), ['vacation', 'holiday']);
  for (const k of ['sick', 'training']) {
    assert.ok(ABSENCE_TYPES.includes(k));
    assert.ok(AVAIL_META[k].it && AVAIL_META[k].c && AVAIL_META[k].bg);
  }
  assert.equal(todayStatus({ absence_type: 'sick' }, t, 'it').label, 'Malattia');
  assert.equal(offLabel({ absence: 'sick' }, t), 'Malattia');
  assert.equal(offLabel({ absence: 'training' }, t), 'Formazione');
  // quelli di prima come prima
  assert.equal(offLabel({ absence: 'vacation' }, t), 'Ferie');
  assert.equal(offLabel({ absence: 'other' }, t), 'Assente');
});

test('la data del pannello nella lingua di chi guarda', () => {
  assert.equal(dayLong('2026-12-17', 'it'), 'Giovedì 17 dicembre');
  assert.equal(dayLong('2026-12-17', 'en'), 'Thursday 17 December');
});

test('«Turni del team»: il giorno con l\'orario cambiato dall\'agenda lo dice', () => {
  const open = { opening: [['09:00', '19:00']] };
  const plain = cellLook({ operator_id: 1, windows: [['09:00', '19:00']], shift_override: null }, open, t, 'it');
  assert.equal(plain.override, undefined, 'senza orario del giorno la casella è quella di prima');
  const changed = cellLook({ operator_id: 1, windows: [['10:00', '16:00']], shift_override: { windows: [['10:00', '16:00']] } }, open, t, 'it');
  assert.equal(changed.override, true);
  assert.deepEqual(changed.lines, ['10–16']);
  assert.match(changed.tip, /solo per questo giorno/);
  const rest = cellLook({ operator_id: 1, windows: [], shift_override: { windows: [] } }, open, t, 'it');
  assert.deepEqual([rest.kind, rest.lines[0], rest.override], ['off', 'Riposo', true]);
});
