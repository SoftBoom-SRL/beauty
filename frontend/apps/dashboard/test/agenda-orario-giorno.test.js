// «Orario di questo giorno»: la testata dell'operatrice apre il pannello solo
// a chi ha il permesso «team» (la sezione passa `onOpenShiftDay`); senza, la
// testata è quella di prima, senza ruoli né clic in più. Vista giorno e
// vista settimana, più il collegamento alla scheda in Staff.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { findAll, installDom, loadComponent, mount, rect, spy, tick } from './grid-harness.mjs';
import { staffShiftsIdOf, staffShiftsLink } from '../src/sections/staff/lib.js';

const DAY_PARTS = ['OperatorHeaderCell', 'OpColorPicker', 'HourGutter', 'GridLines', 'NowLine', 'ClosedHours', 'GhostBlocks', 'VisitBlocks', 'DayDragBadge'];
const { default: DayGrid } = await loadComponent('apps/dashboard/src/sections/agenda/DayGrid.jsx', { expand: DAY_PARTS });
const WEEK_PARTS = ['WeekDayHeader', 'HourGutter', 'WeekDayColumn', 'GridLines', 'NowLine', 'WeekDragBadge'];
const { default: WeekView } = await loadComponent('apps/dashboard/src/sections/agenda/WeekView.jsx', { expand: WEEK_PARTS });

const scrollBox = () => ({
  scrollTop: 0, scrollLeft: 0, clientHeight: 800, clientWidth: 1000, scrollWidth: 1000,
  getBoundingClientRect: () => rect(0, 100, 1000, 800),
  querySelector: () => null, querySelectorAll: () => [], setPointerCapture() {}, addEventListener() {}, removeEventListener() {},
});
const event = () => ({ currentTarget: { getBoundingClientRect: () => rect(40, 60, 120, 30) }, preventDefault() {} });

function mountDay(extra = {}) {
  installDom();
  globalThis.__dash = { t: (it) => it, lang: 'it', settings: { slot_interval_min: 15 }, modal: null, services: [], operators: [] };
  const rows = [
    { operator: { id: 1, name: 'Anna Rossi' }, windows: [['09:00', '19:00']], appointments: [], pauses: [] },
    { operator: { id: 2, name: 'Bea Neri', inactive: true }, windows: [], appointments: [], pauses: [] },
  ];
  const cb = {};
  for (const k of ['onOpenAppt', 'onSlotMenu', 'onInvalidDrop', 'onDropOnDate', 'onDragChange', 'onSplitItem', 'onMoveAppt',
    'onResizeItem', 'onMovePause', 'onResizePause', 'onDeletePause', 'onHover', 'onLeave', 'setPicker', 'setOpColor', 'onZoom', 'onWidthZoom']) cb[k] = spy();
  const scrollEl = scrollBox();
  return mount(DayGrid, {
    rows, allRows: rows, date: '2026-10-01', nowMin: null, colorOf: () => '#E53935', itemColor: null, pending: null, canWrite: true,
    showRevenue: false, picker: null, opPalette: [], pickMode: false, ghost: null, zoom: 1, widthZoom: 1, widthApi: { current: null }, ...cb, ...extra,
  }, { attach: (tree) => { tree.props.ref.current = scrollEl; } });
}

test('vista giorno: senza il permesso «team» la testata resta com\'era', () => {
  const m = mountDay();
  assert.equal(findAll(m.tree, (el) => el.props?.['data-open-day'] === '').length, 0);
  assert.equal(findAll(m.tree, (el) => el.props?.role === 'button').length, 0);
});

test('vista giorno: avatar e nome aprono l\'orario di quel giorno, non per chi non è più in team', () => {
  const open = spy();
  const m = mountDay({ onOpenShiftDay: open });
  const targets = findAll(m.tree, (el) => el.props?.['data-open-day'] === '');
  assert.equal(targets.length, 2, 'avatar e nome di Anna; Bea è disattivata');
  targets[1].props.onClick(event());
  assert.deepEqual(open.calls[0], [{ opId: 1, name: 'Anna Rossi', date: '2026-10-01', x: 40, y: 98 }]);
  targets[0].props.onKeyDown({ ...event(), key: 'Enter' });
  assert.equal(open.calls.length, 2, 'anche da tastiera');
});

async function mountWeek(extra = {}) {
  installDom();
  let resolve = null;
  globalThis.__api = {
    get: () => new Promise((r) => { resolve = r; }),
    post: () => Promise.resolve({}), put: () => Promise.resolve({}), patch: () => Promise.resolve({}), del: () => Promise.resolve({}),
  };
  globalThis.__dash = {
    t: (it) => it, lang: 'it', showRevenue: false, fireToast: spy(), openModal: spy(), hasScope: () => true,
    settings: { slot_interval_min: 15 }, locationId: null, modal: null, live: { subscribe: () => () => {} },
  };
  const scrollEl = scrollBox();
  const m = mount(WeekView, {
    weekStart: '2026-09-28', operators: [{ id: 1, first_name: 'Anna', last_name: 'Rossi' }], colorOf: () => '#E53935',
    itemColor: null, nowMin: null, onOpenDay: spy(), onNewAppt: spy(), onOpenAppt: spy(), pickMode: false, ghost: null,
    ghostDate: '2026-09-28', zoom: 1, onZoom: null, widthZoom: 1, onWidthZoom: spy(), widthApi: { current: null }, ...extra,
  }, { attach: (tree) => { if (tree?.props?.ref) tree.props.ref.current = scrollEl; } });
  const dates = ['2026-09-28', '2026-09-29', '2026-09-30', '2026-10-01', '2026-10-02', '2026-10-03', '2026-10-04'];
  resolve(dates.map((date) => ({ date, count: 0, by_status: {}, appointments: [], shifts: [{ operator_id: 1, windows: [['09:00', '19:00']], absence: null }] })));
  await tick();
  m.render();
  return m;
}

test('vista settimana: la sotto-colonna apre l\'orario di quel giorno solo con il permesso', async () => {
  let m = await mountWeek();
  let heads = findAll(m.tree, (el) => el.props?.className === 'dk-wsub');
  assert.equal(heads.length, 7);
  assert.ok(heads.every((h) => h.props.onClick === undefined && h.props.style.cursor === 'default'));
  const open = spy();
  m = await mountWeek({ onOpenShiftDay: open });
  heads = findAll(m.tree, (el) => el.props?.className === 'dk-wsub');
  heads[3].props.onClick(event());
  assert.deepEqual(open.calls[0], [{ opId: 1, name: 'Anna Rossi', date: '2026-10-01', x: 40, y: 98 }]);
});

test('dal pannello alla scheda in Staff, sui turni', () => {
  assert.equal(staffShiftsLink(7), 'staff-shifts:7');
  assert.equal(staffShiftsIdOf('staff-shifts:7'), 7);
  assert.equal(staffShiftsIdOf('appt:7'), null);
  assert.equal(staffShiftsIdOf(null), null);
});
