// Staff e HR: l'orario di un giorno dal pannello dell'agenda (testo ↔
// finestre, stato del giorno), i tipi di assenza nuovi e il modulo dei
// contratti. Le funzioni pure di sections/staff/lib.js, e la linguetta HR
// (HrTab.jsx) montata con test/grid-harness.mjs.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  ABSENCE_TYPES, AVAIL_META, CONTRACT_KINDS, contractBody, dayLong, dayStatus, dayTextFromWindows, dayWindowsFromText,
  hrNum, occupancyStats, residualOf, todayStatus,
} from '../src/sections/staff/lib.js';
import { offLabel } from '../src/sections/agenda/lib/week.js';
import { find, installDom, loadComponent, mount, textOf } from './grid-harness.mjs';

const { cellLook } = await loadComponent('apps/dashboard/src/sections/staff/TeamRoster.jsx');
const { default: HrTab } = await loadComponent('apps/dashboard/src/sections/staff/HrTab.jsx');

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

test('«Permesso» è un tipo a sé, in coda; «Festività» resta festività', () => {
  // I tre pulsanti di sempre (Ferie, Festività, Altro) restano al loro posto:
  // con «Malattia» al terzo posto la reception, abituata a toccare il terzo
  // per «Altro», registrava come malattia un'assenza qualunque. I nuovi tipi
  // (malattia, formazione, permesso) si aggiungono dopo.
  assert.deepEqual(ABSENCE_TYPES.slice(0, 3), ['vacation', 'holiday', 'other']);
  assert.deepEqual(ABSENCE_TYPES, ['vacation', 'holiday', 'other', 'sick', 'training', 'permit']);
  assert.equal(AVAIL_META.permit.it, 'Permesso');
  assert.equal(AVAIL_META.holiday.it, 'Festività');
  assert.equal(offLabel({ absence: 'permit' }, t), 'Permesso');
  assert.equal(offLabel({ absence: 'holiday' }, t), 'Festività');
});

test('i numeri del riepilogo e il residuo', () => {
  assert.equal(hrNum('6.0', 'it'), '6');
  assert.equal(hrNum('61.25', 'it'), '61,25');
  assert.equal(hrNum('1040', 'it'), '1.040');   // le ore di un anno
  assert.equal(hrNum(null, 'it'), '—');
  assert.equal(residualOf(null), null);
  assert.deepEqual(residualOf('-2.0'), { value: -2, over: true });
  assert.deepEqual(residualOf('20'), { value: 20, over: false });
});

test('il modulo del contratto diventa il corpo della richiesta', () => {
  assert.equal(CONTRACT_KINDS.length, 6);
  const body = contractBody({ kind: 'part_time', start_date: '2026-01-15', end_date: '', weekly_hours: '24,5', gross_monthly_salary: ' 1250,50 ', level: ' 3° ', ccnl: '', note: '' }, t);
  assert.deepEqual(body, {
    kind: 'part_time', start_date: '2026-01-15', end_date: null, weekly_hours: '24.5', level: '3°', ccnl: '',
    gross_monthly_salary: '1250.50', note: '',
  });
  assert.equal(contractBody({ start_date: '2026-01-15', gross_monthly_salary: '1.500' }, t).gross_monthly_salary, '1500');
  assert.throws(() => contractBody({ start_date: '' }, t), /inizio/);
  assert.throws(() => contractBody({ start_date: '2026-02-01', end_date: '2026-01-01' }, t), /prima/);
  assert.throws(() => contractBody({ start_date: '2026-02-01', weekly_hours: 'tante' }, t), /Numero/);
});

test('occupazione: il riquadro c\'è solo se il server la manda, null = mese senza turni', () => {
  assert.deepEqual(occupancyStats([{ month: '2026-11', revenue: '10' }]), { known: false, last: null }, 'server di prima');
  assert.deepEqual(occupancyStats([{ month: '2026-11', occupancy_pct: 40.5 }, { month: '2026-12', occupancy_pct: null }]), { known: true, last: null });
  assert.deepEqual(occupancyStats([{ month: '2026-12', occupancy_pct: 62 }]), { known: true, last: 62 });
  assert.deepEqual(occupancyStats(null), { known: false, last: null });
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

/* ---- «Togli» il documento del contratto ----
 * Toccando il nome del documento sul tablet si prendeva «Togli», a pochi
 * pixel: il contratto firmato e scansionato spariva dal disco al primo tocco,
 * senza conferma e senza blocco del doppio clic. */
const flush = () => new Promise((r) => setTimeout(r, 0));

async function hrWithDocument({ confirm }) {
  installDom();
  const asked = [];
  globalThis.window.confirm = (msg) => { asked.push(msg); return confirm; };
  const deleted = [];
  let finish = () => {};
  const contract = { id: 7, kind: 'permanent', start_date: '2026-01-01', end_date: null, document_url: '/media/c.pdf', document_name: 'contratto firmato.pdf' };
  globalThis.__api = {
    // il riepilogo resta in caricamento: qui conta solo la sezione dei contratti
    get: (url) => (url.endsWith('/contracts') ? Promise.resolve([contract]) : new Promise(() => {})),
    post: () => Promise.resolve({}), put: () => Promise.resolve({}), patch: () => Promise.resolve({}),
    del: (url) => { deleted.push(url); return new Promise((r) => { finish = r; }); },
  };
  const m = mount(HrTab, { operatorId: 3, t: (it) => it, lang: 'it', fireToast: () => {} });
  await flush(); m.render();
  const removeBtn = () => find(m.tree, (el) => el.type === 'button' && textOf(el) === 'Togli');
  return { m, asked, deleted, removeBtn, finish: () => finish() };
}

test('«Togli» chiede conferma col nome del file prima di cancellare il documento', async () => {
  const g = await hrWithDocument({ confirm: false });
  g.removeBtn().props.onClick();
  await flush(); g.m.render();
  assert.equal(g.asked.length, 1);
  assert.ok(g.asked[0].includes('contratto firmato.pdf'), g.asked[0]);
  assert.deepEqual(g.deleted, [], 'senza conferma il file resta');
  assert.ok(g.removeBtn(), 'il documento è ancora lì');
});

test('confermato, il documento si toglie una volta sola: il pulsante è bloccato durante la richiesta', async () => {
  const g = await hrWithDocument({ confirm: true });
  g.removeBtn().props.onClick();
  g.m.render();
  assert.deepEqual(g.deleted, ['/api/staff/3/contracts/7/document']);
  assert.equal(g.removeBtn().props.disabled, true);
  g.removeBtn().props.onClick();  // il doppio tocco mentre la richiesta è in corso
  g.m.render();
  assert.equal(g.deleted.length, 1);
  g.finish();
  await flush(); g.m.render();
  assert.equal(g.removeBtn().props.disabled, false);
});
