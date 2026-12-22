// Un'operatrice che gira fra due sedi, nell'agenda di una (09-02 della revisione
// del 22/12/2026). Giulia alle 10:00 ha una cliente al Centro: nell'agenda di
// Mare la visita non si vede, la sua colonna era bianca, il menu diceva
// «Disponibile» e un trascinamento la prenotava due volte alla stessa ora
// senza dirlo. Il server manda gli intervalli (`elsewhere`), mai con chi.
// 09-04: chi è di un'altra sede ma qui ha già una visita ha la sua colonna;
// dandogliene un'altra la visita diventava «forzata» e niente diceva perché.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { explainSlot } from '../src/sections/agenda/lib.js';
import { dayDragContext, validateDrag } from '../src/sections/agenda/lib/drag.js';
import { locationOperators, rowsForTeam, teamFor, worksElsewhere } from '../src/sections/agenda/lib/team.js';
import { weekDays, weekShiftWarning } from '../src/sections/agenda/lib/week.js';
import { find, findAll, installDom, loadComponent, mount, ptr, rect, spy, textOf, tick } from './grid-harness.mjs';

const DAY_PARTS = ['OperatorHeaderCell', 'OpColorPicker', 'HourGutter', 'GridLines', 'NowLine', 'ClosedHours', 'AwayBlocks', 'GhostBlocks', 'VisitBlocks', 'DayDragBadge'];
const { default: DayGrid } = await loadComponent('apps/dashboard/src/sections/agenda/DayGrid.jsx', { expand: DAY_PARTS });
const WEEK_PARTS = ['WeekDayHeader', 'HourGutter', 'WeekDayColumn', 'GridLines', 'NowLine', 'ClosedHours', 'AwayBlocks', 'WeekDragBadge'];
const { default: WeekView } = await loadComponent('apps/dashboard/src/sections/agenda/WeekView.jsx', { expand: WEEK_PARTS });

const t = (it) => it;
const PXM = 1.35;
const DATE = '2026-10-01';
const away = [{ start: '10:00', end: '11:20', location: 'Centro' }];
const row = (extra = {}) => ({ operator: { id: 1, name: 'Giulia Verdi' }, windows: [['09:00', '19:00']], appointments: [], pauses: [], elsewhere: away, ...extra });

test('uno slot in cui lei è in un\'altra sede non è «Disponibile»: dice dove e fino a quando', () => {
  const at = (start, dur, r = row(), opts = {}) => explainSlot(r, start, dur, { rows: [r], ...opts });
  assert.deepEqual(at(600, 60), { ok: false, code: 'away', label: 'Impegnata in un’altra sede (Centro) fino alle 11:20', detail: '' });
  assert.equal(at(570, 60).code, 'away', 'ci finisce dentro');
  assert.equal(at(670, 15).code, 'away');
  assert.equal(at(540, 60).code, 'ok', 'finisce quando comincia l\'altra');
  assert.equal(at(680, 60).code, 'ok', 'comincia quando finisce l\'altra');
  // chi non vede quella sede non ne legge il nome
  assert.equal(at(600, 60, row({ elsewhere: [{ start: '10:00', end: '11:20', location: null }] })).label, 'Impegnata in un’altra sede fino alle 11:20');
  // con i turni per sede qui è «fuori turno» proprio perché lavora là: si dice il motivo vero
  assert.equal(at(600, 60, row({ windows: [] })).code, 'away');
  assert.equal(at(600, 60, row(), { nowMin: 720 }).code, 'past', 'un orario passato resta un orario passato');
  // server di prima, senza il campo
  assert.equal(at(600, 60, row({ elsewhere: undefined })).code, 'ok');
});

const bea = {
  id: 42, status: 'confirmed', operator_id: 1, start: `${DATE}T15:00:00+02:00`, client: { id: 7, full_name: 'Bea Blu' },
  total_duration_min: 60, total_price: '40.00',
  items: [{ id: 421, service_id: 1, service_name: 'Manicure', operator_id: 1, duration_min: 60, soak_min: 0, order: 0 }],
};

test('in vista giorno l\'impegno si vede in colonna, e trascinandoci sopra il badge lo dice', () => {
  installDom();
  globalThis.__dash = { t, lang: 'it', settings: { slot_interval_min: 15 }, modal: null, services: [], operators: [{ id: 1, first_name: 'Giulia', service_ids: [] }] };
  const scrollEl = {
    scrollTop: 0, clientHeight: 800, getBoundingClientRect: () => rect(0, 100, 600, 800),
    querySelector: (sel) => (sel === '.dk-tl-cols' ? colsEl : null), querySelectorAll: () => [],
    setPointerCapture() {}, addEventListener() {}, removeEventListener() {},
  };
  const colsEl = { getBoundingClientRect: () => rect(64, 160, 536, 24 * 60 * PXM), parentElement: { offsetTop: 60 } };
  const headEl = { getBoundingClientRect: () => rect(0, 100, 600, 60) };
  const cb = {};
  for (const k of ['onOpenAppt', 'onSlotMenu', 'onInvalidDrop', 'onDropOnDate', 'onDragChange', 'onSplitItem', 'onMoveAppt', 'onResizeItem',
    'onMovePause', 'onResizePause', 'onDeletePause', 'onHover', 'onLeave', 'setPicker', 'setOpColor']) cb[k] = spy();
  const rows = [row({ appointments: [bea] })];
  const m = mount(DayGrid, {
    rows, allRows: rows, date: DATE, nowMin: null, colorOf: () => '#C9B8F2', itemColor: null, pending: null, canWrite: true, showRevenue: true,
    picker: null, opPalette: [], pickMode: false, ghost: null, zoom: 1, onZoom: null, ...cb,
  }, {
    attach: (tree) => {
      tree.props.ref.current = scrollEl;
      const head = find(tree, (el) => el !== tree && el.props?.ref);
      if (head) head.props.ref.current = headEl;
    },
  });
  const drawn = findAll(m.tree, (el) => el.props?.['data-away'] !== undefined);
  assert.equal(drawn.length, 1);
  assert.equal(textOf(drawn[0]), 'Altra sede: Centro · 10:00–11:20');
  assert.deepEqual([drawn[0].props.style.top, drawn[0].props.style.height], [600 * PXM, 80 * PXM]);
  assert.equal(drawn[0].props.style.pointerEvents, 'none', 'il clic apre il menu dello slot');
  // Bea dalle 15:00 alle 10:00
  const block = () => find(m.tree, (el) => typeof el.type === 'function' && el.props.block?.item?.id === 421);
  block().props.onDown(ptr(300, 700));
  m.tree.props.onPointerMove(ptr(300, 700 - 300 * PXM));
  m.render();
  const badge = find(m.tree, (el) => String(el.props?.className || '').includes('dk-drag-badge'));
  assert.match(badge.props.className, /--warn/);
  assert.match(textOf(badge), /Impegnata in un’altra sede \(Centro\) fino alle 11:20/);
  // si sposta lo stesso, come ogni incastro: ma ora chi trascina lo sa
  m.tree.props.onPointerUp(ptr(300, 700 - 300 * PXM));
  assert.deepEqual(cb.onInvalidDrop.calls.map(([v]) => v.code), ['away']);
});

const W1 = ['2026-09-28', '2026-09-29', '2026-09-30', DATE, '2026-10-02', '2026-10-03', '2026-10-04'];
const OPS = [{ id: 1, first_name: 'Giulia', last_name: 'Verdi', location_id: null }];
const week = (shift = {}) => W1.map((date, i) => ({
  date, count: 0, by_status: {}, appointments: [],
  shifts: [{ operator_id: 1, windows: [['09:00', '19:00']], absence: null, out_of_team: null, elsewhere: i === 3 ? away : [], ...shift }],
}));

test('in settimana l\'impegno è nella sua sotto-colonna, anche in un salone senza turni', async () => {
  const days = weekDays(week(), null, OPS, 2, '');
  assert.deepEqual(days.map((d) => d.dayOps[0].elsewhere), [[], [], [], away, [], [], []]);
  assert.deepEqual(weekDays(week({ windows: [] }), null, OPS, 2, '')[3].dayOps[0].elsewhere, away);
  // e il badge del trascinamento lo dice, prima del fuori turno
  const at = (s, e) => [{ operator_id: 1, startMin: s, endMin: e }];
  assert.equal(weekShiftWarning(at(630, 690), days[3], t), 'Impegnata in un’altra sede (Centro) fino alle 11:20');
  assert.equal(weekShiftWarning(at(680, 740), days[3], t), null);
  assert.equal(weekShiftWarning(at(630, 690), days[2], t), null);
  assert.equal(weekShiftWarning(at(630, 690), weekDays(week({ windows: [] }), null, OPS, 2, '')[3], t), 'Impegnata in un’altra sede (Centro) fino alle 11:20');

  installDom();
  globalThis.__api = { get: spy(Promise.resolve(week())), post: spy(Promise.resolve({})) };
  globalThis.__dash = {
    t, lang: 'it', showRevenue: false, fireToast: spy(), openModal: spy(), hasScope: () => true, settings: { slot_interval_min: 15 },
    locationId: 2, modal: null, live: { subscribe: () => () => {} },
  };
  const m = mount(WeekView, {
    weekStart: W1[0], operators: OPS, colorOf: () => '#C9B8F2', itemColor: null, nowMin: null, pickMode: false, ghost: null, ghostDate: W1[0],
    zoom: 1, onZoom: null, onOpenDay: spy(), onNewAppt: spy(), onOpenAppt: spy(), undoMark: spy(0), undoAfter: spy(() => () => {}),
  });
  await tick();
  m.render();
  const drawn = findAll(m.tree, (el) => el.props?.['data-away'] !== undefined);
  assert.equal(drawn.length, 1);
  assert.equal(textOf(drawn[0]), 'Centro');
});

/* ---- chi è di un'altra sede (09-04) ---- */
const CENTRO = 1, MARE = 2;
const TEAM = [
  { id: 1, first_name: 'Giulia', service_ids: [1], location_id: MARE },
  { id: 2, first_name: 'Marta', service_ids: [1], location_id: CENTRO },
  { id: 3, first_name: 'Sole', service_ids: [1], location_id: null },
];

test('fra chi si sceglie in una sede: le sue operatrici, chi non ha sede e chi la visita ce l\'ha già', () => {
  const names = (list) => list.map((o) => o.first_name);
  assert.deepEqual(names(locationOperators(TEAM, MARE)), ['Giulia', 'Sole']);
  assert.deepEqual(names(teamFor(TEAM, MARE)), ['Giulia', 'Sole']);
  assert.deepEqual(names(teamFor(TEAM, MARE, new Set([2]))), ['Giulia', 'Marta', 'Sole'], 'nell\'ordine di sempre');
  assert.deepEqual(names(teamFor(TEAM, null)), ['Giulia', 'Marta', 'Sole'], 'una visita senza sede va a chiunque');
  assert.deepEqual([worksElsewhere(TEAM[1], MARE), worksElsewhere(TEAM[2], MARE), worksElsewhere(TEAM[1], null), worksElsewhere(undefined, MARE)], [true, false, false, false]);
  const rows = [{ key: 'a', operator_id: 1 }, { key: 'b', operator_id: 2 }, { key: 'c', operator_id: null }];
  assert.deepEqual(rowsForTeam(rows, teamFor(TEAM, MARE)).map((r) => r.operator_id), [1, null, null]);
  assert.equal(rowsForTeam([rows[0], rows[2]], teamFor(TEAM, MARE)).length, 2);
  const same = [rows[0]];
  assert.equal(rowsForTeam(same, teamFor(TEAM, MARE)), same, 'niente da cambiare: lo stesso elenco');
});

const visitOf = (id, op, min, location_id = MARE) => ({
  id, status: 'confirmed', operator_id: op, location_id, start: `${DATE}T${String(min / 60).padStart(2, '0')}:00:00+02:00`, client: { id, full_name: 'Cliente ' + id }, total_duration_min: 60,
  items: [{ id: id * 10, service_id: 1, service_name: 'Manicure', operator_id: op, duration_min: 60, soak_min: 0, order: 0 }],
});
const dayRow = (o, appts) => ({ operator: { id: o.id, name: o.first_name }, windows: [['09:00', '19:00']], appointments: appts, pauses: [], elsewhere: [] });

test('trascinando una visita nella colonna di chi è di un\'altra sede il badge lo dice, chi ce l\'ha già la sposta e basta', () => {
  const own = visitOf(7, 2, 600), mine = visitOf(8, 1, 900), free = visitOf(9, 1, 960, null);
  const rows = [dayRow(TEAM[0], [mine, free]), dayRow(TEAM[1], [own])];
  const ctx = dayDragContext({ rows, operators: TEAM, step: 15, nowMin: null, t });
  const drag = (appt, from, to, ns, detach = false) => {
    const block = ctx.blocks.find((b) => b.apptId === appt.id);
    return validateDrag(ctx, { kind: 'item', block, itemId: block.item.id, apptId: appt.id, orig: block.startMin, origOp: from, nop: to, ns, detach });
  };
  const away2 = { ok: false, code: 'elsewhere', label: 'Lavora in un’altra sede', detail: '' };
  assert.deepEqual(drag(mine, 1, 2, 720), away2, 'la visita passa a Marta, del Centro');
  assert.deepEqual(drag(mine, 1, 2, 720, true), away2, 'anche il solo servizio');
  assert.equal(drag(own, 2, 2, 720).code, 'ok', 'Marta sposta la sua');
  assert.equal(drag(own, 2, 1, 720).code, 'ok', 'e la dà a chi lavora qui');
  assert.equal(drag(free, 1, 2, 720).code, 'ok', 'una visita senza sede va a chiunque');
  // in settimana, lo stesso avviso (prima viene l'impegno, che è una cliente che aspetta)
  const week1 = weekDays(week(), null, TEAM, MARE, '')[3];
  assert.equal(weekShiftWarning([{ operator_id: 2, startMin: 600, endMin: 660 }], week1, t, true), 'Lavora in un’altra sede');
  assert.equal(weekShiftWarning([{ operator_id: 1, startMin: 600, endMin: 660 }], week1, t, true), 'Impegnata in un’altra sede (Centro) fino alle 11:20');
});

test('il menu di uno spazio nella colonna di chi è di un\'altra sede non dice «Disponibile»', () => {
  installDom();
  globalThis.__dash = { t, lang: 'it', settings: { slot_interval_min: 15 }, modal: null, services: [], operators: TEAM, locationId: MARE };
  const rows = [dayRow(TEAM[0], [visitOf(8, 1, 900)]), dayRow(TEAM[1], [visitOf(7, 2, 600)])];
  const onSlotMenu = spy();
  const m = mount(DayGrid, {
    rows, allRows: rows, date: DATE, nowMin: null, colorOf: () => '#C9B8F2', itemColor: null, pending: null, canWrite: true, showRevenue: true,
    picker: null, opPalette: [], pickMode: false, ghost: null, zoom: 1, onZoom: null, onSlotMenu,
    onOpenAppt: spy(), onInvalidDrop: spy(), onDropOnDate: spy(), onDragChange: spy(), onSplitItem: spy(), onMoveAppt: spy(), onResizeItem: spy(),
    onMovePause: spy(), onResizePause: spy(), onDeletePause: spy(), onHover: spy(), onLeave: spy(), setPicker: spy(), setOpColor: spy(),
  });
  const cols = find(m.tree, (el) => el.props?.className === 'dk-tl-cols').props.children.flat(Infinity)
    .filter((el) => el?.props?.onClick && el.props.style?.borderRadius === '0 0 10px 10px');
  assert.equal(cols.length, 2);
  const click = (col) => { const el = { getBoundingClientRect: () => rect(0, 0, 100, 24 * 60 * PXM) }; col.props.onClick({ target: el, currentTarget: el, clientX: 10, clientY: 720 * PXM + 1 }); };
  cols.forEach(click);
  assert.deepEqual(onSlotMenu.calls.map(([op, min, , , v]) => [op, min, v.code]), [[1, 720, 'ok'], [2, 720, 'elsewhere']]);
});
