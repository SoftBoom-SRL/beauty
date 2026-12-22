// Il campo «giorno» che si ricarica a ogni data (ui/DateInput.jsx vero, montato
// con test/grid-harness.mjs): «Vai a una data», il giorno da sfogliare nel
// pannello della visita, «Riprogramma» e la data di «Nuova prenotazione».
// Revisione del 22/12/2026, 09-15: scrivendo l'anno l'agenda dietro saltava a
// «Dic 1902» con «Data non valida» a ogni cifra; 09-09: cliccando la data di
// «Nuova prenotazione» il calendario non si apriva.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { isoAtMin, parseISO, toDateStr, todayStr } from '@youty/shared';
import { find, installDom, loadComponent, mount, spy } from './grid-harness.mjs';

const AG = 'apps/dashboard/src/sections/agenda/';
const { default: DateInput } = await loadComponent('apps/dashboard/src/ui/DateInput.jsx');
const { default: DateBar } = await loadComponent(AG + 'modals/newappt/DateBar.jsx');
const { default: RescheduleFlow } = await loadComponent(AG + 'modals/RescheduleFlow.jsx');

const plus = (n) => { const d = parseISO(todayStr()); d.setDate(d.getDate() + n); return toDateStr(d); };
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });
function field(props) {
  installDom();
  const onPick = spy();
  const m = mount(DateInput, { onPick, ...props });
  mounted.push(m);
  const input = () => find(m.tree, (el) => el.type === 'input');
  return {
    input, picked: () => onPick.calls.map((c) => c[0]),
    write: (value) => { input().props.onChange({ target: { value } }); m.render(); },
    leave: () => { input().props.onBlur(); m.render(); },
  };
}

test('scrivendo l\'anno si dice solo la data piena, e quello che si scrive resta nel campo', () => {
  const f = field({ value: '2026-12-23' });
  for (const typed of ['0002-12-23', '0020-12-23', '0202-12-23']) {
    f.write(typed);
    assert.equal(f.input().props.value, typed, 'il campo non si riscrive sotto le dita');
  }
  assert.deepEqual(f.picked(), []);
  f.write('2027-12-23');
  assert.deepEqual(f.picked(), ['2027-12-23']);
});

test('lasciato a metà, svuotato o riscritto uguale torna il giorno di prima e non si dice niente', () => {
  const f = field({ value: '2026-12-23' });
  for (const typed of ['', '0020-12-23', '2026-12-23']) {
    f.write(typed);
    f.leave();
    assert.equal(f.input().props.value, '2026-12-23');
  }
  assert.deepEqual(f.picked(), []);
});

test('dove si prenota non si va nel passato, nemmeno da tastiera', () => {
  const f = field({ value: '2026-12-23', min: '2026-12-22' });
  f.write('2026-01-23');
  assert.deepEqual(f.picked(), []);
  assert.equal(f.input().props.min, '2026-12-22', 'il calendario del browser spegne i giorni prima');
  f.write('2026-12-22');
  assert.deepEqual(f.picked(), ['2026-12-22']);
});

test('un filtro si può svuotare, e non va oltre l\'ultimo giorno ammesso', () => {
  const f = field({ value: '2026-12-01', max: '2026-12-22', optional: true });
  for (const typed of ['2026-12-31', '0020-12-22']) f.write(typed);
  assert.deepEqual(f.picked(), []);
  f.write('');
  f.write('2026-12-22');
  assert.deepEqual(f.picked(), ['', '2026-12-22']);
});

const dateField = (tree) => find(tree, (el) => el.type?.name === 'DateInput');

test('«Nuova prenotazione»: il giorno scelto dalla data, mai prima di oggi, toglie l\'orario', () => {
  const props = { date: plus(3), dateLabel: 'ven 25 dic', shiftDate: spy(), setDate: spy(), choose: spy(), req: null, reqOp: null, t: (it) => it };
  const f = dateField(DateBar(props));
  assert.deepEqual([f.props.value, f.props.min], [plus(3), todayStr()]);
  f.props.onPick(plus(28));
  assert.deepEqual(props.setDate.calls, [[plus(28)]]);
  assert.deepEqual(props.choose.calls, [[null, null, false]]);
});

test('cliccando la data si apre il calendario, e un browser che lo rifiuta non rompe niente (09-09)', () => {
  installDom();
  const props = { date: plus(3), dateLabel: 'ven 25 dic', shiftDate: spy(), setDate: spy(), choose: spy(), req: null, reqOp: null, t: (it) => it };
  const f = dateField(DateBar(props));
  const input = mount(f.type, f.props);
  mounted.push(input);
  const click = (showPicker) => input.tree.props.onClick({ currentTarget: { showPicker } });
  const open = spy();
  click(open);
  assert.equal(open.calls.length, 1);
  click(() => { throw new Error('NotAllowedError'); });
  click(undefined);
});

test('«Riprogramma»: gli orari si chiedono per il giorno scelto', async () => {
  installDom();
  const asked = [];
  globalThis.__api = { get: (url, opts) => { asked.push(opts.params.date); return Promise.resolve([]); } };
  const appt = { id: 41, location_id: null, operator_id: 1, start: isoAtMin(plus(3), 600), total_duration_min: 30, client: { full_name: 'Maria Russo' }, items: [{ id: 1, service_id: 3, operator_id: 1 }] };
  const m = mount(RescheduleFlow, { appt, stay: null, t: (it) => it, lang: 'it', fireToast: spy(), busy: false, setBusy: spy(), onBack: spy(), onClose: spy(), onDone: spy() });
  mounted.push(m);
  await flush();
  m.render();
  assert.deepEqual([dateField(m.tree).props.value, dateField(m.tree).props.min], [plus(3), todayStr()]);
  dateField(m.tree).props.onPick(plus(10));
  m.render();
  await flush();
  assert.deepEqual(asked, [plus(3), plus(10)]);
});
