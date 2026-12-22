// lib.js — la facciata degli aiuti dell'agenda (griglie, appuntamenti, slot,
// lista d'attesa, anteprime). Il codice vive in lib/*.js, un modulo per
// argomento, e nei file accanto (constants.js, lanes.js); qui si riesporta
// tutto con i nomi di sempre: componenti e test importano da questo file, e
// spostare una funzione fra i moduli non tocca chi la usa.
// Solo logica pura: i moduli di lib/ non importano api (il sostituto di
// '@youty/shared' dei test non ce l'ha) né React.

export {
  DK_START, DK_END, PXM, OP_COLUMN_TINT, ZOOM_STEPS, ZOOM_MIN, ZOOM_MAX, WHEEL_ZOOM_FACTOR, WIDTH_STEPS, WIDTH_MIN, WIDTH_MAX, COLW, DAY_HOURS_W, WEEK_HOURS_W,
  WEEK_TODAY_BG, WEEK_DAY_BORDER,
  NOW_LINE_COLOR, TONE_BORDER, LAST_START_MIN, AFTERNOON_MIN, BREAK_PRESETS, BREAK_DEFAULT_MIN, HOVER_CLEAR_DAY, HOVER_CLEAR_WEEK,
  HOLD_MS, HOLD_SLOP, GRAB_CSS, MODAL_SWAP_MS, LIVE_DEBOUNCE_DAY_MS, LIVE_DEBOUNCE_MONTH_MS, AGENDA_LIVE_RE,
} from './constants.js';

export {
  aStartMin, aDur, aEndMin, svcLabel, firstName, hasNote, lastName, opDisplay, initialsOf, fmtMoney,
  itemBlocks, apptRevenue,
} from './lib/appt.js';

export {
  MONTHS_IT, MONTHS_EN, DOW_IT, DOW_EN, dowIndex, dayLabel, dayTimeLabel, hmToMin, mondayOf, addMonths, plausibleDate,
  shiftAnchor, weekDaysOf, periodLabel, isTodayInWeek,
} from './lib/calendar.js';

export {
  clampZoom, zoomStep, clampWidth, widthStep, fitColumns, slotStep, openApptIdOf, hoverPlacement, avoidRect, HOVER_CARD_W, weekLayout, GRID_LINE_STYLE, GRID_DAY, gridRange, dayGridRange,
  weekGridRange, firstScrollMin, openingFor, gridMarks, visibleMarks, closedIntervals, resizeGripPx,
} from './lib/grid.js';

export { moveIsNoop, ghostBlockAt, moveHereTarget, explainSlot, clashOf, awayAt, awayPlace, awayLabel } from './lib/slots.js';

export { prefLabel, apptOperatorIds, wlMatches, wlRank, wlDaysWaiting, wlWhatsAppMsg } from './lib/waitlist.js';

export { noShowSteps, lateCancel, cancelSteps } from './lib/flowSteps.js';

export { weekDayOps } from './lib/week.js';

export {
  isBlacklisted, clientBlacklisted, isNewClient, clientNoteOf, noteTitle, operatorMark, operatorMarkMeta, groupOperatorMark, historyRows,
} from './lib/marks.js';

export { workingOperatorIds, visibleDayRows, restingIds, hiddenIdsOf, parseHiddenIds, locationOperators, worksElsewhere, teamFor, rowsForTeam } from './lib/team.js';

export { wantsLightText, inkOn, opColumnTint, isDone, blockLook } from './lib/colors.js';

// Aggiuntivi (nail art durante la manicure): voci senza tempo, etichetta del
// servizio a cui si appoggiano (vedi lib/addons.js).
export {
  isAddonItem, isAddonService, isAddonRow, addsTime, addonMinutes, timedItems, addonGroups, insertAddonRow, removeRowWithAddons,
  setRowOperator, prevTimedIndex, nextTimedIndex, bookingRows, addonsForService,
} from './lib/addons.js';

/** "YYYY-MM-DD" + minuti → ISO8601 dell'istante, nel fuso del SALONE.
 *  Riesportato da @youty/shared: costruirlo con lo scarto del dispositivo
 *  faceva creare appuntamenti spostati di ore da una postazione su un altro
 *  fuso — si sceglievano le 10:00 e ne arrivavano al server altre. */
export { isoAtMin } from '@youty/shared';

// Geometria delle corsie e delle spine: sta in lanes.js, senza import, per
// poterla provare da sola (vedi apps/dashboard/test/lanes.test.js).
export { laneLayout, laneCss, visitSpines, COL_GUTTER } from './lanes.js';
