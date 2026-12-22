// WeekView — 7-day overview from GET /api/agenda/week (per-op sub-columns, lane packing)
// Interactions mirror the day view (DayGrid): drag a block to reschedule/reassign,
// click a block to open its detail, click an empty slot to create a new appointment.
// Una visita con più operatrici è una parte per colonna (lib/week.js, weekParts):
// il corpo di una parte la STACCA (split), la barra scura a sinistra sposta
// tutta la visita, come la spina in vista giorno.
//
// Drag: il contenitore cattura il puntatore (setPointerCapture) così il rilascio
// arriva anche fuori dall'area; il blocco trascinato viene tolto dalla sua corsia e
// ridisegnato dove si trova il puntatore (giorno + operatrice + orario snappato),
// con traccia tratteggiata all'origine, colonna di destinazione evidenziata e badge
// che segue il cursore. Il 409 del server («occupato / fuori turno») non ferma
// niente: la POST si ripete con `force: true`, come nella vista giorno.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ApiError, toastApiError, minutesOfDay, nowMinutes, todayStr } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import ApptHoverCard from './grid/ApptHoverCard.jsx';
import DayMoneyCard from './grid/DayMoneyCard.jsx';
import WeekDayHeader from './grid/WeekDayHeader.jsx';
import HourGutter from './grid/HourGutter.jsx';
import WeekDayColumn from './grid/WeekDayColumn.jsx';
import WeekDragBadge from './grid/WeekDragBadge.jsx';
import {
  PXM, WEEK_HOURS_W, HOVER_CLEAR_WEEK, isoAtMin, gridMarks, weekGridRange, slotStep, openApptIdOf, hoverPlacement, avoidRect,
  GRID_DAY, firstScrollMin, openingFor, fitColumns,
} from './lib.js';
import { dragDy, snapStart, snapTolerance } from './lib/drag.js';
import { withLocationHours } from './lib/grid.js';
import { retryForced } from './lib/retry.js';
import { splitText, weekMovedText } from './lib/toastText.js';
import * as agendaApi from './agendaApi.js';
import {
  weekDays, fixedColumns, trimWeek, weekColOf, weekBestSnap, weekDropChanged, weekMoveBody, weekSplitBody, whereLabel, movingBlocks, weekGhostSpans, hoverShape,
  weekResizeItem, weekResizeDur, weekResizeBody, weekResized,
} from './lib/week.js';

import { useWeekData } from './hooks/useWeekData.js';
import { dayStays, linkedIds, stayMatesLabels } from './lib/stay.js';
import { useGridZoom } from './hooks/useGridZoom.js';
import { useGridWidth } from './hooks/useGridWidth.js';
import { useScrollMemo } from './hooks/useScrollMemo.js';
import { useGridDrag } from './hooks/useGridDrag.js';

/* Larghezze MINIME: i giorni si allargano fino a riempire lo spazio (flex
 * 1 0 in WeekDayHeader e WeekDayColumn). Prima erano fisse, e con quattro
 * operatrici la domenica usciva dallo schermo anche con metà pagina vuota.
 * Sono quelle a larghezza 1: lo zoom di lato (widthZoom) le moltiplica. */
const SUBCOL_W = 44;   // larghezza minima di una sotto-colonna operatrice
const DAY_MIN_W = 112;

/** `dynamicCols`, `verticalText`, `hideOffShift`, `hideClosed`: le
 *  preferenze di visualizzazione (ViewPrefs): sotto-colonne larghe col lavoro
 *  del giorno o tutte uguali, scritte nei blocchi anche per lungo o solo
 *  orizzontali, senza le colonne di chi non è in turno, senza i giorni di
 *  chiusura (trimWeek). */
export default function WeekView({ weekStart, operators, colorOf, itemColor, nowMin = null, onOpenDay, onNewAppt, onOpenAppt, pickMode = false, undoMark, undoAfter, ghost, ghostDate, zoom = 1, onZoom, widthZoom = 1, onWidthZoom, widthApi, hiddenOps = [], dynamicCols = true, verticalText = true, hideOffShift = false, hideClosed = false, onOpenShiftDay = null }) {
  const { t, lang, showRevenue, fireToast, hasScope, settings: salonSettings, live, locationId, modal, location } = useDash();
  // gli orari di apertura della sede della vista (i suoi, o quelli del salone)
  const settings = withLocationHours(salonSettings, location);
  // come in vista giorno: il blocco aperto nel pannello resta cerchiato
  const openApptId = openApptIdOf(modal);
  const canWrite = hasScope('agenda');
  const step = slotStep(settings);   // granularità fasce orarie (Impostazioni)
  const opFirsts = operators.map((o) => o.first_name); // per la disambiguazione omonimie
  const [opTip, setOpTip] = useState(null); // { name, x, y }
  const [pending, setPending] = useState(null);   // { id, dayIdx, ns, nop, fromOp }: la visita resta dove è stata lasciata durante la POST
  const [pendingResize, setPendingResize] = useState(null);   // il ridimensionamento in PUT: il blocco resta com'è stato lasciato
  // Anteprima al passaggio del mouse, come nella vista giorno: in settimana i
  // blocchi sono stretti e il solo `title` del browser arriva tardi e dice poco.
  const [hover, setHover] = useState(null);
  /* Cambiando settimana i blocchi spariscono senza mouseleave: la scheda
   * dell'appuntamento di prima restava incollata sulla settimana nuova. */
  useEffect(() => { setHover(null); }, [weekStart]);
  const scrollRef = useRef(null);
  const headRef = useRef(null);             // intestazione fissa dei giorni
  const onUpRef = useRef(null);             // ultimo onUp (chiusura fresca) per il fallback su window
  /* Apre la nuova prenotazione una volta sola: il doppio clic manda due click
   * più un dblclick, e senza questa guardia il drawer si rimontava tre volte. */
  const lastOpen = useRef({ at: 0, key: '' });

  // la settimana: scheletro al cambio, ricarico silenzioso dopo un gesto o un evento live
  const { days, refetchWeek, refetchWeekRef } = useWeekData({ weekStart, locationId, live, t, fireToast });

  /* I soldi di un giorno al passaggio sulla sua testata (DayMoneyCard): si
   * chiedono la prima volta che servono e si tengono finché la settimana non
   * si ricarica (un gesto, un conto chiuso da un'altra postazione). Solo con
   * gli importi accesi (showRevenue), come la cifra della testata. */
  const [moneyTip, setMoneyTip] = useState(null);   // { date, x, y }
  const [money, setMoney] = useState({});           // date → risposta | 'loading' | 'error'
  const moneyRef = useRef(money);
  moneyRef.current = money;
  const tipRef = useRef(moneyTip);
  tipRef.current = moneyTip;
  const loadMoney = (date) => {
    setMoney((m) => ({ ...m, [date]: 'loading' }));
    agendaApi.getDayMoney(date, locationId)
      .then((res) => setMoney((m) => (m[date] === 'loading' ? { ...m, [date]: res } : m)))
      .catch(() => setMoney((m) => (m[date] === 'loading' ? { ...m, [date]: 'error' } : m)));
  };
  // settimana ricaricata: i conti di prima non valgono più; quello aperto si richiede
  useEffect(() => {
    setMoney({});
    if (tipRef.current) loadMoney(tipRef.current.date);
  }, [days, locationId]); // eslint-disable-line react-hooks/exhaustive-deps
  const openMoney = (date, rect) => {
    if (!showRevenue) return;
    setMoneyTip({ date, x: rect.left + rect.width / 2, y: rect.bottom + 6 });
    if (moneyRef.current[date] && moneyRef.current[date] !== 'error') return;
    loadMoney(date);
  };
  const closeMoney = () => setMoneyTip(null);
  useEffect(() => { setMoneyTip(null); }, [weekStart]);
  // la griglia è disegnata: lo scheletro non ha il contenitore (scrollRef)
  const ready = days !== null;

  const pxm = PXM * (zoom || 1);   // scala scelta da chi guarda (zoom personale)
  /* Le 24 ore, come in vista giorno (GRID_DAY): la griglia stretta sugli
   * orari non scorreva più. La giornata di lavoro della settimana (orari del
   * centro dei sette giorni, appuntamenti e ombra: weekGridRange) dice dove si
   * apre e che cosa riempie lo schermo con «Adatta». I turni in settimana non
   * arrivano: la vista giorno li vede. Si calcola prima degli hook che la
   * leggono (zoom, scroll), anche durante il caricamento. */
  const { start: G0, end: G1 } = GRID_DAY;
  const work = weekGridRange(days, settings?.opening_hours_week, ghost);
  // orari del centro impostati? Senza, niente tratteggio (non si sa quando è chiuso)
  const hoursSet = Object.keys(settings?.opening_hours_week || {}).length > 0;
  const marks = gridMarks(step, G0, G1);   // ora piena / mezz'ora / quarti (solo passo 15)
  const gridH = (G1 - G0) * pxm;

  /* Zoom: stessa scala e stesso gesto della vista giorno (⌘/ctrl + rotella o
   * pinch del trackpad), tenendo fermo il minuto che si stava guardando. Il
   * gesto si aggancia alla griglia quando c'è (`ready`), anche dopo lo
   * scheletro del cambio di settimana. */
  useGridZoom({ scrollRef, zoom, onZoom, g0: G0, bodySelector: '[data-daycol]', ready });
  // lo zoom di lato: larghezza dei giorni e delle sotto-colonne (useGridWidth)
  const { gripProps } = useGridWidth({ scrollRef, width: widthZoom, onWidth: onWidthZoom, gutter: WEEK_HOURS_W, ready });

  /* Il trascinamento: Esc lo annulla e, qui, anche pointerup e pointercancel su
   * window: se la cattura non è supportata o il rilascio avviene fuori
   * dall'area, il drag non resta mai "appeso" (onUpRef = l'ultimo onUp).
   * Vicino ai bordi la griglia scorre da sola, anche di lato verso gli altri
   * giorni (followEdge); dopo un rilascio l'anteprima tace (hoverOk). */
  const {
    drag, justDragged, force, otherPointer, endDrag, onCancel, markDropped, pickUp, tapped, startGesture, followEdge, hoverOk, pointerMoved,
  } = useGridDrag({ windowUpRef: onUpRef, scrollRef, headRef, gutter: WEEK_HOURS_W, ready });

  /* Cambiando settimana la griglia passa dallo scheletro e tornava in cima:
   * l'ombra dell'appuntamento aperto finiva fuori schermo. Il minuto in cima si
   * ricorda e si ritrova (anche se la fascia cambia); l'ombra, se resta fuori
   * vista, si porta in vista. */
  const rememberScroll = useScrollMemo({ scrollRef, headRef, g0: G0, pxm, ghost, dayKey: ghostDate, ready, initialMin: firstScrollMin(work, nowMin) });
  /* Aprendo la settimana in corso si vede oggi. Con tante operatrici la
   * settimana è più larga dello schermo e si apriva sempre dal lunedì: il
   * venerdì bisognava andarlo a cercare scorrendo di lato. Oggi va a
   * sinistra, subito dopo la colonna delle ore; i giorni passati restano a un
   * colpo di rotella. Solo se oggi non si vede già tutto. Con un
   * appuntamento aperto nel pannello vince il giorno della sua ombra
   * (`ghostDate`): è lì che si sta cercando dove spostarlo. */
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!ready || !el?.querySelector) return;
    const want = ghost && (days || []).some((d) => d.date === ghostDate) ? ghostDate : todayStr();
    const idx = (days || []).findIndex((d) => d.date === want);
    const col = idx >= 0 ? el.querySelector(`[data-daycol="${idx}"]`) : null;
    if (!col) return;
    const from = col.offsetLeft - WEEK_HOURS_W, to = col.offsetLeft + col.offsetWidth;
    if (from < el.scrollLeft || to > el.scrollLeft + el.clientWidth) el.scrollLeft = Math.max(0, from);
  }, [ready, weekStart, ghost?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  function onGridScroll() {
    rememberScroll();
    onDragScroll();
  }
  const today = todayStr();
  // L'ora arriva dal contenitore, che la aggiorna ogni 30 secondi: ricalcolarla
  // qui la legava al momento del render, e bastava che nient'altro cambiasse
  // perché la riga rossa restasse dov'era.
  const nowMinLive = nowMin != null ? nowMin : nowMinutes();

  if (days === null) {
    if (widthApi) widthApi.current = null;
    return (
      <div style={{ flex: 1, overflow: 'hidden', padding: '16px 26px', display: 'flex', gap: 8 }}>
        {[...Array(7)].map((_, i) => <div key={i} className="skel" style={{ flex: 1, height: 480, borderRadius: 12 }} />)}
      </div>
    );
  }

  // i giorni da disegnare: sotto-colonne di TUTTE le operatrici della sede, e
  // l'appuntamento in POST già dove è stato lasciato (vedi weekDays)
  // (le operatrici spente nel filtro «Team» non hanno sotto-colonna: `hiddenOps`)
  const shown = weekDays(days, pending, operators, locationId, t('Non più in team', 'No longer on the team'), hiddenOps);
  // l'ombra dell'appuntamento aperto, servizio per servizio (weekGhostSpans):
  // le sue operatrici tengono la colonna anche a riposo
  const ghostSpans = weekGhostSpans(ghost);
  const ghostOps = [...new Set(ghostSpans.map((g) => g.opId))];
  /* Chi non è in turno e i giorni di chiusura, nascosti se lo si è scelto
   * (trimWeek). I giorni nascosti restano in `dayData` con `hidden`: gli
   * indici (trascinamento, data-daycol, nome del giorno) restano quelli dei
   * sette giorni, e semplicemente non si disegnano. */
  const dayData = trimWeek(dynamicCols ? shown : fixedColumns(shown), {
    hideResting: hideOffShift, hideClosed,
    closedByHours: (date) => hoursSet && !openingFor(settings, date).length,
    keep: (date) => (ghost && date === ghostDate ? ghostOps : []),
  });
  /* Il ridimensionamento in corso (o in attesa della risposta): il blocco
   * segue il bordo, le parti dopo della stessa visita slittano (weekResized). */
  const rz = drag.current?.mode === 'resize' ? drag.current : pendingResize;
  if (rz && dayData[rz.dayIdx]) dayData[rz.dayIdx] = { ...dayData[rz.dayIdx], list: weekResized(dayData[rz.dayIdx].list, rz) };
  const visibleDays = dayData.filter((d) => !d.hidden);
  const lastVisible = dayData.reduce((last, d, i) => (d.hidden ? last : i), -1);
  // larghezza minima di un giorno a larghezza 1, e con lo zoom di lato
  const dayBase = (d) => Math.max(DAY_MIN_W, d.dayOps.length * SUBCOL_W);
  const dayWidth = (d) => dayBase(d) * (widthZoom || 1);
  /* «Tutte in vista»: i giorni disegnati nello schermo, senza scorrere di
   * lato (sul giorno più largo, così ci stanno tutti). */
  function fitWidth() {
    const el = scrollRef.current;
    if (el && onWidthZoom) onWidthZoom(fitColumns((el.clientWidth || 0) - WEEK_HOURS_W, visibleDays.length, Math.max(...visibleDays.map(dayBase))));
  }
  if (widthApi) widthApi.current = { fit: fitWidth };

  /* ---- drag & drop: which day column + operator sub-column is under clientX ---- */
  function targetFromX(clientX) {
    const root = scrollRef.current;
    if (!root) return { dayIdx: null, opId: null };
    let dayEl = null, dayIdx = null, opId = null;
    root.querySelectorAll('[data-daycol]').forEach((el) => {
      const r = el.getBoundingClientRect();
      if (clientX >= r.left && clientX < r.right) { dayEl = el; dayIdx = Number(el.dataset.daycol); }
    });
    // le sotto-colonne si cercano SOLO nel giorno trovato (un giorno vuoto non ne ha)
    if (dayEl) {
      dayEl.querySelectorAll('[data-subcol]').forEach((el) => {
        const r = el.getBoundingClientRect();
        if (clientX >= r.left && clientX < r.right) opId = Number(el.dataset.op);
      });
    }
    return { dayIdx, opId };
  }

  /* `appt` è il blocco premuto: la visita, o una sua parte (`parts` > 1).
   * `whole`: premuto sulla barra della visita, che sposta tutte le parti. */
  function onBlockDown(e, appt, dayIdx, { whole = false } = {}) {
    if (e.button !== undefined && e.button !== 0) return;   // solo tasto sinistro
    e.preventDefault();                                     // niente selezione testo (il pointerup arriva comunque)
    beginDrag(e, appt, {
      id: appt.id, key: appt.key ?? appt.id, obj: appt,
      isPart: (appt.parts || 1) > 1, whole, apptStart: minutesOfDay(appt.start),
      // la colonna da cui parte, quella in cui è disegnato (weekColOf): con la
      // principale spenta nel filtro, trascinarlo nella stessa colonna non
      // deve passare i servizi della principale a un'altra
      orig: appt.startMin, origOp: weekColOf(appt), origDayIdx: dayIdx,
      ns: appt.startMin, nop: weekColOf(appt), dayIdx, hoverOp: null, moved: false,
    });
  }
  /* Il gesto comincia: subito col mouse, dopo una pressione lunga col dito
   * (pickUp), e lì il blocco si alza dov'è. Un secondo dito sul tablet non
   * ruba il trascinamento in corso. */
  function beginDrag(e, appt, d) {
    pickUp(e, (held) => {
      startGesture();
      setHover(null);                                       // la scheda di anteprima si chiude appena si preme
      drag.current = {
        ...d, pointerId: e.pointerId, startX: e.clientX, startY: e.clientY, cx: e.clientX, cy: e.clientY,
        startScroll: scrollRef.current?.scrollTop || 0,
      };
      // il contenitore riceve TUTTI gli eventi fino al rilascio, anche fuori dall'area o sopra altri blocchi
      try { scrollRef.current?.setPointerCapture?.(e.pointerId); } catch { /* non supportato */ }
      if (!held || !canWrite) return;
      drag.current.moved = true;
      if (d.mode !== 'resize') document.body.classList.add('dk-dragging');
      force((x) => x + 1);
    }, () => openDetail(appt));
  }

  /* Bordo inferiore di un blocco: la durata del suo servizio, come in vista
   * giorno. Il gesto è lo stesso trascinamento (pointer catturato, Esc,
   * rotella), con `mode: 'resize'`. */
  function onResizeDown(e, a, dayIdx) {
    if (!canWrite) return;
    if (e.button !== undefined && e.button !== 0) return;
    const item = weekResizeItem(a);
    if (!item) return;
    e.preventDefault();
    e.stopPropagation();   // il blocco sotto non deve cominciare uno spostamento
    beginDrag(e, a, {
      mode: 'resize', id: a.id, key: a.key ?? a.id, obj: a, itemId: item.id,
      origDur: item.duration_min, ndur: item.duration_min, origEnd: a.endMin, soak: a.soakMin || 0,
      dayIdx, origDayIdx: dayIdx, moved: false,
    });
  }

  // aggancio al vicino, come in vista giorno (weekBestSnap)
  const snapTol = snapTolerance(step);

  function onMove(e) {
    const d = drag.current;
    if (!d) { pointerMoved(e); return; }
    if (!canWrite || otherPointer(e)) return;
    d.cx = e.clientX; d.cy = e.clientY;
    track(d);
    // la durata si allunga solo in verticale
    if (d.moved) followEdge(d.cx, d.cy, { x: d.mode !== 'resize' });
  }
  // La rotella durante il trascinamento sposta l'orario sotto il puntatore:
  // i minuti tengono conto anche dello scorrimento (come in vista giorno).
  function onDragScroll() {
    const d = drag.current;
    if (d && canWrite) track(d);
  }
  function track(d) {
    const dy = dragDy(d, scrollRef.current?.scrollTop || 0);
    if (d.mode === 'resize') {
      d.ndur = weekResizeDur(d, dy, pxm);
      d.moved = d.moved || Math.abs(dy) > 2;
      force((x) => x + 1);
      return;
    }
    const dx = d.cx - d.startX;
    const { dayIdx, opId } = targetFromX(d.cx);
    const rawMin = d.orig + dy / pxm;
    const near = weekBestSnap(rawMin, dayData[dayIdx == null ? d.origDayIdx : dayIdx], opId == null ? d.origOp : opId, d, snapTol);
    // tutto l'appuntamento entro la mezzanotte (vedi snapStart)
    const { ns, snap } = snapStart(rawMin, step, near, G0, G1, { tail: d.obj.endMin - d.obj.startMin });
    d.snap = snap;
    d.ns = ns;
    d.dayIdx = dayIdx == null ? d.origDayIdx : dayIdx;
    d.hoverOp = opId;
    // anche una visita con più servizi passa di mano: cambiano operatrice i
    // servizi della colonna di partenza (from_operator_id), come in vista giorno
    d.nop = opId == null ? d.origOp : opId;
    const wasMoved = d.moved;
    d.moved = d.moved || Math.abs(dy) > 4 || Math.abs(dx) > 4;
    if (d.moved && !wasMoved) { document.body.classList.add('dk-dragging'); setHover(null); }
    force((x) => x + 1);
  }

  function onUp(e) {
    if (tapped(e)) return;
    if (otherPointer(e)) return;   // si solleva un altro dito: il trascinamento continua
    const d = endDrag();
    if (!d) return;
    if (d.mode === 'resize') {
      if (d.moved) markDropped();
      if (d.moved && d.ndur !== d.origDur && canWrite) commitResize(d);
      return;
    }
    if (!d.moved) { openDetail(d.obj); return; }   // click semplice → dettaglio; il drag no
    markDropped();   // il click nativo che segue non apre niente
    if (weekDropChanged(d) && canWrite) {
      if (d.isPart && !d.whole) commitSplit(d);
      else commitMove(d);
    }
  }
  onUpRef.current = onUp;

  /* Uno spostamento su un orario occupato o fuori turno NON si ferma a chiedere
   * conferma: chi usa l'agenda tutti i giorni sa quando sta incastrando una
   * cliente. Si sposta e basta, con «Annulla» nell'avviso per rimettere tutto
   * dov'era. Che sia stato «forzato» non si scrive da nessuna parte: al banco
   * lo sanno già, ed era l'ennesimo allarme per una giornata normale. Stessa
   * regola della vista giorno. */
  async function commitMove(d, opts = {}) {
    const day = dayData[d.dayIdx];
    if (!day) return;
    const body = weekMoveBody(day, d, opts.force);
    const mark = undoMark();   // voce più recente di «torna indietro» prima del gesto
    // la visita intera, al suo inizio nuovo (spostando una parte scala di altrettanto)
    const startMin = d.isPart ? d.apptStart + (d.ns - d.orig) : d.ns;
    setPending({ id: d.id, dayIdx: d.dayIdx, ns: startMin, nop: d.nop, fromOp: d.origOp });
    try {
      await agendaApi.moveAppointment(d.id, body);
      fireToast({
        msg: weekMovedText(t, whereLabel(dayData, operators, d.dayIdx, d.nop, d.ns, t)),
        icon: 'calendar',
        undo: t('Annulla', 'Undo'),
        // «Torna indietro» del server, lo stesso del tasto in barra, per la
        // voce scritta da QUESTO gesto (vedi undoAfter nella sezione): rimette
        // l'appuntamento dov'era e, se il messaggio alla cliente non è ancora
        // partito, lo ferma. Poi ricarica la settimana.
        undoFn: undoAfter(mark, () => refetchWeekRef.current()),
      });
      await refetchWeek();
    } catch (err) {
      if (retryForced(err, opts.force, canWrite)) {
        await commitMove(d, { ...opts, force: true });
        return;
      }
      setPending(null);        // il blocco torna al suo posto
      await refetchWeek();
      toastApiError(err, fireToast, t);
    } finally {
      setPending(null);
    }
  }

  /* Stacco di una parte (i servizi di una collega dentro una visita): diventa
   * un appuntamento a sé dove è stata lasciata, come le forbici in vista
   * giorno. Uno slot occupato non ferma nessuno: si prova prima senza forzare,
   * poi si forza. Niente ritocco ottimistico: si ricarica la settimana. */
  async function commitSplit(d, opts = {}) {
    const day = dayData[d.dayIdx];
    if (!day) return;
    const body = weekSplitBody(day, d, opts.force);
    if (!body) { commitMove({ ...d, whole: true }); return; }
    const mark = undoMark();
    const names = (d.obj.items || []).filter((it) => it.service_name).map((it) => it.service_name).join(' + ');
    try {
      await agendaApi.splitAppointment(d.id, body);
      fireToast({
        msg: splitText(t, names || t('Servizio', 'Service'), { otherDay: d.dayIdx !== d.origDayIdx, date: day.date, startMin: d.ns }),
        icon: 'scissors',
        undo: t('Annulla', 'Undo'),
        undoFn: undoAfter(mark, () => refetchWeekRef.current()),
      });
      await refetchWeek();
    } catch (err) {
      if (retryForced(err, opts.force, canWrite)) {
        await commitSplit(d, { ...opts, force: true });
        return;
      }
      await refetchWeek();
      toastApiError(err, fireToast, t);
    }
  }

  /* La durata nuova del servizio: si scrive tutta la lista dei servizi
   * della visita, come in vista giorno (resizeItem). Allungare sopra una
   * collega o oltre il turno si fa e basta (si riprova forzando); se la
   * visita è cambiata altrove (412) non si forza: si ricarica e lo si dice. */
  async function commitResize(d, opts = {}) {
    const body = weekResizeBody(d.obj, d.itemId, d.ndur, opts.force);
    if (!body) return;
    setPendingResize(d);
    try {
      await agendaApi.updateAppointment(d.id, body);
      fireToast({ msg: t('Durata aggiornata', 'Duration updated'), icon: 'check' });
      await refetchWeek();
    } catch (err) {
      if (err instanceof ApiError && err.status === 412) {
        fireToast({ msg: t('L\'appuntamento è cambiato nel frattempo: settimana ricaricata, riprova', 'The appointment changed in the meantime: week reloaded, try again'), icon: 'alert' });
        await refetchWeek();
        return;
      }
      if (retryForced(err, opts.force, canWrite)) {
        await commitResize(d, { ...opts, force: true });
        return;
      }
      setPendingResize(null);
      await refetchWeek();
      toastApiError(err, fireToast, t);
    } finally {
      setPendingResize(null);
    }
  }

  async function openDetail(appt) {
    // Con la prenotazione aperta il dettaglio non si apre (la sostituirebbe):
    // lo dice la sezione, senza nemmeno caricarlo.
    if (pickMode) { onOpenAppt(appt); return; }
    try {
      const full = await agendaApi.getAppointment(appt.id);
      // Il pannello lo apre la sezione, che gli passa anche il ricarico della
      // settimana. Il ricarico passa dalla ref: quello catturato all'apertura
      // rileggeva la settimana di allora anche dopo averne sfogliata un'altra.
      onOpenAppt(full, () => refetchWeekRef.current());
    } catch (err) { toastApiError(err, fireToast, t); }
  }

  const openAt = (dayIso, minutes, opId) => {
    const key = `${dayIso}|${minutes}|${opId || ''}`;
    const now = Date.now();
    if (lastOpen.current.key === key && now - lastOpen.current.at < 700) return;
    lastOpen.current = { at: now, key };
    onNewAppt && onNewAppt({ operatorId: opId || undefined, start: isoAtMin(dayIso, minutes), date: dayIso });
  };
  /* La fascia sotto il puntatore, come in vista giorno (onColumnClick di
   * DayGrid). Arrotondava: con fasce da 30 minuti un clic alle 10:50 apriva la
   * prenotazione alle 11:00 in settimana e alle 10:30 in giorno (bug sospetti
   * del 24/09, n. 50). */
  const minutesFrom = (clientY, el) => {
    const rect = el.getBoundingClientRect();
    const raw = G0 + (clientY - rect.top) / pxm;
    return Math.max(G0, Math.min(G1 - step, Math.floor(raw / step) * step));
  };

  function onEmptyClick(e, opId, date) {
    if (e.target !== e.currentTarget) return;   // only the empty sub-column background, not a block
    if (justDragged.current || drag.current || !canWrite) return;
    openAt(date, minutesFrom(e.clientY, e.currentTarget), opId);
  }

  /* Clic (e doppio clic) sulla colonna del GIORNO, non su una sotto-colonna.
   * Un giorno senza appuntamenti non ha nessuna sotto-colonna — le si disegna
   * solo per le operatrici che lavorano quel giorno — quindi non c'era proprio
   * niente da cliccare: il doppio clic su un giorno libero non apriva nulla, ed
   * era il gesto più naturale per prenotare. L'operatrice, se il punto cade in
   * una sotto-colonna, la si ricava dalla x; altrimenti la sceglie il drawer. */
  function onDayAreaClick(e, dayIso) {
    if (justDragged.current || drag.current || !canWrite) return;
    if (e.target.closest('[data-appt]')) return;   // sopra un appuntamento: quello si apre col clic
    openAt(dayIso, minutesFrom(e.clientY, e.currentTarget), targetFromX(e.clientX).opId);
  }

  const dg = drag.current;
  // il ridimensionamento non è uno spostamento: niente copia né badge
  const dragging = !!(dg && dg.moved && dg.mode !== 'resize');
  // i blocchi in trascinamento, già nel giorno/operatrice/orario di arrivo:
  // quello premuto, o tutta la visita se la si prende per la barra
  const movingObjs = dragging ? movingBlocks(dg, dayData) : [];

  /* La permanenza (lib/stay.js), giorno per giorno: gli appuntamenti della
   * stessa cliente uno dopo l'altro portano il segno del collegamento, si
   * evidenziano insieme a quello aperto o indicato, e l'anteprima dice
   * «Insieme a…». */
  const weekVisits = dayData.flatMap((d) => d.visits || d.list);
  const stays = new Map();
  dayData.forEach((d) => dayStays(d.visits || d.list).forEach((v, id) => stays.set(id, v)));
  const opNameOf = (id) => operators.find((o) => o.id === id)?.first_name || '';
  // con l'appuntamento indicato si evidenziano anche le sue altre parti
  const linked = linkedIds(stays, openApptId, hover?.a?.id);
  if (hover?.a?.parts > 1) linked.add(hover.a.id);

  /* Anteprima al passaggio del mouse, con la scheda della vista giorno
   * (hoverShape), fuori dal riquadro degli appuntamenti collegati: le altre
   * parti della visita e la permanenza, che l'agenda evidenzia proprio
   * mentre la scheda è aperta (avoidRect). */
  const openHover = (a, el) => {
    if (!hoverOk()) return;
    const shaped = { ...hoverShape(a), stay_mates: stayMatesLabels(stays, weekVisits, a.id, opNameOf) };
    const avoid = avoidRect(scrollRef.current, linkedIds(stays, a.id).add(a.id));
    setHover({ a: shaped, ...hoverPlacement(el.getBoundingClientRect(), window, HOVER_CLEAR_WEEK, avoid) });
  };
  const closeHover = () => setHover(null);

  return (
    <div
      ref={scrollRef}
      className="scroll"
      style={{ flex: 1, overflow: 'auto', position: 'relative' }}
      onPointerMove={onMove}
      onPointerUp={onUp}
      onPointerCancel={onCancel}
      onScroll={onGridScroll}
    >
      {/* sticky header: day + per-operator sub-columns */}
      <div ref={headRef} style={{ display: 'flex', position: 'sticky', top: 0, zIndex: 9, background: 'var(--paper)', borderBottom: '1px solid var(--hair)', width: 'max-content', minWidth: '100%' }}>
        <div style={{ width: WEEK_HOURS_W, flexShrink: 0, position: 'sticky', left: 0, background: 'var(--paper)', zIndex: 10 }} />
        {dayData.map((d, i) => (d.hidden ? null : (
          <WeekDayHeader
            key={i} day={d} index={i} width={dayWidth(d)} last={i === lastVisible}
            grip={onWidthZoom ? gripProps(dayData.slice(0, i + 1).reduce((s, x) => s + (x.hidden ? 0 : dayBase(x)), 0), 0, fitWidth) : null} isToday={d.date === today} isTargetDay={dragging && dg.dayIdx === i}
            showRevenue={showRevenue} t={t} lang={lang} onOpenDay={onOpenDay} colorOf={colorOf} opFirsts={opFirsts} setOpTip={setOpTip}
            onMoney={showRevenue ? openMoney : null} onMoneyLeave={closeMoney} onOpenOpDay={onOpenShiftDay}
          />
        )))}
      </div>
      {/* grid — `data-g0` e `data-work-*`: da dove parte la griglia e la
          giornata di lavoro, per «Adatta» (useAgendaZoom). zIndex 0: sotto
          l'intestazione fissa, anche la copia trascinata (vedi DayGrid) */}
      <div data-g0={G0} data-work-start={work.start} data-work-end={work.end} style={{ display: 'flex', height: gridH, position: 'relative', zIndex: 0, width: 'max-content', minWidth: '100%' }}>
        {/* colonna delle ore: etichette in grassetto centrate sulla riga, ":30" in piccolo, tacca allineata */}
        <HourGutter g0={G0} g1={G1} pxm={pxm} variant="week" step={step} />
        {dayData.map((d, i) => {
          if (d.hidden) return null;
          const isToday = d.date === today;
          const dayW = dayWidth(d);
          const isTargetDay = dragging && dg.dayIdx === i;
          return (
            <WeekDayColumn
              key={i} day={d} index={i} width={dayW} isToday={isToday} isTargetDay={isTargetDay}
              dragging={dragging} dg={dg} movingObjs={movingObjs} marks={marks} g0={G0} g1={G1} pxm={pxm} nowMin={isToday ? nowMinLive : null}
              opening={hoursSet ? openingFor(settings, d.date) : null}
              ghost={ghost} ghostDate={ghostDate} ghostSpans={ghostSpans} openApptId={openApptId} canWrite={canWrite} t={t}
              colorOf={colorOf} itemColor={itemColor} stays={stays} linked={linked} verticalText={verticalText}
              onDayAreaClick={onDayAreaClick} onEmptyClick={onEmptyClick} onBlockDown={onBlockDown} onResizeDown={onResizeDown} onHover={openHover} onLeave={closeHover}
            />
          );
        })}
      </div>
      {hover && <ApptHoverCard hover={hover} t={t} lang={lang} operators={operators} colorOf={colorOf} hints="week" />}
      {moneyTip && !dragging && <DayMoneyCard tip={moneyTip} money={money[moneyTip.date]} t={t} lang={lang} />}
      {opTip && <div style={{ position: 'fixed', top: opTip.y, left: opTip.x, transform: 'translateX(-50%)', zIndex: 90, background: 'var(--ink)', color: '#fff', fontSize: 12.5, fontWeight: 600, padding: '6px 11px', borderRadius: 8, whiteSpace: 'nowrap', pointerEvents: 'none', boxShadow: 'var(--sh-pop)' }}>{opTip.name}</div>}
      {/* badge che segue il cursore: giorno + operatrice + orario di arrivo */}
      {dragging && <WeekDragBadge dg={dg} dayData={dayData} operators={operators} movingObjs={movingObjs} t={t} />}
    </div>
  );
}
