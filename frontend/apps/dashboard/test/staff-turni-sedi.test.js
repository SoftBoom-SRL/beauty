// Turni e orari di apertura per sede (rilievo 11 della verifica generale).
// Anna lunedì-mercoledì al Centro e giovedì-sabato a Mare: il pattern dice
// per ogni giorno anche DOVE lavora, «Turni del team» lo mostra, l'orario di
// un giorno dall'agenda lo sceglie; una sede può avere orari suoi (Mare aperta
// la domenica). Senza più sedi, o senza niente di tutto questo, tutto resta
// com'era: nessuna scelta in più, e le chiamate di sempre.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import {
  dayOverrideBody, dayViewParams, emptyWeek, isMixedDay, mixedDayLabel, patternDay, shiftDayLocked, shiftLocationOptions,
  shiftsFromWeeks, showShiftLocations, weeksFromShifts,
} from '../src/sections/staff/lib.js';
import { hoursTexts, locationHoursPayload, showLocationHours, weekFromTexts } from '../src/sections/impostazioni/locationHours.js';
import { withLocationHours, openingFor } from '../src/sections/agenda/lib/grid.js';
import { findAll, installDom, loadComponent, mount } from './grid-harness.mjs';

const { default: ShiftPattern } = await loadComponent('apps/dashboard/src/sections/staff/ShiftPattern.jsx');
const { cellLook } = await loadComponent('apps/dashboard/src/sections/staff/TeamRoster.jsx');

const t = (it) => it;
const CENTRO = { id: 1, name: 'Centro' };
const MARE = { id: 2, name: 'Mare' };
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

const annaRows = [
  ...[0, 1, 2].map((weekday) => ({ week_index: 0, weekday, start_min: 540, end_min: 1140, break_start_min: null, break_end_min: null, location_id: 1 })),
  ...[3, 4, 5].map((weekday) => ({ week_index: 0, weekday, start_min: 540, end_min: 1140, break_start_min: null, break_end_min: null, location_id: 2 })),
];

test('il pattern porta la sede di ogni giorno avanti e indietro', () => {
  const weeks = weeksFromShifts(annaRows, 1);
  assert.deepEqual(weeks[0].days.map((d) => d.loc), [1, 1, 1, 2, 2, 2, null]);
  assert.deepEqual(shiftsFromWeeks(weeks, t).map((r) => [r.weekday, r.location_id]), [[0, 1], [1, 1], [2, 1], [3, 2], [4, 2], [5, 2]]);
});

test('senza sedi sulle righe: location_id null, come i turni di sempre', () => {
  const legacy = annaRows.map(({ location_id, ...row }) => row);   // la risposta di prima, senza il campo
  const weeks = weeksFromShifts(legacy, 1);
  assert.deepEqual(weeks[0].days.map((d) => d.loc), [null, null, null, null, null, null, null]);
  assert.ok(shiftsFromWeeks(weeks, t).every((r) => r.location_id === null));
  assert.deepEqual(emptyWeek().days[0], { hours: '', brk: '', loc: null });
});

test('la scelta della sede per giorno: solo con più sedi e per chi gira fra le sedi', () => {
  const weeks = weeksFromShifts(annaRows, 1);
  assert.equal(showShiftLocations([CENTRO], null, weeks), false, 'una sede sola: niente scelta');
  assert.equal(showShiftLocations([CENTRO, MARE], null, []), true, '«Tutte le sedi»');
  assert.equal(showShiftLocations([CENTRO, MARE], 1, [emptyWeek()]), false, 'di una sede, senza sedi sui giorni');
  assert.equal(showShiftLocations([CENTRO, MARE], 1, weeks), true, 'resta, per poterla togliere');
  assert.deepEqual(shiftLocationOptions([CENTRO, MARE], null).map((l) => l.id), [1, 2]);
  assert.deepEqual(shiftLocationOptions([CENTRO, MARE], 1).map((l) => l.id), [1]);
  assert.deepEqual(shiftLocationOptions([CENTRO, MARE], 1, 2).map((l) => l.id), [1, 2]);
});

test('una sede chiusa: il suo turno si può togliere, non se ne mettono altri', () => {
  const chiusa = { ...MARE, closed_at: '2026-12-22T10:00:00Z' };
  const weeks = weeksFromShifts(annaRows, 1);
  assert.equal(showShiftLocations([CENTRO, chiusa], null, [emptyWeek()]), false, 'aperta è rimasta solo Centro');
  assert.equal(showShiftLocations([CENTRO, chiusa], null, weeks), true, 'c\'è un giorno a Mare da togliere');
  assert.equal(shiftDayLocked({ loc: MARE.id }, [CENTRO, chiusa]), false);
  assert.deepEqual(shiftLocationOptions([CENTRO, chiusa], null).map((l) => l.id), [1]);
  assert.deepEqual(shiftLocationOptions([CENTRO, chiusa], null, 2).map((l) => l.id), [1, 2]);
});

test('l\'editor dei turni: la colonna «Sede» compare solo quando serve, e scrive la sede del giorno', () => {
  installDom();
  let weeks = weeksFromShifts(annaRows, 1);
  const setWeeks = (w) => { weeks = w; };
  const base = { weeks, setWeeks, onSave: () => {}, saving: false, canEdit: true, t };
  const one = mount(ShiftPattern, { ...base, locations: [CENTRO] });
  mounted.push(one);
  assert.equal(findAll(one.tree, (el) => el.type === 'select').length, 0);
  const two = mount(ShiftPattern, { ...base, locations: [CENTRO, MARE], operatorLocationId: null });
  mounted.push(two);
  const selects = findAll(two.tree, (el) => el.type === 'select');
  assert.equal(selects.length, 7);
  assert.deepEqual(selects.map((s) => s.props.value), [1, 1, 1, 2, 2, 2, '']);
  selects[0].props.onChange({ target: { value: '2' } });
  assert.equal(weeks[0].days[0].loc, 2);
  selects[1].props.onChange({ target: { value: '' } });
  assert.equal(weeks[0].days[1].loc, null);
});

test('chi vede solo il Centro: i giorni di Mare restano come sono, e tornano al server com\'erano', () => {
  installDom();
  let weeks = weeksFromShifts(annaRows, 1);
  const setWeeks = (w) => { weeks = w; };
  assert.equal(shiftDayLocked(weeks[0].days[3], [CENTRO]), true);
  assert.equal(shiftDayLocked(weeks[0].days[0], [CENTRO]), false);
  assert.equal(shiftDayLocked(weeks[0].days[6], [CENTRO]), false, 'riposo, senza sede');
  assert.equal(shiftDayLocked(weeks[0].days[3], [CENTRO, MARE]), false, 'chi vede tutte le sedi');
  const view = mount(ShiftPattern, { weeks, setWeeks, onSave: () => {}, saving: false, canEdit: true, t, locations: [CENTRO] });
  mounted.push(view);
  const hours = findAll(view.tree, (el) => el.type === 'input' && el.props.placeholder === '9–19 o riposo');
  assert.deepEqual(hours.map((el) => !!el.props.disabled), [false, false, false, true, true, true, false]);
  assert.match(JSON.stringify(view.tree), /I giorni in grigio valgono in sedi a cui non hai accesso/);
  hours[0].props.onChange({ target: { value: '10–18' } });
  assert.deepEqual(shiftsFromWeeks(weeks, t).filter((r) => r.location_id === 2), annaRows.filter((r) => r.location_id === 2));
});

/* Un giorno con righe in sedi diverse (Centro la mattina, Mare il pomeriggio,
 * oggi possibile solo via API). L'editor ha una sede per giorno: il lunedì si
 * riduceva al Centro, e il titolare che salvava i turni per cambiare il
 * venerdì spostava in silenzio il pomeriggio a Mare al Centro. */
const row = (weekday, start, end, location_id, brk = null) => ({
  week_index: 0, weekday, start_min: start, end_min: end,
  break_start_min: brk ? brk[0] : null, break_end_min: brk ? brk[1] : null, location_id,
});
const splitRows = [
  row(0, 540, 780, 1), row(0, 840, 1140, 2, [960, 975]),   // lunedì: Centro 9–13, Mare 14–19 con pausa 16–16:15
  row(4, 540, 1140, 2),                                     // venerdì a Mare
];

test('un giorno su due sedi: «più sedi», e salvando torna al server com\'era', () => {
  const weeks = weeksFromShifts(splitRows, 1);
  const monday = weeks[0].days[0];
  assert.equal(isMixedDay(monday), true);
  assert.equal(isMixedDay(weeks[0].days[4]), false);
  assert.equal(monday.loc, null, 'nessuna sede «del giorno» da proporre');
  assert.equal(mixedDayLabel(monday, [CENTRO, MARE], t), '9–13 Centro · 14–19 (pausa 16–16:15) Mare');
  assert.equal(mixedDayLabel(monday, [CENTRO], t), '9–13 Centro · 14–19 (pausa 16–16:15) altra sede');
  // il calendario della scheda lo legge ancora come giorno di lavoro
  assert.equal(patternDay(weeks, '2026-10-19').kind, 'work');
  // salvando (anche dopo aver cambiato il venerdì) il lunedì resta com'era, riga per riga
  weeks[0].days[4] = { ...weeks[0].days[4], hours: '10–18' };
  const saved = shiftsFromWeeks(weeks, t);
  assert.deepEqual(saved.filter((r) => r.weekday === 0), splitRows.filter((r) => r.weekday === 0));
  assert.deepEqual(saved.filter((r) => r.weekday === 4).map((r) => [r.start_min, r.end_min, r.location_id]), [[600, 1080, 2]]);
  // e ricaricato dal server è lo stesso giorno
  assert.deepEqual(weeksFromShifts(saved, 1)[0].days[0], monday);
});

test('turno spezzato nella stessa sede, o senza sedi: modificabile come prima', () => {
  const same = weeksFromShifts([row(0, 540, 780, 1), row(0, 840, 1140, 1)], 1)[0].days[0];
  assert.deepEqual(same, { hours: '9–19', brk: '13–14', loc: 1 });
  const none = weeksFromShifts([row(0, 540, 780, null), row(0, 840, 1140, null)], 1)[0].days[0];
  assert.equal(isMixedDay(none), false);
  // la sede di tutte e una sede: sono due sedi diverse anche queste
  assert.equal(isMixedDay(weeksFromShifts([row(0, 540, 780, null), row(0, 840, 1140, 2)], 1)[0].days[0]), true);
});

test('l\'editor dei turni: il giorno su più sedi si legge, non si cambia, e lo spiega', () => {
  installDom();
  let weeks = weeksFromShifts(splitRows, 1);
  const setWeeks = (w) => { weeks = w; };
  const view = mount(ShiftPattern, { weeks, setWeeks, onSave: () => {}, saving: false, canEdit: true, t, locations: [CENTRO, MARE] });
  mounted.push(view);
  const hours = findAll(view.tree, (el) => el.type === 'input' && el.props.placeholder === '9–19 o riposo');
  assert.equal(hours.length, 6, 'niente campi per il lunedì');
  assert.equal(findAll(view.tree, (el) => el.type === 'select').length, 6);
  const tree = JSON.stringify(view.tree);
  assert.match(tree, /9–13 Centro · 14–19 \(pausa 16–16:15\) Mare/);
  assert.match(tree, /più sedi/);
  assert.match(tree, /I giorni su «più sedi» hanno fasce in sedi diverse/);
  // cambiando il venerdì dall'editor il lunedì non si muove
  hours[3].props.onChange({ target: { value: '10–18' } });
  assert.deepEqual(shiftsFromWeeks(weeks, t).filter((r) => r.weekday === 0), splitRows.filter((r) => r.weekday === 0));
  // senza giorni su più sedi nessuna spiegazione in più
  const plain = mount(ShiftPattern, { weeks: weeksFromShifts(annaRows, 1), setWeeks, onSave: () => {}, saving: false, canEdit: true, t, locations: [CENTRO, MARE] });
  mounted.push(plain);
  assert.doesNotMatch(JSON.stringify(plain.tree), /più sedi/);
});

test('di una sede sola con un giorno su più sedi: la colonna «Sede» resta, e la settimana non si toglie', () => {
  const weeks = weeksFromShifts([row(0, 540, 780, null), row(0, 840, 1140, 1)], 2);
  assert.equal(showShiftLocations([CENTRO, MARE], 1, weeks), true);
  installDom();
  const view = mount(ShiftPattern, { weeks, setWeeks: () => {}, onSave: () => {}, saving: false, canEdit: true, t, locations: [CENTRO, MARE], operatorLocationId: 1 });
  mounted.push(view);
  const removers = findAll(view.tree, (el) => el.type === 'button' && el.props.title === 'Rimuovi settimana');
  assert.equal(removers.length, 1, 'solo la seconda settimana, senza il giorno su più sedi');
});

test('orario del giorno dall\'agenda: la sede della vista nei parametri, la sede scelta nel corpo solo se si sceglie', () => {
  assert.equal(dayViewParams(null), undefined, 'senza sede: la chiamata di sempre');
  assert.deepEqual(dayViewParams(2), { location_id: 2 });
  assert.deepEqual(dayOverrideBody([[600, 900]], '', false, undefined), { windows: [[600, 900]], note: '', force: false });
  assert.deepEqual(dayOverrideBody([], 'corso', true, 2), { windows: [], note: 'corso', force: true, location_id: 2 });
  assert.deepEqual(dayOverrideBody([], '', false, null), { windows: [], note: '', force: false, location_id: null });
});

test('turni del team: con la vista su tutte le sedi la casella dice dove lavora', () => {
  const day = { date: '2026-10-19', opening: [['09:00', '19:00']] };
  const cell = { windows: [['09:00', '19:00']], location_ids: [2], partial_absences: [] };
  const names = (id) => ({ 1: 'Centro', 2: 'Mare' })[id];
  const look = cellLook(cell, day, t, 'it', names);
  assert.deepEqual(look.lines, ['9–19', 'Mare']);
  assert.ok(look.tip.endsWith('· Mare'));
  // senza nomi (una sede, o la vista di una sede) o senza sedi sui turni: com'era
  assert.deepEqual(cellLook(cell, day, t, 'it').lines, ['9–19']);
  assert.deepEqual(cellLook({ ...cell, location_ids: [] }, day, t, 'it', names).lines, ['9–19']);
  assert.deepEqual(cellLook({ windows: [], partial_absences: [], location_ids: [2] }, day, t, 'it', names).lines, ['Riposo']);
});

const WEEK = { 0: [['09:00', '13:00'], ['14:00', '19:00']], 1: [], 2: [], 3: [], 4: [], 5: [], 6: [['10:00', '14:00']] };

test('orari della sede: la scelta c\'è solo con più sedi, o se la sede ne ha già di suoi', () => {
  assert.equal(showLocationHours([CENTRO], { id: 1 }), false);
  assert.equal(showLocationHours([CENTRO], { name: '' }), true, 'la seconda sede, mentre la si crea');
  assert.equal(showLocationHours([CENTRO, MARE], { id: 2 }), true);
  assert.equal(showLocationHours([CENTRO], { id: 1, opening_hours_week: WEEK }), true);
});

test('orari della sede: testo per giorno avanti e indietro, null = come il salone', () => {
  const texts = hoursTexts(WEEK);
  assert.deepEqual(texts, ['9–13, 14–19', '', '', '', '', '', '10–14']);
  assert.deepEqual(weekFromTexts(texts, t), {
    0: [['09:00', '13:00'], ['14:00', '19:00']], 1: [], 2: [], 3: [], 4: [], 5: [], 6: [['10:00', '14:00']],
  });
  assert.deepEqual(weekFromTexts(['9:30-13; 14-19.30', '', '', '', '', '', 'chiuso'], t)[0], [['09:30', '13:00'], ['14:00', '19:30']]);
  assert.equal(locationHoursPayload('salon', texts, t), null);
  assert.deepEqual(locationHoursPayload('own', texts, t)[6], [['10:00', '14:00']]);
  assert.throws(() => weekFromTexts(['19–9', '', '', '', '', '', ''], t), /Orario non valido \(Lun\)/);
  assert.throws(() => weekFromTexts(['9–13, 12–19', '', '', '', '', '', ''], t), /Fasce sovrapposte \(Lun\)/);
});

test('agenda: gli orari della sede della vista, o quelli del salone come prima', () => {
  const settings = { slot_interval_min: 15, opening_hours_week: { 6: [] } };
  assert.equal(withLocationHours(settings, null), settings, 'nessuna sede: lo stesso oggetto');
  assert.equal(withLocationHours(settings, { id: 1, opening_hours_week: null }), settings);
  const mare = withLocationHours(settings, { id: 2, opening_hours_week: WEEK });
  assert.equal(mare.slot_interval_min, 15);
  assert.deepEqual(openingFor(mare, '2026-10-25'), [['10:00', '14:00']], 'domenica a Mare');
  assert.deepEqual(openingFor(settings, '2026-10-25'), [], 'domenica il salone è chiuso');
});
