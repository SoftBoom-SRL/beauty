# Frontend

Monorepo npm con due app React 18 + Vite e un pacchetto condiviso. JavaScript e
JSX, senza TypeScript: la rete che ferma un identificatore sbagliato è ESLint
(`npm run lint`), che il build di Vite non sostituisce.

```
frontend/
  apps/dashboard/      gestionale staff (porta 5173)
  apps/client-app/     web app delle clienti, su /<slug-del-salone> (porta 5174)
  packages/shared/     @youty/shared: client API, sessioni, date, soldi, telefoni, UI di base (ESM senza build)
  test/                caricatore dei test e sostituto di @youty/shared per node --test
  lint/                regole di ESLint di questo progetto
```

Il backend è l'API Django su `VITE_API_URL` (in sviluppo `http://localhost:8000`,
CORS aperto; documentazione interattiva su `/api/docs`). Le variabili `VITE_*`
sono scritte nel bundle al build: cambiarle richiede un build nuovo.

## Comandi

```sh
npm ci                   # la prima volta
npm run dev:dashboard    # http://localhost:5173 (anteprima dell'agenda con dati finti: /preview.html)
npm run dev:client       # http://localhost:5174/the-parlour
npm run lint             # ESLint: identificatori non definiti anche nel JSX, import inutilizzati, regole degli hook, pulsanti senza nome
npm test                 # node --test
npm run build            # entrambe le app
```

Per avviare tutto insieme (backend compreso) c'è `../start-dev.sh`. Dati demo:
`manage.py seed_demo --reset --password <scelta>` (salone `the-parlour`,
titolare `sole@theparlour.it`); in sviluppo il codice OTP delle clienti è nel
log del backend.

## Dove sta cosa

**Dashboard** (`apps/dashboard/src`)

| Percorso | Cosa |
|---|---|
| `main.jsx`, `App.jsx`, `LoginPage.jsx`, `NoRolePage.jsx` | avvio, sessione, accesso, e chi è entrata senza avere ancora un ruolo |
| `InvitePage.jsx` | `/invito/<codice>`: chi è invitata entra nel team (fuori dalla shell, come i popup) |
| `ctx.jsx` | il contesto (`DashboardProvider`, `useDash`, `useLive`): una facciata che mette insieme i pezzi di `app/` |
| `app/` | feed live (`liveFeed.js`), cataloghi di base (`useCatalogs.js`), sede attiva, chi ha qualcosa di non salvato (`useGuard.js`), colori delle operatrici, schermate di avvio |
| `app/sections.js` | i nomi delle sezioni e le loro linguette, per il menu, il titolo in alto e le pagine |
| `app/locationAccess.js` | profili sede (le sedi che la persona vede, dalla sessione: `location_ids`; che cosa tocca chi è limitata: `withinMyLocations`, `canEditOperator`; le sedi di un invito), selettore del salone (`salons_count`) e chiave della dashboard (`dashboardKey`: persona e salone) |
| `api/<dominio>.js` | una funzione per endpoint (core, staff, catalog, clients, inventory, sales, marketing, automations, insights, team, integrations, shop); gli incassi passano da `sendOnce` di `@youty/shared`, che dà loro una chiave: ripremuto dopo un errore di rete, un incasso non si registra due volte |
| `hooks/` | hook generici: `useResource`, `useLatestRequest`, `useDebounced`, `useClickAway`, `useKeepOnScreen`, `useStoredState`, `useOnModalClosed`, `useLatest`, `useLeaveGuard` (prima di perdere qualcosa di non salvato si chiede) |
| `ui/` | componenti comuni: `DkModal`, `DkDrawer`, `DkPanel`, `DkConfirm`, `ConflictBox` (il 409 delle visite che restano fuori: quali, e «Salva comunque»), `UnsavedDialog` (la domanda di `useLeaveGuard`), `DkToast`, `DkSeg`, `DkDrop`, `SubTabs`, `DrawerHead`, `SearchToolbar`, `PaletteGrid`, `HexInput`, `ColorWheel` (ruota dei colori con la barra chiaro/scuro), `LocationSelect` (il selettore «Tutte le sedi / sede» di Cassa, Storico e Performance, solo con più sedi; le regole in `locationFilter.js`), `DateInput` (il campo «giorno» di ciò che si ricarica a ogni data: dice solo una data piena), …; `appendPage` per «Carica altre» (elenchi a blocchi, senza righe doppie); `counted` per i conti a parole («1 cliente», «3 clienti»); `colorTools.js` i conti sui colori (testo bianco o scuro sopra un colore, HSL); `print.js` la finestra da stampare (ordine al fornitore, gift card) e `qr.js` il QR di un codice, senza librerie; `layers.js` è lo stack unico del tasto Esc |
| `shell/` | barra laterale, barra in alto, ritorno a Yourang, ricarica dei chunk |
| `modals/` | `registry.js` (nome → modale) e `DkModals.jsx` (chi li apre) |
| `oauth/` | finestre di collegamento a Yourang e Stripe (`popup.js`) |
| `sections/<sezione>/` | una cartella per sezione; `sections/registry.js` le carica pigramente |
| `styles/` | `desktop.css` è l'elenco ordinato dei fogli della dashboard; la base comune è `@youty/shared/styles/base.css` |

La sezione **agenda** è la più grande e ha una struttura sua:
`agendaApi.js` (tutti i suoi endpoint), `lib.js` (facciata che ri-esporta i
moduli puri di `lib/`: date, griglia, orari, lista d'attesa, trascinamento,
settimana, testi degli avvisi, «409 → riprova forzando», colonne del filtro
«Team» in `team.js`, sfondo delle colonne e testo leggibile sui colori in `colors.js`, che riesporta `ui/colorTools.js`), `constants.js`,
`hooks/` (dati, live, undo, gesti, zoom in altezza e in larghezza, scroll,
trascinamento comune a giorno e settimana), `grid/` e `parts/` (pezzi della griglia e della barra; la barra
sta su una riga con i gradini di `.dk-agbar` in `styles/agenda.css`; il testo dei
blocchi della settimana segue la loro larghezza vera con le container query di
`.dk-wblock`, e le sotto-colonne si allargano col lavoro del giorno, `subcolWeight`
in `lib/week.js`; le preferenze della rotella, `parts/ViewPrefs.jsx`, tolgono chi
non è in turno e i giorni di chiusura con `trimWeek`: i giorni nascosti restano
nell'elenco con `hidden`, così gli indici del trascinamento non cambiano), `month/`,
`modals/` (dettaglio appuntamento con `detail/`, nuova prenotazione con
`newappt/`, `rules.js` con le regole pure dei pannelli).

**Web app clienti** (`apps/client-app/src`): `routes.js` (tutte le viste, con
`personal` e `nav`), `ctx.jsx` (brand, sessione, vista corrente), `api/client.js`
(una funzione per endpoint), `hooks/` (`useApiData`, `useOtpFlow`, `useShop`
e `useCart` del negozio online, `useHomeLocations` per gli orari della Home,
`useSettling` che rilegge finché un pagamento su Stripe non è registrato, …),
`lib/` (funzioni pure: date nel fuso del salone, appuntamenti, catalogo,
portafoglio, link, carrello in `shop.js`, orari delle sedi in `hours.js`),
`components/` (`NotLoaded` al posto di un elenco che non è arrivato, `CallSalon` al posto
di quello che dall'app non si può fare), `screens/` (la prenotazione è divisa per passi in
`screens/prenota/`; il negozio è `Negozio`, `Carrello`, `Ordini`, con la voce
nella Home solo se il salone l'ha aperto; `Consensi` è «Privacy e consensi»,
aperta dentro il Profilo solo se il salone l'ha accesa in Impostazioni → Moduli
e consensi: moduli da firmare col dito, firmati, canali delle promozioni e, con
il suo interruttore, la dichiarazione di salute; chiamate in `api/consents.js`,
logica pura in `lib/consents.js`), `theme.js`.

**Pacchetto condiviso** (`packages/shared/src`): `api.js` (client HTTP),
`apiErrors.js` (`ApiError`, `apiErrorText`, `toastApiError`), `sendOnce.js` (la chiave
degli incassi e delle prenotazioni dall'app, e gli invii rimasti senza risposta), `staffAuth.js` /
`clientAuth.js` (sessioni), `salon.js`, `i18n.jsx`, `format.js` (date nel fuso
del salone, euro, durate), `amount.js` (importi scritti a mano), `labels.js` (`nameIn`, mesi e giorni), `phone.js`,
`clipboard.js` (`copyText`: copia negli appunti con un ripiego, e dice se è riuscita),
`health.js` (la dichiarazione di salute: bozza, corpo da mandare con la copia letta,
e la bozza riportata su una dichiarazione cambiata intanto; i campi della dashboard
sono in `sections/clienti/HealthFields.jsx`),
`brandColor.js` (`onColor`: il testo sopra il colore del brand, per l'app cliente e l'anteprima nella dashboard),
`ui/` (Icon, NumInput, PhoneInput, primitive, metadati degli stati,
`useToastHost`), `styles/base.css`. Ogni nome esportato da `index.js` va
esportato anche dal sostituto dei test (`frontend/test/shared-shim.mjs`), altrimenti
i test passano e il build si rompe o viceversa (un test lo controlla).

## Chiamate all'API

I componenti non chiamano `api.*` direttamente: usano la funzione del modulo del
dominio, che ha lo stesso percorso, gli stessi parametri e lo stesso corpo e
restituisce la promessa di `api.*`.

```js
import { api } from '@youty/shared';
api.get('/api/agenda/availability', { params: { date: '2026-07-03', items } }); // oggetti e array in JSON
api.post(url, body); api.put(url, body); api.patch(url, body); api.del(url);
api.postForm(url, { qty: 5, invoice: file });                                    // multipart
```

- Autenticazione automatica (i token li installa `main.jsx` di ogni app).
  Dashboard: 401 → rinnovo silenzioso → riprova, altrimenti uscita. Web app:
  401 → uscita.
- Liste paginate: `?limit=&offset=` → `{ items, count }` (le vendite hanno
  `{ count, kpi, items }`).
- URL dei file (logo, foto, fatture) relativi: `mediaUrl(path)`.
- Errori: `toastApiError(err, fireToast, t)` mostra il messaggio del server
  (`ApiError`) o «Errore di rete»; `apiErrorText(err, t)` dà solo il testo.
  `err.status` distingue i casi: 409 slot occupato (l'agenda può riprovare con
  `force`, vedi `sections/agenda/lib/retry.js`), 412 copia vecchia (si ricarica,
  non si forza), 422 pagamenti che non tornano, 400/403/404.
- Web app: un elenco che non è arrivato non si mostra vuoto né in caricamento.
  `useApiData` dà `error` e `reload`; con `error` e senza `data` si disegna
  `components/NotLoaded.jsx` («Non siamo riusciti a caricare …» con «Riprova»).

## Permessi (dashboard)

`const { hasScope, session } = useDash()`; `hasScope('agenda')` è vero per il
titolare e per chi ha quel permesso. Permessi: agenda, clients, sales,
inventory, pricing, marketing, team, activity_log, insights. Le azioni di
scrittura senza permesso si nascondono o si disattivano; i dati che il server
nasconde arrivano `null` con `*_hidden: true` e si mostrano «•••».

## Stati e valori (API)

| Concetto | Valori |
|---|---|
| stato dell'appuntamento | `confirmed`, `checked_in`, `in_progress`, `closed`, `no_show`, `cancelled` |
| caparra | `none`, `required`, `paid`, `refunded`, `forfeited` |
| origine | `created_via`: `dashboard` \| `app` |
| righe di vendita | `line_type`: `service` \| `product` \| `gift_card` \| `package` |
| pagamenti | `method`: `cash` \| `card` \| `other` \| `gift_card` |

`statusMeta(status, t)` e `depositMeta(dep, t)` di `@youty/shared` danno etichetta
e colore.

## Date e soldi

- Le date arrivano in ISO (`YYYY-MM-DD`, datetime con offset). Tutti i conti
  passano dagli aiuti di `format.js` nel **fuso del salone** (`setSalonTz` lo
  imposta all'avvio): `salonDateParts`, `toDateStr`, `todayStr`, `isoAtMin`,
  `minutesOfDay` (la griglia dell'agenda posiziona i blocchi coi minuti dalla
  mezzanotte del salone), `addDays`. Mai il fuso del dispositivo.
- Gli importi arrivano come stringhe decimali (`"35.00"`). Per mostrarli
  `fmtEur(Number(x), lang)`; `fmtEurOrZero` e `fmtEurNoFree` quando lo zero va
  scritto «€0» (le due differiscono sul valore mancante); un numero che non è un
  importo con `fmtNumber(x, lang)`. Mai `toLocaleString` da solo: in italiano
  mette il punto delle migliaia solo da diecimila in su. I conti si fanno in
  centesimi interi con l'arrotondamento del server (vedi
  `sections/pos/money.js`).
- Un importo scritto a mano si legge solo con `amount.js` («1.250» sono
  milleduecentocinquanta euro, non 1,25): o con `<NumInput money>`, o in un campo di testo
  con `cleanAmount(testo, lang)` in `onChange`, `numberField(valore, lang)` per il
  valore di partenza e `toCents(testo)` (o `amountText`) per usarlo.

## Modali, drawer, contesto

```js
const { openModal, closeModal } = useDash();
openModal('newappt', { prefill: { start, operatorId } });
```

- Modali registrati: `newappt`, `apptdetail`, `freedslot`, `waitlist`,
  `opportunity` (agenda), `sell` (cassa), `newclient`, `bulkimport`,
  `techsheet` (clienti), `catsmgr` (impostazioni). Ogni `openModal` monta
  un'istanza nuova: riaprire con altri dati non si porta dietro il modulo di
  prima.
- Un pannello dell'agenda che riguarda una visita o una richiesta passa la sua
  sede: `openModal('newappt', props, { locationId: w.location_id })`. Finché è
  aperto l'agenda mostra quella sede (e i cassetti prenotano lì), chiuso torna a
  quella della postazione, che non cambia; le altre sezioni, la Cassa per prima,
  vedono sempre quella della postazione (`app/useActiveLocation.js`).
- Un modale con qualcosa di non salvato lo dice al contesto con
  `guardModal(ask)` (`useLeaveGuard(pending)`, come il pannello della visita): chi
  lo chiude o ne apre un altro passa da `ask(go)`, che chiede e chiama `go` quando
  si può andare. Chi, oltre ad aprire o chiudere, cambia giorno o sezione mette
  tutto dentro `leaveModal(() => …)`: si fa insieme, dopo la risposta. Alla domanda
  (`ui/UnsavedDialog.jsx`) Esc e la «x» riportano dov'era; «Esci senza salvare» è
  un pulsante.
- Lo stesso per una pagina (la scheda di un'operatrice, un'automazione, le
  impostazioni delle prenotazioni): `useLeaveGuard(pending, { page: true })` si
  registra con `guardPage`, e `setTab` verso un'altra sezione passa di lì da solo.
  Chi insieme alla sezione cambia altro (`setSelClient`, `setDeepLink`) o esce
  dalla dashboard mette tutto in `leavePage(() => …)`: se si resta, non deve
  succedere niente. Dentro la pagina, la freccia «indietro» e le altre righe usano
  il `leave` di `useLeaveGuard`.
- `newappt` è l'unico modo di creare un appuntamento: è un drawer a destra
  senza velo, e mentre è aperto l'agenda è in «scelta orario» (un clic su uno
  slot libero chiama `setAgendaPick`). Per scegliere una cliente c'è
  `sections/agenda/ClientPicker.jsx`.
- `useDash()` espone: `t, lang, setLang, session, hasScope, salon, settings,
  locations, locationId, setLocationId, location, panelLocationId, operators, services,
  serviceCategories, clientCategories, reload.*(), tab, setTab(id, sub?), subTab,
  setSubTab, openModal, closeModal, modal, guardModal, leaveModal, guardPage,
  leavePage, drawer, setDrawer, fireToast, toastProps, live, search, setSearch, selClient, setSelClient, deepLink,
  setDeepLink, agendaPick, setAgendaPick, agendaDate, setAgendaDate,
  showRevenue, setShowRevenue, opColors, setOpColor, opPalette`.
- **I dati condivisi restano aggiornati**: una sezione che mostra dati che
  un'altra postazione può cambiare chiama `useLive(/^(product|stock)\./, refetch)`
  (arriva, raggruppato, quando il feed live porta eventi di quel tipo; niente
  toast per le modifiche degli altri). I cataloghi di base del contesto si
  aggiornano da soli; dopo una propria scrittura che li cambia si chiama
  `reload.<catalogo>()`. Il feed può consegnare due volte lo stesso evento
  (contratto C20): si deduplica per id.
- Web app: `useApp()` espone `t, lang, setLang, cardLang, brand, session, client,
  fireToast, view, setView(view, params?), viewParams, logout`. `setLang` è la
  scelta della cliente: con la sessione aperta la salva anche sulla scheda, perché i
  messaggi WhatsApp partono in quella lingua (`cardLang`).

## Interfaccia

- Tutto bilingue: `t('Italiano', 'English')` (anche `t({ it, en })`).
- Caricamento: scheletri con la classe `.skel`, mai spinner.
- Toast: `fireToast({ msg, icon: 'check', undo: t('Annulla', 'Undo'), undoFn })`.
- Chip selezionabili: `.dk-pill` (`--on`, `--tint` con `--pill-c`, `--muted`);
  orari: `.dk-slot` / `.dk-slot--on`. Lo stato «scelto» deve essere
  inequivocabile (bordo scuro, grassetto, spunta), mai solo una tinta.
- Un pulsante con la sola icona ha `aria-label={t('…', '…')}` (o `title`) e un
  `Toggle` ha `label`: senza, un lettore di schermo dice solo «pulsante». Lo
  controlla il lint (`lint/button-name.mjs`). Nella web app i campi hanno il testo di
  almeno 16px, sotto Safari su iPhone ingrandisce la pagina.
- Il pulsante principale non si spegne in silenzio: `aria-disabled` e, al clic,
  un toast che dice cosa manca (vedi la lista di controllo di `NewApptModal`).
- Colori solo da variabili CSS (`var(--clay)`, `var(--ok-tint)`, …): il
  cambio di token su `.dk-root` è il meccanismo dei temi; i colori delle
  operatrici da `opColors[operator.id]`. Le pagine della dashboard stanno in
  `<div className="dk-page">`. Nella web app i colori del salone sono
  `--brand`, `--brand-ink`, `--brand-tint`, `--brand-on`, con i margini sicuri
  `--safe-top` / `--safe-bottom`.

## Test

- `npm test` esegue `node --test` sui moduli **puri**: la logica che si vuole
  provare va in un `.js` accanto al componente, senza DOM né `import.meta.env`.
- `@youty/shared` nei test è sostituito da `test/shared-shim.mjs` (le funzioni
  pure vere, un `api` finto che registra le chiamate su `globalThis.__api`).
- Ci sono anche le prove del plugin per Chrome (`../plugin/test/`): gli script veri
  dentro un Chrome finto.
- `apps/dashboard/test/grid-harness.mjs` compila con esbuild e un React finto i
  componenti della griglia dell'agenda e simula i gesti del puntatore
  (`expand` per i sotto-componenti senza hook). Il React finto ha solo
  useState, useRef, useEffect, useLayoutEffect, useCallback, useMemo e memo
  (senza memoria): i componenti che monta devono restare in questo insieme.
  `installDom` dà anche un `localStorage` finto (vuoto a ogni installazione).
- `apps/client-app/test/load.mjs` fa lo stesso per hook e schermi della web
  app (`renderHook`, `mount`).
- Il JSX in generale non è coperto dai test: per i cambiamenti che toccano
  molte schermate c'è il test di fumo nel browser di `../tools/smoke/`.
