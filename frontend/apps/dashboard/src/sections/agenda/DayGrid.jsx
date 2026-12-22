// DayGrid — la giornata, una colonna per operatrice, sulle 24 ore (GRID_DAY):
// fuori turno tratteggiato, apertura sulla giornata di lavoro (dayGridRange,
// firstScrollMin).
// Ogni SERVIZIO di una visita è un blocco a sé, nella colonna della sua operatrice,
// all'orario concatenato dallo start della visita, colorato per categoria di servizio.
// Drag di un blocco = sposta QUEL servizio, da solo: un'operatrice in ritardo
// passa un trattamento alla collega senza altri passaggi. Per muovere tutta la
// visita insieme si trascina la spina scura sul bordo sinistro, che è lì a
// mostrare quali blocchi sono la stessa visita. Trascinando il bordo inferiore
// si modifica la durata di QUEL servizio. Le pause restano blocchi
// spostabili/ridimensionabili.
//
// Feedback durante il drag: traccia tratteggiata dell'origine, colonna di
// destinazione evidenziata, badge con orario di arrivo. Niente indicatore al
// passaggio del mouse: chi lavora in salone conosce i propri orari, e la
// striscia sotto il cursore era solo rumore su una griglia già piena.
import { useEffect, useRef, useState } from 'react';
import { useDash } from '../../ctx.jsx';
import {
  PXM, COLW, DAY_HOURS_W, aStartMin, firstName, itemBlocks, explainSlot, gridMarks,
  ghostBlockAt, dayGridRange, openingFor, slotStep, openApptIdOf, GRID_DAY, firstScrollMin, fitColumns, opColumnTint, avoidRect,
  worksElsewhere,
} from './lib.js';
import {
  dayDragContext, opFirstName, visitVerdict, validateDrag, bestSnap, snapStart, dragReach, resizeStep, dragDy, dropIntent,
  itemPosition, pausePosition, verdictTone,
} from './lib/drag.js';
import { withLocationHours } from './lib/grid.js';
import { useGridZoom } from './hooks/useGridZoom.js';
import { useGridWidth } from './hooks/useGridWidth.js';
import { useScrollMemo } from './hooks/useScrollMemo.js';
import { useGridDrag } from './hooks/useGridDrag.js';
import OperatorHeaderCell from './grid/OperatorHeaderCell.jsx';
import HourGutter from './grid/HourGutter.jsx';
import GridLines from './grid/GridLines.jsx';
import NowLine from './grid/NowLine.jsx';
import AwayBlocks from './grid/AwayBlocks.jsx';
import ClosedHours from './grid/ClosedHours.jsx';
import GhostBlocks from './grid/GhostBlocks.jsx';
import VisitBlocks from './grid/VisitBlocks.jsx';
import { dayStays, linkedIds, stayMatesLabels } from './lib/stay.js';
import { offLabel } from './lib/week.js';
import PauseBlock from './grid/PauseBlock.jsx';
import DayDragBadge from './grid/DayDragBadge.jsx';

export default function DayGrid({
  rows, allRows, date, nowMin, colorOf, itemColor, pending, canWrite, showRevenue,
  picker, setPicker, setOpColor, opPalette, pickMode, ghost, zoom = 1, onZoom, widthZoom = 1, onWidthZoom, widthApi, scrollMemo,
  onHover, onLeave, onOpenAppt, onSlotMenu, onInvalidDrop, onDropOnDate, onDragChange, onSplitItem,
  onMoveAppt, onResizeItem, onMovePause, onResizePause, onDeletePause, onOpenShiftDay = null,
}) {
  const { t, lang, settings, modal, operators: allOperators, services: allServices, location, locationId } = useDash();
  const hours = withLocationHours(settings, location);   // gli orari della sede della vista
  /* Appuntamento aperto nel pannello di dettaglio: il suo blocco resta cerchiato
   * in agenda, così si vede sempre su cosa si sta intervenendo. */
  const openApptId = openApptIdOf(modal);
  const step = slotStep(settings);   // granularità fasce orarie (Impostazioni)
  const scrollRef = useRef(null);
  const headRef = useRef(null);                      // intestazione fissa delle operatrici
  const onUpRef = useRef(null);                      // ultimo onUp (chiusura fresca) per il rilascio su window

  // px per minuto alla scala scelta da chi guarda (zoom personale)
  const pxm = PXM * (zoom || 1);
  /* La griglia copre le 24 ore (vedi GRID_DAY in lib/grid.js): stretta sulla
   * giornata di lavoro ci stava tutta nello schermo e non scorreva più, e
   * prima delle 9 o dopo le 19 non si cliccava né si trascinava niente. La
   * giornata di lavoro (orari del centro, turni, appuntamenti, pause e
   * l'ombra dell'appuntamento aperto: dayGridRange) dice dove si apre e che
   * cosa riempie lo schermo con «Adatta». */
  const { start: G0, end: G1 } = GRID_DAY;
  const work = dayGridRange(allRows || rows, openingFor(hours, date), ghost);
  const marks = gridMarks(step, G0, G1);             // ora piena / mezz'ora / quarti (solo passo 15)
  const gridH = (G1 - G0) * pxm;
  /* `rows` = le colonne da disegnare (le operatrici spente nel filtro «Team» non ci
   * sono). `dataRows` = TUTTE le righe del giorno: i conti vanno fatti su
   * quelle, perché un appuntamento è elencato una volta sola nella riga
   * dell'operatrice principale mentre i suoi servizi possono essere di altre.
   * Con i soli dati visibili, spegnere un'operatrice nascondeva il lavoro delle
   * colleghe dentro le visite rimaste e faceva dire «Disponibile» a uno slot
   * occupato — ci si prenotava sopra davvero. */
  const dataRows = allRows || rows;
  const ops = rows.map((r) => r.operator);
  // primo servizio dell'ombra che cade in una colonna disegnata: lì va «qui»
  const ghostFirstId = ghost ? (itemBlocks(ghost).find((b) => ops.some((o) => o.id === b.opId))?.item.id ?? null) : null;
  const opFirsts = ops.map((o) => firstName(o.name)); // disambiguazione omonimie
  /* I conti del trascinamento (lib/drag.js: aggancio ai vicini, esito del
   * rilascio, abilitazione al servizio) si fanno su `dataRows`. */
  const dragCtx = dayDragContext({ rows: dataRows, operators: allOperators, step, nowMin, t });
  const { blocks: allBlocks, pauses: allPauses } = dragCtx;
  const opName = (opId) => opFirstName(dragCtx, opId);
  /* La fascia tratteggiata sotto un servizio è la posa del listino oppure
   * l'attesa che il salone ha lasciato di proposito prima del trattamento
   * dopo: chiamarla «POSA» in tutti e due i casi faceva cercare un colore che
   * non c'era. */
  const soakLabel = (item) => (
    ((allServices || []).find((s) => s.id === item.service_id)?.soak_min || 0) >= (item.soak_min || 0)
      ? t('POSA', 'SOAK')
      : t('ATTESA', 'WAIT')
  );

  // Zoom: cambiando scala lo stesso minuto resta dov'era; ⌘/ctrl + rotella e pinch
  useGridZoom({ scrollRef, zoom, onZoom, g0: G0, bodySelector: '.dk-tl-cols' });
  /* Larghezza delle colonne (lo zoom di lato: vedi useGridWidth): più
   * strette per avere tutto il team sullo schermo, più larghe per leggere i
   * blocchi. «Tutte in vista» (dalla barra, o col doppio clic sul bordo di
   * una testata) le fa stare tutte senza scorrere di lato. */
  const colW = COLW * (widthZoom || 1);
  const { gripProps } = useGridWidth({ scrollRef, width: widthZoom, onWidth: onWidthZoom, gutter: DAY_HOURS_W });
  function fitWidth() {
    const el = scrollRef.current;
    // 4 px di margine a destra e 6 fra una colonna e l'altra (vedi sotto)
    if (el && onWidthZoom) onWidthZoom(fitColumns((el.clientWidth || 0) - DAY_HOURS_W - 4, rows.length, COLW, 6));
  }
  if (widthApi) widthApi.current = { fit: fitWidth };
  /* Sfogliando i giorni la griglia si rimonta (scheletro mentre carica): il
   * minuto in cima si ricorda in `scrollMemo`, che vive nella sezione e
   * sopravvive al rimontaggio, e l'ombra fuori vista si porta in vista. */
  const rememberScroll = useScrollMemo({ scrollRef, headRef, memo: scrollMemo, g0: G0, pxm, ghost, dayKey: date, initialMin: firstScrollMin(work, nowMin) });
  function onGridScroll() {
    rememberScroll();
    onDragScroll();
  }

  /* Il trascinamento (drag.current mutabile, Esc che lo annulla): alla fine la
   * striscia dei giorni torna normale (onDragChange). Come in settimana,
   * pointerup e pointercancel si ascoltano anche su window (onUpRef =
   * l'ultimo onUp): dove la cattura del puntatore non è supportata o si
   * perde, il rilascio fuori dalla griglia non arrivava a nessuno e il blocco
   * restava attaccato al puntatore (bug sospetti del 24/09, n. 51).
   * Vicino ai bordi la griglia scorre da sola (followEdge), e dopo un rilascio
   * l'anteprima tace finché il puntatore non si muove (hoverOk). */
  const {
    drag, justDragged, force, otherPointer, endDrag, onCancel, markDropped, pickUp, tapped, startGesture, followEdge, hoverOk, pointerMoved,
  } = useGridDrag({ onStop: onDragChange, windowUpRef: onUpRef, scrollRef, headRef, gutter: DAY_HOURS_W });
  /* La permanenza (lib/stay.js): gli appuntamenti della stessa cliente uno
   * dopo l'altro (mani con Sole, piedi con Mara) si evidenziano insieme quando
   * se ne apre o se ne indica uno, portano il segno del collegamento, e
   * l'anteprima dice «Insieme a…». Prima sembravano visite estranee. */
  const dayAppts = dataRows.flatMap((r) => r.appointments || []);
  const stays = dayStays(dayAppts);
  const [hoverId, setHoverId] = useState(null);
  /* `focusId` = il servizio indicato, che l'anteprima mette in evidenza fra
   * quelli della visita. La scheda si apre fuori dal riquadro della visita e
   * della sua permanenza (avoidRect): le copriva proprio mentre l'agenda le
   * evidenzia. */
  const hoverIfOk = (a, el, focusId = null) => {
    if (!onHover || !hoverOk()) return;
    setHoverId(a.id);
    const avoid = avoidRect(scrollRef.current, linkedIds(stays, a.id).add(a.id));
    onHover({ ...a, stay_mates: stayMatesLabels(stays, dayAppts, a.id), focus_item_ids: focusId != null ? [focusId] : [] }, el, avoid);
  };
  const leave = () => { setHoverId(null); onLeave && onLeave(); };
  const linked = linkedIds(stays, openApptId, hoverId);

  /* Aprendo il dettaglio, il suo blocco viene portato in vista: può stare a
   * un'ora che in quel momento non è sullo schermo, e il contesto serviva
   * proprio lì. */
  useEffect(() => {
    if (!openApptId) return;
    const el = scrollRef.current?.querySelector(`[data-appt="${openApptId}"]`);
    el?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' });
  }, [openApptId]);

  /* Operatrice sotto il puntatore, o null se si è usciti dalla griglia.
   * Senza il null (prima si "agganciava" alla colonna di bordo) trascinare
   * fuori per annullare riassegnava l'appuntamento alla prima o all'ultima
   * operatrice, e il rilascio partiva davvero. */
  function colFromX(clientX) {
    const grid = scrollRef.current?.querySelector('.dk-tl-cols');
    if (!grid || !ops.length) return null;
    const r = grid.getBoundingClientRect();
    if (clientX < r.left || clientX >= r.right) return null;
    const colW = r.width / ops.length;
    const idx = Math.max(0, Math.min(ops.length - 1, Math.floor((clientX - r.left) / colW)));
    return ops[idx].id;
  }

  /* Il punto cade nella parte di griglia che si vede davvero? Le colonne, sotto
   * l'intestazione fissa delle operatrici e a destra della colonna delle ore.
   * Fuori da qui il puntatore non indica né un'ora né un'operatrice.
   * In verticale conta l'area che scorre, non il corpo delle colonne: in
   * fondo alla giornata restano 8 px sotto le 24:00, e il blocco portato fin
   * lì (scorrendo da solo verso il bordo) diventava «fuori dalla griglia» e il
   * rilascio si annullava. L'orario resta comunque dentro la griglia
   * (snapStart). */
  function inGrid(x, y) {
    const el = scrollRef.current;
    const cols = el?.querySelector('.dk-tl-cols');
    if (!el || !cols) return false;
    const v = el.getBoundingClientRect();
    const c = cols.getBoundingClientRect();
    const head = headRef.current?.getBoundingClientRect();
    const left = Math.max(c.left, v.left + DAY_HOURS_W), right = Math.min(c.right, v.right);
    const top = head ? head.bottom : v.top;
    const bottom = v.top + (el.clientTop || 0) + (el.clientHeight ?? v.height);
    return x >= left && x < right && y >= top && y < bottom;
  }

  /** Giorno della striscia sotto (x, y), con un margine di tolleranza. La
   *  pillola del giorno a video non conta: le forbici lasciate lì creavano un
   *  appuntamento a parte alla stessa ora, spezzando la visita. */
  function dropDate(x, y) {
    let best = null;
    document.querySelectorAll('[data-daydrop]').forEach((el) => {
      const iso = el.getAttribute('data-daydrop');
      if (iso === date) return;
      const r = el.getBoundingClientRect();
      const pad = 4;   // le pillole sono piccole: un po' di margine aiuta la mira
      if (x >= r.left - pad && x <= r.right + pad && y >= r.top - pad && y <= r.bottom + pad) {
        best = iso;
      }
    });
    return best;
  }

  /* Un secondo dito sul tablet non prende il trascinamento in corso: si
   * tiene il puntatore che ha cominciato (pointerId, vedi otherPointer) e i
   * suoi soli eventi; `startScroll` serve a seguire la rotella (vedi track).
   * Col dito si comincia solo dopo la pressione lunga (pickUp). */
  function beginDrag(e, d) {
    // il tocco breve apre l'appuntamento anche dalla maniglia in fondo: in un
    // blocco basso, col dito, è mezzo blocco
    const tap = () => { if (d.kind === 'item') { leave(); onOpenAppt(d.block.appt); } };
    pickUp(e, (held) => {
      startGesture();
      // la scheda di anteprima si chiude appena si preme: allungando un blocco
      // restava aperta sopra la griglia, con la durata di prima
      leave();
      drag.current = { ...d, cx: e.clientX, cy: e.clientY, pointerId: e.pointerId, startScroll: scrollRef.current?.scrollTop || 0 };
      try { scrollRef.current?.setPointerCapture?.(e.pointerId); } catch { /* non supportato */ }
      if (held) lift(drag.current);
    }, tap);
  }
  /* Preso col dito: il blocco si alza dov'è, col suo badge. Lasciato lì non
   * succede niente (dropIntent). */
  function lift(d) {
    d.moved = true;
    if (d.mode !== 'resize') { d.verdict = validateDrag(dragCtx, d); startedMoving(); }
    force((x) => x + 1);
  }

  // Drag di un blocco-servizio → muove QUEL servizio e basta.
  // Prima muoveva tutta la visita e per spostarne uno solo bisognava prima
  // capire le forbici, poi staccare, poi spostare: tre gesti per la cosa più
  // frequente della giornata (l'operatrice è in ritardo, un trattamento passa
  // alla collega). Ora il singolo servizio è il caso normale e la visita
  // intera si muove dalla spina (`whole`), che è anche il segno di cosa tiene
  // insieme i blocchi.
  function onItemDown(e, block, { whole = false } = {}) {
    if (!canWrite) return;
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    // Con un servizio solo «staccare» non vuol dire niente: è la visita. Si
    // contano i blocchi: manicure + nail art (un aggiuntivo, dentro la
    // manicure) è un servizio solo, e il server rifiuterebbe lo stacco.
    const detach = !whole && (block.total ?? (block.appt.items || []).length) > 1;
    beginDrag(e, {
      kind: 'item', apptId: block.apptId, itemId: block.item.id, block, detach,
      startY: e.clientY, orig: block.startMin, origOp: block.opId,
      apptStart: aStartMin(block.appt), ns: block.startMin, nop: block.opId, moved: false,
    });
  }
  // Trascinamento bordo inferiore → durata di QUEL servizio
  function onItemResizeDown(e, block) {
    if (!canWrite) return;
    e.preventDefault(); e.stopPropagation();
    beginDrag(e, {
      kind: 'item', mode: 'resize', apptId: block.apptId, itemId: block.item.id, block,
      startY: e.clientY, orig: block.startMin, origDur: block.activeMin, ndur: block.activeMin, moved: false,
    });
  }
  function onPauseDown(e, pause) {
    if (!canWrite) return;
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    beginDrag(e, {
      kind: 'pause', id: pause.id, obj: pause, startY: e.clientY,
      orig: aStartMin(pause), origOp: pause.operator_id, ns: aStartMin(pause), nop: pause.operator_id, moved: false,
    });
  }
  function onPauseResizeDown(e, pause) {
    if (!canWrite) return;
    e.preventDefault(); e.stopPropagation();
    beginDrag(e, {
      kind: 'pause', mode: 'resize', id: pause.id, obj: pause, startY: e.clientY,
      orig: aStartMin(pause), origDur: pause.duration_min, ndur: pause.duration_min, moved: false,
    });
  }

  function onMove(e) {
    const d = drag.current;
    if (!d) { pointerMoved(e); return; }
    if (otherPointer(e)) return;
    d.cx = e.clientX; d.cy = e.clientY;
    track(d);
    // la durata si allunga solo in verticale
    if (d.moved) followEdge(d.cx, d.cy, { x: d.mode !== 'resize' });
  }
  /* Scorrendo la griglia (rotella) durante un trascinamento il puntatore non si
   * muove, ma sotto di lui passa un altro orario: i minuti si ricalcolano
   * anche da qui. Prima venivano solo da clientY − startY e il blocco si
   * staccava dal puntatore. */
  function onDragScroll() {
    const d = drag.current;
    if (d) track(d);
  }
  function startedMoving() {
    document.body.classList.add('dk-dragging');
    leave();
    onDragChange && onDragChange(true);
  }

  /* Posizione del trascinamento: dal puntatore (d.cx, d.cy) più quanto è
   * scorsa la griglia da quando è cominciato (dragDy). */
  function track(d) {
    const dy = dragDy(d, scrollRef.current?.scrollTop || 0);
    if (d.mode === 'resize') {
      // la durata nuova: passi di 5 minuti, aggancio al vicino, mai oltre la mezzanotte
      Object.assign(d, resizeStep(dragCtx, d, dy, pxm));
      force((x) => x + 1);
      return;
    }
    const wasMoved = d.moved;
    /* Fuori dalla griglia che si vede (sopra la striscia dei giorni, fra la
     * striscia e la griglia, sull'intestazione, fuori dal riquadro) non c'è né
     * un'ora né una colonna: il blocco resta al suo posto e il badge dice cosa
     * farà il rilascio — su una pillola «stesso orario, quel giorno», altrove
     * niente. Prima ora e colonna venivano dal dy e dalla sola X: sopra la
     * pillola di giovedì il badge diceva «08:00 · Giulia · Fuori turno», e un
     * rilascio fra la striscia e la griglia spostava davvero (forzato) all'ora
     * schiacciata in cima e alla colonna sotto la X. */
    if (!inGrid(d.cx, d.cy)) {
      d.outside = true;
      d.dayTarget = d.kind === 'item' ? dropDate(d.cx, d.cy) : null;
      d.ns = d.orig; d.nop = d.origOp; d.snap = null; d.verdict = null;
      d.moved = true;
      if (!wasMoved) startedMoving();
      force((x) => x + 1);
      return;
    }
    d.outside = false; d.dayTarget = null;
    const rawMin = d.orig + dy / pxm;
    const nop = colFromX(d.cx) ?? d.origOp;
    const { ns, snap } = snapStart(rawMin, step, bestSnap(dragCtx, rawMin, d, nop), G0, G1, dragReach(d));
    d.snap = snap;
    d.ns = ns; d.nop = nop;
    d.moved = d.moved || Math.abs(dy) > 4 || nop !== d.origOp;
    if (d.moved && !wasMoved) startedMoving();
    if (d.moved) d.verdict = validateDrag(dragCtx, d);
    force((x) => x + 1);
  }

  function onUp(e) {
    if (tapped(e)) return;
    if (otherPointer(e)) return;   // si solleva un altro dito: il trascinamento continua
    const d = endDrag();
    if (!d) return;
    if (d.mode === 'resize') {
      if (d.moved && d.ndur !== d.origDur) {
        if (d.kind === 'item') onResizeItem(d.block.appt, d.block.item, d.ndur);
        else onResizePause(d.obj, d.ndur);
      }
      return;
    }
    if (!d.moved) {
      // click semplice: apre il dettaglio (il click nativo è soppresso per non
      // aprirlo anche dopo un vero trascinamento)
      if (d.kind === 'item') { leave(); onOpenAppt(d.block.appt); }
      return;
    }
    markDropped();   // il click nativo che segue non apre niente
    // Fuori dalla griglia conta solo una pillola della striscia; altrove il
    // rilascio annulla (vedi track).
    if (!d.outside) { commitDrop(d); return; }
    // Rilascio sopra la striscia dei giorni: in vista giorno non esiste un'altra
    // colonna dove portare l'appuntamento, e spostarlo a domani voleva dire
    // aprirlo e passare da «Riprogramma». I giorni in alto fanno da bersaglio.
    // Il bersaglio si cerca confrontando i rettangoli, non con elementFromPoint:
    // quello restituisce ciò che sta in cima nel punto esatto, e basta un
    // pixel di stacco fra una pillola e l'altra per farlo cadere nel vuoto.
    const dayTarget = d.kind === 'item' ? dropDate(d.cx, d.cy) : null;
    if (!dayTarget) return;
    if (onSplitItem && d.detach) {
      // Le forbici staccano QUEL servizio, anche quando lo si lascia su un
      // altro giorno: il controllo sul bersaglio «giorno» veniva prima di
      // guardare d.detach, e il rilascio sulla pillola spostava l'INTERA
      // visita senza staccare niente (l'avviso diceva pure «Spostato a...»).
      // Orario e operatrice restano quelli di partenza: salendo sulla striscia
      // il cursore esce dalla griglia e non indica né un'ora né una colonna.
      onSplitItem(d.block.appt, d.block.item, d.orig, d.origOp, { dateIso: dayTarget });
      return;
    }
    // Orario ORIGINALE: salendo sulla striscia il cursore esce dalla griglia e
    // l'ora si schiaccerebbe all'inizio del tabellone. Chi trascina su un
    // giorno sta dicendo «stesso orario, altro giorno».
    if (onDropOnDate) onDropOnDate(d.block.appt, dayTarget, d.apptStart);
  }
  onUpRef.current = onUp;

  /* Rilascio dentro la griglia: spostamento, stacco o pausa (vedi dropIntent). */
  function commitDrop(d) {
    const intent = dropIntent(d);
    if (!intent) return;
    const verdict = validateDrag(dragCtx, d);
    if (verdict && !verdict.ok) {
      onInvalidDrop && onInvalidDrop(verdict, d, intent); // i primi due argomenti restano quelli di prima
      return; // il blocco torna al suo posto: nessuna chiamata al server
    }
    if (intent.kind === 'split') onSplitItem(intent.appt, intent.item, intent.startMin, intent.opId);
    else if (intent.kind === 'appt') onMoveAppt(intent.appt, intent.newApptStart, intent.opArg, { fromOp: intent.fromOp });
    else onMovePause(intent.pause, intent.startMin, intent.opId);
  }

  /* Esito di uno spazio della colonna, per il menu. */
  const slotVerdict = (row, startMin) => explainSlot(row, startMin, step, {
    nowMin, t, rows: dataRows, elsewhere: worksElsewhere(allOperators?.find((o) => o.id === row.operator.id), locationId),
  });

  /* Clic su uno spazio libero di una colonna: il menu dello slot all'ora sotto
   * il puntatore, a passi di `step`. */
  function onColumnClick(e, row) {
    const o = row.operator;
    if (e.target !== e.currentTarget) return;
    if (justDragged.current || drag.current) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const raw = G0 + (e.clientY - rect.top) / pxm;
    /* Clic sull'ombra dell'appuntamento aperto: vuol dire «qui,
     * a quest'ora, con chi lo fa» — cambia solo il giorno. Letto
     * come uno slot qualsiasi, il clic sull'ombra della piega di
     * Giulia faceva partire la visita alle 11 e passava a Giulia
     * anche i servizi di Anna. Il menu mostra l'esito dello
     * spostamento intero, non di un quarto d'ora di quella colonna. */
    const gb = ghostBlockAt(ghost, o.id, raw);
    if (gb) {
      onSlotMenu(o.id, gb.startMin, e.clientX, e.clientY, visitVerdict(dragCtx, ghost, 0, ghost.operator_id, ghost.operator_id), { ghostHit: true });
      return;
    }
    const snapped = Math.max(G0, Math.min(G1 - step, Math.floor(raw / step) * step));
    onSlotMenu(o.id, snapped, e.clientX, e.clientY, slotVerdict(row, snapped));
  }

  /* posizione: ghost del drag attivo > override ottimistico (pending) > valore server */
  const itemPos = (block) => itemPosition(block, drag.current, pending);
  // la posizione ferma (server o spostamento in salvataggio): decide le corsie
  const restPos = (block) => itemPosition(block, null, pending);
  const pausePos = (p) => pausePosition(p, drag.current, pending);

  const d = drag.current;
  const dragging = d && d.moved && d.mode !== 'resize';
  // colonna di arrivo evidenziata: nessuna quando il puntatore è fuori dalla griglia
  const targetOp = dragging && !d.outside ? d.nop : null;

  return (
    <div
      ref={scrollRef} className="scroll" style={{ flex: 1, overflow: 'auto', position: 'relative' }}
      onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onCancel} onScroll={onGridScroll}
    >
      {/* operator header (sticky top) */}
      <div ref={headRef} style={{ display: 'flex', position: 'sticky', top: 0, zIndex: 9, background: 'var(--paper)', gap: 0, paddingTop: 6, borderBottom: '1px solid var(--hair)' }}>
        <div style={{ width: DAY_HOURS_W, flexShrink: 0, position: 'sticky', left: 0, zIndex: 11, background: 'var(--paper)' }} />
        <div style={{ flex: 1, display: 'flex', gap: 6, paddingRight: 4 }}>
          {rows.map((row, i) => (
            <OperatorHeaderCell
              key={row.operator.id} row={row} col={colorOf(row.operator.id)} isTarget={targetOp === row.operator.id}
              colW={colW} last={i === rows.length - 1}
              grip={onWidthZoom ? gripProps((i + 1) * COLW, i * 6, fitWidth) : null}
              opFirsts={opFirsts} showRevenue={showRevenue} t={t} lang={lang}
              picker={picker} setPicker={setPicker} setOpColor={setOpColor} opPalette={opPalette}
              onOpenDay={onOpenShiftDay && !row.operator.inactive ? (pos) => onOpenShiftDay({ opId: row.operator.id, name: row.operator.name, date, ...pos }) : null}
            />
          ))}
        </div>
      </div>

      {/* grid body — `data-g0` e `data-work-*`: da dove parte la griglia e la
          giornata di lavoro, per «Adatta» (useAgendaZoom) */}
      {/* 8 px d'aria sotto l'intestazione: l'etichetta della prima ora (centrata
          sulla sua riga) finiva sotto la testata e si leggeva a metà.
          zIndex 0: il corpo è un livello a sé, SOTTO l'intestazione fissa (9).
          Senza, il blocco trascinato (20) passava sopra i nomi delle
          operatrici quando lo si portava in cima. */}
      <div data-g0={G0} data-work-start={work.start} data-work-end={work.end} style={{ display: 'flex', position: 'relative', zIndex: 0, height: gridH, marginTop: 8 }}>
        {/* hour gutter (sticky left) */}
        <HourGutter g0={G0} g1={G1} pxm={pxm} variant="day" step={step} />
        {/* columns */}
        <div className="dk-tl-cols" style={{ flex: 1, display: 'flex', position: 'relative', gap: 6, paddingRight: 4 }}>
          <GridLines marks={marks} g0={G0} pxm={pxm} />
          {/* passato (solo oggi): velo leggero — non si prenota indietro nel tempo */}
          {nowMin != null && nowMin > G0 && (
            <div style={{ position: 'absolute', left: 0, right: 0, top: 0, height: (Math.min(nowMin, G1) - G0) * pxm, background: 'rgba(17,24,39,0.035)', pointerEvents: 'none', zIndex: 3 }} />
          )}
          <NowLine nowMin={nowMin} g0={G0} g1={G1} pxm={pxm} variant="day" />
          {rows.map((row) => {
            const o = row.operator;
            const isTarget = targetOp === o.id;
            const tone = isTarget ? verdictTone(d.verdict) : '';
            return (
              <div
                key={o.id}
                className={isTarget ? (tone === 'warn' ? 'dk-col--target-warn' : 'dk-col--target') : ''}
                onClick={(e) => onColumnClick(e, row)}
                style={{ flex: '1 0 ' + colW + 'px', position: 'relative', minWidth: 0, borderRadius: '0 0 10px 10px', background: opColumnTint(colorOf(o.id)), cursor: canWrite ? (pickMode ? 'pointer' : 'copy') : 'default', transition: 'box-shadow 120ms' }}
              >
                {/* prima di «nel team dal» o dopo «fino al» non è un giorno fuori turno: lo dice */}
                <ClosedHours windows={row.windows} g0={G0} g1={G1} pxm={pxm} t={t}
                  labels={row.out_of_team ? { some: null, none: offLabel({ out: row.out_of_team }, t) } : null} />
                <AwayBlocks away={row.elsewhere} g0={G0} pxm={pxm} t={t} />
                {/* la traccia dei servizi che si muovono la disegna VisitBlocks,
                    nella loro corsia; qui quella della pausa */}
                {dragging && d.kind === 'pause' && d.origOp === o.id && (
                  <div className="dk-drag-ghost" style={{ top: (d.orig - G0) * pxm + 1.5, height: d.obj.duration_min * pxm - 3 }} />
                )}
                {/* l'ombra dell'appuntamento aperto nel pannello (vedi GhostBlocks) */}
                {ghost && <GhostBlocks ghost={ghost} opId={o.id} firstId={ghostFirstId} g0={G0} pxm={pxm} t={t} />}
                {/* servizi nelle loro corsie, con la spina di ogni visita (vedi VisitBlocks) */}
                <VisitBlocks
                  opId={o.id} blocks={allBlocks} itemPos={itemPos} restPos={restPos} g0={G0} pxm={pxm} t={t} lang={lang} canWrite={canWrite}
                  dragging={dragging} openApptId={openApptId} itemColor={itemColor} colorOf={colorOf} soakLabel={soakLabel}
                  onItemDown={onItemDown} onItemResizeDown={onItemResizeDown} onHover={hoverIfOk} onLeave={leave}
                  stays={stays} linked={linked}
                  onSlotMenuAt={(startMin, x, y) => {
                    // su Android la pressione lunga chiede anche il menu (contextmenu): il blocco è già in mano
                    if (drag.current) return;
                    onSlotMenu(o.id, startMin, x, y, slotVerdict(row, startMin));
                  }}
                />
                {/* pauses */}
                {allPauses.filter((p) => pausePos(p).opId === o.id).map((p) => {
                  const pos = pausePos(p);
                  return (
                    <PauseBlock
                      key={'p' + p.id} pxm={pxm} g0={G0} p={p} startMin={pos.startMin} dur={pos.dur ?? p.duration_min} dragging={pos.dragging} tone={pos.dragging ? verdictTone(pos.verdict) : ''} t={t} lang={lang}
                      canWrite={canWrite}
                      onDown={(e) => onPauseDown(e, p)}
                      onResizeDown={(e) => onPauseResizeDown(e, p)}
                      onRemove={() => onDeletePause(p)}
                    />
                  );
                })}
              </div>
            );
          })}
          {!rows.length && (
            <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center' }}>
              <div className="t-sm" style={{ color: 'var(--muted-2)' }}>
                {/* il team c'è ma il filtro lo nasconde tutto: si dice dove riaccenderlo */}
                {(allRows || []).length
                  ? t('Nessuna colonna da mostrare: sceglile dal filtro «Team» in alto', 'No columns to show: pick them from the «Team» filter above')
                  : t('Nessuna operatrice attiva', 'No active staff')}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* badge che segue il cursore durante il drag: orario di arrivo + esito */}
      {dragging && <DayDragBadge d={d} t={t} opName={opName} />}
    </div>
  );
}
