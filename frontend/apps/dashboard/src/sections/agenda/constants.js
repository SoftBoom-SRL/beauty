// constants.js — i numeri dell'agenda che più file devono condividere.
// Erano scritti a mano in ogni vista (il colore della riga dell'ora, il passo
// della rotella, la colonna delle ore…): cambiarne uno voleva dire cercarli
// tutti, e bastava dimenticarne una copia perché giorno e settimana non
// fossero più uguali. Nessun import: lo caricano anche i test con `node --test`.

export const DK_START = 8 * 60;   // grid 08:00
export const DK_END = 20 * 60;    // grid 20:00
export const PXM = 1.35;          // px per minute (zoom 1)

/* ---- Zoom delle viste calendario -------------------------------------------
 * Quanto è alta un'ora sullo schermo. È una preferenza PERSONALE della
 * postazione, non del salone: chi sta al banco su un monitor grande vuole
 * vedere la giornata intera, chi lavora su un portatile vuole leggere i
 * quarti d'ora. Non tocca MAI la fascia di prenotazione (Impostazioni →
 * intervallo slot), che resta una regola del salone: qui si cambia solo la
 * scala del disegno, come fanno i calendari professionali (Fresha ha uno
 * "zoom" personale a cursore, Vagaro la spaziatura delle righe più il pinch,
 * Apple "quante ore vedere per schermata").
 * I passi sono moltiplicatori di PXM; «adatta» calcola un valore libero. */
export const ZOOM_STEPS = [0.5, 0.65, 0.8, 1, 1.25, 1.6, 2];
export const ZOOM_MIN = 0.4;
export const ZOOM_MAX = 2.5;
/** Un colpo di rotella (o di pinch) con ⌘/ctrl: la scala si moltiplica (o si
 *  divide) per tanto. Uguale in giorno e settimana. */
export const WHEEL_ZOOM_FACTOR = 1.12;

/* ---- Larghezza delle colonne (zoom in orizzontale) --------------------------
 * Quanto è larga una colonna: in vista giorno quella di un'operatrice (COLW a
 * 1), in settimana la sotto-colonna (e il giorno). Anche questa è una
 * preferenza della POSTAZIONE, e ne vale una per vista: con nove operatrici
 * in giorno le si vuole tutte, in settimana si guarda un giorno per volta.
 * Più strette = più colonne sullo schermo; più larghe = blocchi che si
 * leggono. Come la larghezza delle colonne di un foglio di calcolo, e il
 * «quante colonne per schermata» dei gestionali per saloni. */
export const WIDTH_STEPS = [0.3, 0.45, 0.6, 0.8, 1, 1.25, 1.6, 2, 2.5, 3];
export const WIDTH_MIN = 0.25;
export const WIDTH_MAX = 3;

export const COLW = 158;          // min operator column width

/* ---- Trascinare col dito ----------------------------------------------------
 * Sul tablet il dito che scorre e quello che trascina fanno lo stesso
 * movimento: un blocco si prende tenendolo premuto fermo per HOLD_MS, e se
 * prima il dito si sposta di HOLD_SLOP px la griglia scorre (useGridDrag). */
export const HOLD_MS = 350;
export const HOLD_SLOP = 8;
/** Lo stile di ciò che si trascina (blocchi, spine, maniglie). Era
 *  `touch-action: none`: col dito appoggiato su un appuntamento la griglia non
 *  scorreva affatto. E la pressione lunga non deve selezionare il testo né
 *  aprire il menu del telefono. */
export const GRAB_CSS = { touchAction: 'manipulation', userSelect: 'none', WebkitUserSelect: 'none', WebkitTouchCallout: 'none' };

/** Quanto colore dell'operatrice c'è nello sfondo della sua colonna (giorno) e
 *  delle sue sotto-colonne (settimana), in %. Era il 6% in giorno e niente in
 *  settimana: le colonne sembravano tutte uguali, e il colore si vedeva solo
 *  nella testata. */
export const OP_COLUMN_TINT = 16;

/** Passo dell'agenda quando le Impostazioni non lo dicono (minuti). */
export const DEFAULT_SLOT_MIN = 15;

/** Colonna delle ore a sinistra: vista giorno (fissa durante lo scorrimento)
 *  e vista settimana, più stretta. */
export const DAY_HOURS_W = 64;
export const WEEK_HOURS_W = 46;

/** Vista settimana: la tinta di oggi (discreta, derivata dal tema: era
 *  #D6E4F7 fisso) e il bordo fra un giorno e l'altro. Era una riga di 1 px
 *  del colore di quelle fra le operatrici: con nove sotto-colonne per giorno
 *  non si capiva dove finisse il lunedì (il titolare, 16/10). Ora è doppio e
 *  scuro quanto basta per leggere i giorni a colpo d'occhio, dalla testata
 *  fino in fondo. */
export const WEEK_TODAY_BG = 'color-mix(in srgb, var(--clay) 12%, var(--paper))';
export const WEEK_DAY_BORDER = '2px solid color-mix(in srgb, var(--ink) 34%, var(--paper))';

/** La riga rossa dell'ora attuale, in giorno e settimana. */
export const NOW_LINE_COLOR = '#F4708A';

/** Bordo del blocco trascinato in vista giorno, secondo l'esito del rilascio
 *  (verdictTone): verde se va bene, ambra se si forzerà. */
export const TONE_BORDER = { ok: 'var(--ok)', warn: 'var(--warn)' };

/** Ultimo inizio che il pannello di dettaglio accetta scrivendo o spostando
 *  l'orario a mano: le 23:55, l'ultimo passo di cinque minuti del giorno. */
export const LAST_START_MIN = 23 * 60 + 55;

/** Da qui comincia il pomeriggio: le preferenze «mattina/pomeriggio» della
 *  lista d'attesa e i due gruppi di orari del drawer «Nuova prenotazione». */
export const AFTERNOON_MIN = 13 * 60;

/** Pause dal menu dello slot: le durate proposte e quella di partenza. */
export const BREAK_PRESETS = [15, 30, 45, 60, 90, 120];
export const BREAK_DEFAULT_MIN = 60;

/** Anteprima di un appuntamento al passaggio del mouse: quanto deve restare
 *  libero sotto la scheda (vista giorno e vista settimana). */
export const HOVER_CLEAR_DAY = 260;
export const HOVER_CLEAR_WEEK = 280;

/** Attesa fra la chiusura di un modale e l'apertura del successivo (slot
 *  liberato → lista d'attesa o nuova prenotazione). */
export const MODAL_SWAP_MS = 150;

/** Attesa dopo l'ultimo evento live prima di ricaricare: una raffica di
 *  eventi (lo spostamento di una visita divisa, il conto chiuso) fa un
 *  ricarico solo. Il giorno 250 ms, il mese 300. */
export const LIVE_DEBOUNCE_DAY_MS = 250;
export const LIVE_DEBOUNCE_MONTH_MS = 300;

/** Eventi live dopo cui le viste giorno, settimana e mese si ricaricano.
 *  Ognuna ne ascoltava un pezzo diverso, e ciascuna restava ferma su qualcosa:
 *  - `deposit.` e `sale.`: la caparra pagata online e l'incasso in cassa
 *    (anche `appointment.closed` del conto) — in settimana e nel mese il
 *    pallino «caparra da versare» e la visita «in corso» restavano lì;
 *  - `operator.` e `settings.`: turni, assenze e orari del centro cambiati da
 *    un'altra postazione — la colonna di un'assente restava «in turno», il
 *    trascinamento diceva «Disponibile» e lo spostamento partiva forzato sopra
 *    un'assenza, senza che nessuno lo vedesse; nel mese l'occupazione restava
 *    quella vecchia. */
export const AGENDA_LIVE_RE = /^(appointment|pause|waitlist|slot|visit|sale|deposit|operator|settings)\./;
