# youty backend — SPEC (contratto di implementazione)

Backend Django per: **dashboard gestionale** (staff salone) + **web app cliente** (clienti finali).
Riferimento funzionale: `../docs/manuale-flussi.html`. Salone demo: The Parlour (Firenze).

**WhatsApp e l'esecuzione delle automazioni sono delegate alla piattaforma esterna Yourang**:
il backend NON invia messaggi; accoda eventi in `core.OutboxEvent` via `core.services.emit_event`.

## 0. Come è fatta un'app

Ogni app in `apps/<nome>/` ha gli stessi strati: `models.py`, `schemas.py`,
gli endpoint in `api.py` (o in un package `api/` con un modulo per risorsa, che
espone lo stesso `router`), la logica in `services.py` e nei moduli fratelli per
argomento, i test nel package `tests/` (`base.py` + `test_<argomento>.py`).
Le FK verso altre app sono stringhe (`models.ForeignKey("clients.Client", ...)`).
La mappa dei moduli di ogni app e le ricette (endpoint, campo, evento, test) sono
in [`../docs/SVILUPPO.md`](../docs/SVILUPPO.md). Le sezioni qui sotto descrivono il
contratto: modelli, regole di dominio ed endpoint di ciascuna app, con il modulo
in cui vivono le funzioni principali.

## 1. Convenzioni globali

- **Auth**: `from common.auth import staff_auth, client_auth`. Endpoint staff → `auth=staff_auth`,
  `request.auth` è `StaffContext(user, salon, membership, scopes, is_owner)`.
  Endpoint app cliente → `auth=client_auth`, `request.auth` è `ClientContext(client, salon)`.
  Endpoint cliente: prefisso path `/client/...` dentro il router della propria app.
- **Permessi**: `from common.permissions import require_scope, require_owner`.
  Scope: agenda, clients, sales, inventory, pricing, marketing, team, activity_log, insights.
  Le letture base richiedono solo staff_auth; le scritture richiedono lo scope indicato.
- **Multi-tenant**: ogni modello top-level ha `salon = FK("core.Salon")`. Ogni query filtra
  per `salon=ctx.salon` (helper: `common.utils.salon_get`). I figli ereditano il tenant dal padre.
- **Sedi (profili sede)**: un membro può avere sedi assegnate (`Membership.locations`);
  nessuna = tutte, e il titolare le vede sempre tutte. I dati OPERATIVI (agenda, cassa,
  operatrici, analisi) si filtrano con gli aiuti di `common.permissions`:
  `allowed_location_ids(ctx)` (None = tutte), `location_scope(ctx, location_id)` (le sedi di
  una vista col filtro facoltativo; una sede non consentita → 403), `location_q(ids, campo)`
  (le sedi indicate più ciò che non ha sede, la regola dell'agenda), `visible_or_404(ctx, obj)`
  (un oggetto di una sede non consentita è un 404, come uno di un altro salone). Le clienti
  restano condivise nel salone. Senza sedi assegnate nessun filtro: risposte identiche a prima.
  Il registro attività (`GET /api/core/activity`) mostra le righe delle sedi consentite e quelle
  senza sede. Il feed dal vivo (polling e stream SSE) consegna quelle delle altre sedi solo come
  segnale per ricaricare: `id`, `type` e `created_at`, con `summary` e `actor_name` vuoti,
  `actor_id` null e `payload` {}.
  DELETE `/api/core/locations/{id}` risponde 400 con il motivo se la sede è l'ultima aperta o la
  predefinita, l'unica di un membro (o di un invito in attesa), quella collegata a Treatwell, quella
  di una cabina, o se lì lavorano operatrici o ci sono visite da fare (da oggi): senza sede
  tornerebbero «tutte le sedi» in silenzio. La regola è `core.services.location_delete_blocker`, che
  vale anche per l'admin di Django (la sede bloccata compare fra gli oggetti protetti);
  eliminando più sedi insieme contano tutte: il salone deve tenerne una, e ogni membro o
  invito almeno una delle sue.
- **Sede chiusa** (`Location.closed_at`, `core/locations.py`): se la sede ha una storia (una riga
  qualsiasi che eliminandola resterebbe senza sede, cioè di tutte) quella DELETE la chiude invece di
  eliminarla; la risposta è {ok, closed}. Chiusa non si prenota, non si incassa e non si assegna più
  (400 «La sede … è chiusa» da `common.permissions.open_location`), esce da GET
  `/api/core/locations` (`?closed=true` per averla, con `closed_at`) e da `locations` di GET
  `/api/core/salon`, che la elenca in `closed_locations`; tiene visite, vendite, movimenti e registro.
  I filtri di lettura (`location_id` di cassa, storico, analisi, performance) la accettano, e GET
  `/api/insights/by-location` la mostra (`closed: true`) nei periodi in cui ha lavorato. La sua
  merce passa alla sede predefinita e chi era in lista d'attesa per lei torna a «qualsiasi sede».
  POST `/api/core/locations/{id}/reopen` (titolare) la riapre, non prenotabile dall'app. Chi elenca
  le sedi fra cui scegliere usa `core.services.open_locations`, mai `salon.locations`.
- **Orari di apertura per sede**: una sede può avere orari suoi
  (`SalonSettings.location_opening_hours` = {"<id sede>": settimana nel formato di
  `opening_hours_week`}; null o sede assente = quelli del salone). Si leggono e si
  scrivono come `opening_hours_week` di `LocationOut` / `LocationIn` (GET
  `/api/core/locations`, GET `/api/core/salon`, POST/PUT `/api/core/locations`, solo il
  titolare): null o {} = come il salone, campo assente nel PUT = restano com'erano.
  Valgono nella sede per agenda, disponibilità e chiusura del centro
  (`staff.services.opening_windows(salon, date, location)`). Eliminando una sede la sua
  voce resta senza effetto.
- **Soldi**: `DecimalField(max_digits=10, decimal_places=2)`. Durate: minuti `int`.
  Orari dei turni: minuti da mezzanotte (`start_min`). Datetime: timezone-aware.
- **i18n**: campi testo bilingui come `name_it` + `name_en` (blank). Lingua cliente: `lang` it/en.
- **Choices**: `models.TextChoices` con valori inglesi snake_case.
- **Errori**: `raise HttpError(4xx, "messaggio in italiano")` (user-facing).
- **Limiti dei campi**: gli schemi di ingresso portano i limiti delle colonne
  (`max_length`, `ge`/`le`, importi fino a `common.money.MAX_MONEY`): un valore
  fuori limite è un 422 con il nome del campo, non un 500 di PostgreSQL. Nei
  filtri una data scritta bene ma inesistente (`2026-02-30`) è un 400 «Data non
  valida: usa il formato YYYY-MM-DD».
- **Liste lunghe**: `@paginate(LimitOffsetPagination)` (vedi core/api.py).
- **Registro attività**: ogni mutazione rilevante chiama
  `core.services.log_activity(salon, type, summary, actor=ctx.user, location=…, payload={...})`.
  `location` (oggetto o id) è la sede di ciò che è successo: una riga senza sede la legge chi
  vede anche solo un'altra sede. Lo controlla `core/tests/test_activity.py`.
- **Outbox Yourang**: `core.services.emit_event(salon, event_type, payload)`.
  Eventi standard: `client.created`, `client.otp`, `client.marketing_consent`,
  `appointment.created`, `appointment.moved`, `appointment.updated`,
  `appointment.cancelled`, `appointment.no_show`, `appointment.checked_in`,
  `appointment.released_unpaid`, `slot.freed`, `deposit.payment_link`,
  `deposit.reminder`, `deposit.paid`, `deposit.paid_after_release`,
  `visit.completed`, `loyalty.reward`, `communication.send`,
  `communication.cancel`, `supplier.order`, `team.invitation`, `waitlist.deleted`,
  `automation.updated`, `automation.triggered`, `shop.order_paid`, `shop.order_ready`,
  `shop.order_shipped`, `shop.order_refunded` (negozio online, §13d). Payload: id + dati utili a Yourang
  (nome cliente, telefono, lingua, orari ISO). Gli eventi dell'appuntamento (e
  quelli della caparra, che ne ereditano il payload) e `slot.freed` portano
  anche `location: {id, name, address, phone}`, la sede della visita (la
  principale per una visita senza sede; null solo per un salone senza sedi):
  con più sedi è ciò che fa dire al messaggio dove andare.
  Magazzino: `stock.low` quando uno scarico porta un prodotto alla scorta minima (§9).
- **Saloni dimostrativi** (`Salon.is_demo`, creati da `seed_demo` e
  `seed_showcase`): non mandano messaggi. Ogni evento nasce `skipped` («Non
  inviato: salone dimostrativo», con il motivo in `last_error`), non viene mai
  consegnato né ritentato e si cancella dopo 30 giorni come i `superseded`;
  nemmeno le automazioni WhatsApp (`automations.whatsapp.run`) partono.
  `GET /api/core/outbox/status` lo dice con `demo: true` e `skipped` (quanti),
  e non li conta fra i `pending`, `failed` o `expired`.
- **Ordine per oggetto**: gli eventi con la stessa `coalesce_key` partono
  nell'ordine in cui sono nati; uno aspetta che quelli più vecchi con la stessa
  chiave siano consegnati, falliti, sostituiti o scaduti (`flush_outbox`), ma
  non quelli soltanto trattenuti dal ritardo di sicurezza (mai tentati).
  Chiavi: `appointment:<id>` (anche caparra e `visit.completed`, che NON si
  fondono con i messaggi dell'appuntamento), `slot:<id>`, `automation:<id>`,
  `communication:<id>`, `shop_order:<id>`.
- **Ritardo di sicurezza**: gli eventi dell'agenda passano da
  `agenda.services.messages.emit_appointment_event`, che li TRATTIENE per
  `SalonSettings.automation_delay_seconds` (30 di serie, 0 = subito) con una
  `coalesce_key` per oggetto. Due eventi trattenuti sullo stesso appuntamento si
  fondono in uno solo: prenotare e correggere l'orario un istante dopo manda un
  messaggio, non due, e quello che «torna indietro» annulla non parte affatto.
  `appointment.updated` parte solo se cambia ciò che la cliente vede (orari,
  operatrice, servizi): una nota interna no.
  Gli eventi immediati (OTP, link di pagamento) NON si ritardano e non aspettano
  i messaggi trattenuti; aspettano solo quelli della stessa chiave in
  ritentativo.
- **Condizioni E/O** (deposito, automazioni): JSON `{"op":"and|or","rules":[{"field","cmp","value"}]}`,
  valutate con `common.conditions.evaluate(conditions, facts)`;
  facts standard da `apps.clients.services.client_facts(client)`.
- **Import cross-app**: i modelli in testa al modulo; le funzioni di altre app che i
  test sostituiscono con `mock.patch` si importano dentro la funzione, così si cercano a
  ogni chiamata (e la patch va sul modulo che le chiama).
- **Codici**: `common.utils.human_code(n)`.

## 2. Mount (config/api.py)

| App | Prefisso |
|---|---|
| accounts | /api/auth |
| core | /api/core |
| clients | /api/clients |
| staff | /api/staff |
| catalog | /api/catalog |
| agenda | /api/agenda |
| sales | /api/sales |
| inventory | /api/inventory |
| marketing | /api/marketing |
| automations | /api/automations |
| insights | /api/insights |
| integrations | /api/integrations |
| treatwell | /api/treatwell (+ WebSocket `/ws/treatwell`, processo ASGI) |
| consents | /api/consents |
| shop | /api/shop |

---

## 3. apps/accounts — utenti staff, ruoli, inviti, login clienti

**Models**
- `User(AbstractUser)`: `username = None`, `email` unique = USERNAME_FIELD, `first_name/last_name`.
  Manager custom `UserManager` (create_user/create_superuser via email). REQUIRED_FIELDS = [].
  `email_proven` bool default True: False per gli account nati da un invito (il link lo vede anche
  chi invita) o da un'identità Yourang con email non verificata. Al primo accesso con un'identità
  Yourang verificata, `credentials.claim_account` butta la password e chiude le sessioni di prima;
  i saloni restano. Lo stesso fa `create_salon` quando dà un salone a un account così.
- `Role`: salon FK, name, `scopes` JSONField (lista di scope), is_system bool. unique (salon, name).
- `Membership`: user FK, salon FK, role FK null/blank (il titolare può non avere ruolo),
  is_owner bool default False. unique (user, salon).
  `locations` M2M "core.Location" blank: vuoto = tutte le sedi; ignorato per il titolare.
- `Invitation`: salon FK, email, role FK, token UUID auto, status pending/accepted/expired,
  expires_at (default: +7 giorni), created_at. `locations` M2M "core.Location" blank: le sedi
  che vedrà chi accetta; vuoto = tutte (come ogni invito di prima).
- `ClientOTP`: client FK ("clients.Client"), code (6 cifre), expires_at (+10 min), used bool.

**Service** `ensure_default_roles(salon)` → crea (se assenti) ruoli is_system:
- Manager: [agenda, clients, sales, inventory, pricing, marketing]
- Front desk: [agenda, clients, sales]
- Operatrice: [agenda, clients]

Li riceve ogni salone nuovo, anche quello nato da «Accedi con Yourang»; per i
saloni già creati così la migrazione `accounts 0006` crea quelli che mancano
(solo i mancanti, per nome; non tocca i ruoli esistenti).

**Endpoint staff** (prefisso /api/auth)
- POST `/staff/login` {email, password} → {access, refresh, user:{id,email,name}, salon:{id,name,slug}, scopes, is_owner}. Usa `common.auth.create_staff_tokens`. Se l'utente ha più membership prende la prima (v1 mono-salone).
- POST `/staff/refresh` {refresh} → nuovi token (verifica typ staff_refresh).
- GET `/me` (session_auth) → utente + salone + scopes + is_owner.
- Senza ruolo né titolarità non si apre il salone: login, rinnovo e «Accedi con Yourang» danno la
  sessione con `needs_role: true`, e con quella rispondono solo gli endpoint che riguardano chi chiama
  (`common.auth.session_auth`: `/me`, `/staff/salons`, `/staff/switch-salon`, `/staff/password`,
  `/staff/logout`, `/invitations/accept-session`). Tutto il resto, e lo stream live, dà 403 finché
  chi gestisce il team non le dà un ruolo: basta quello, la sessione è la stessa.
- Login, refresh, /me, accettazione invito e cambio salone portano anche `location_ids` (le sedi
  di cui si vedono i dati operativi, null = tutte) e `salons_count` (in quanti saloni entra
  l'utente: dove è titolare o ha un ruolo, più quello della sessione). Il login sceglie con
  `sessions.first_membership` (titolare, poi con ruolo, poi la più vecchia).
- GET `/staff/salons` (session_auth) → [{id, name, slug, is_owner, role, current}]: i saloni dell'utente
  dove è titolare o ha un ruolo (più quello della sessione), nell'ordine della scelta al login
  (profilo Master).
- POST `/staff/switch-salon` (session_auth) {salon_id, refresh?} → sessione (come il login) nell'altro
  salone; 404 se non ne fa parte (membership viva, utente attivo) o se lì non ha ruolo né
  titolarità («Nessun ruolo» non apre il salone). Con `refresh` la sessione di
  partenza si chiude come in un rinnovo (rotated, pochi secondi di tolleranza).
- GET `/members` (scope team) → membri con ruolo. POST `/members/{id}/role` {role_id} (scope team).
  DELETE `/members/{id}` (scope team; vietato rimuovere l'owner → 400).
  POST `/members/{id}/locations` {location_ids} (scope team) → MemberOut: le sedi del membro
  ([] = tutte). Titolare → 400; sede di un altro salone → 400; chi non è titolare non tocca le
  proprie sedi né quelle di chi ha un ruolo più potente, e se è limitato ad alcune sedi assegna
  solo quelle (mai «tutte») → 403. Log `team.locations_assigned`. MemberOut porta `location_ids`.
  Chi è limitato ad alcune sedi non cambia il ruolo, le sedi né rimuove chi vede anche altre sedi
  (o tutte, o il titolare) → 403; non modifica né elimina un ruolo che ha chi vede altre sedi
  (membri o inviti in attesa) → 403; e gestisce (codice, link, rimando, annullo) solo gli
  inviti che stanno nelle sue sedi (`common.permissions.within_my_locations`).
- CRUD `/roles` (scope team; i ruoli is_system non sono eliminabili → 400). Il ruolo di sistema
  «Supporto Yourang» lo dà solo «Accedi con Yourang» a un'email verificata dei domini del supporto:
  assegnarlo a un membro o in un invito, o dare quel nome a un altro ruolo → 400.
- POST `/invitations` {email, role_id, operator_id?, location_ids?} (scope team) → crea invito (annulla
  quello ancora aperto alla stessa email), manda la mail col link `<FRONTEND_ORIGIN>/invito/<token>`
  se la posta è configurata (API Mailgun con `MAILGUN_API_KEY`/`MAILGUN_DOMAIN`, o SMTP con `EMAIL_HOST`), `emit_event(salon,"team.invitation",{…, accept_url, email_sent})`
  + log. Risponde col link e `email_sent`. `location_ids` (assente o vuota = tutte, com'era): le
  sedi che vedrà chi accetta, scritte sulla sua Membership all'accettazione (sede di un altro
  salone → 400). Chi è limitato ad alcune sedi invita solo dentro le sue e con almeno una sede
  (403 altrimenti); `operator_id` di una sede che non vede → 404, e chi è limitato collega solo
  operatrici delle sue sedi (una senza sede → 403, come PUT `/api/staff/{id}`). InvitationOut porta
  `location_ids` ([] = tutte). In un salone dimostrativo (`Salon.is_demo`) creare, rimandare e
  accettare un invito → 403.
  GET `/invitations` (scope team): codice e link solo a chi
  può concedere quel ruolo. POST `/invitations/{id}/resend` (rimanda e rinnova 7 giorni),
  DELETE `/invitations/{id}` (annulla). Togliere un membro annulla gli inviti che aveva in sospeso;
  all'accettazione chi ha invitato deve far ancora parte del team e poter ancora dare quel ruolo e
  quelle sedi (400 altrimenti). Chi rimanda un invito ne diventa il mittente.
- GET `/invitations/preview?token=` (no auth, tetto per IP): salone, ruolo, email, stato,
  `has_account`/`has_password`, `location_names` (solo i nomi delle sedi dell'invito;
  vuoto se vale per tutte le sedi o il salone ne ha una sola).
- POST `/invitations/accept` {token, password, first_name?, last_name?} (no auth) → account
  nuovo (nome e password) o esistente con quell'email (la sua password, con lo stesso tetto di
  tentativi per account del login → 429) + Membership con
  il ruolo e le sedi dell'invito, scheda Staff collegata se l'invito la porta → token di login.
- POST `/invitations/accept-session` {token} (staff auth, email dell'account = email
  dell'invito): per chi entra con Yourang → sessione nel salone dell'invito.

**Endpoint cliente**
- POST `/client/register` {salon_slug, first_name, last_name, phone, email?, lang} (no auth) →
  crea Client (se telefono già esistente → 400; email scritta male → 422) + emit `client.created` → invia OTP.
- POST `/client/request-otp` {salon_slug, phone} (no auth) → genera ClientOTP,
  `emit_event(salon, "client.otp", {phone, code, lang})` (Yourang lo consegnerà; in DEBUG logga il codice).
  Risponde sempre 200, anche per un numero sconosciuto e oltre i tetti della cliente (3 codici
  validi insieme, 5 in 15 minuti): la risposta non dice chi è in rubrica. 429 solo per i tetti
  dell'indirizzo e del salone.
- POST `/client/verify-otp` {salon_slug, phone, code} → verifica non usato/non scaduto. Codice
  sbagliato → 400, dal nono in 15 minuti 429, con lo stesso conto per i numeri in rubrica e per
  gli altri; dopo 5 errori i codici validi si bruciano e serve chiederne uno nuovo. Altrimenti →
  `create_client_tokens(client)` → {access, client:{id, first_name, last_name, lang}}. La sessione vale per
  quel numero: tolto o cambiato sulla scheda, il token non vale più (401) e si rientra col codice.
- GET `/client/me` (client_auth) → profilo. PUT `/client/me` {lang?, email?, whatsapp_reminders?}.

**Tests**: login staff, refresh, flusso OTP completo, ruoli default.

---

## 4. apps/clients — anagrafica clienti, etichette, note, schede tecniche

**Models**
- `ClientCategory`: salon FK, name, color (#hex), order int. (Etichette: Local, Expat, VIP…)
- `Client`: salon FK, first_name, last_name, phone blank (unico per salone
  quando c'è, comunque scritto: `phone_key`; "" = la cliente un numero suo non
  ce l'ha, e allora niente OTP né accesso all'app), contact_client FK a sé
  SET_NULL null (`dependents`: «si contatta tramite», la scheda col numero a
  cui vanno i messaggi di chi non ne ha uno), email blank,
  wa bool default True, lang it/en default it, categories M2M ClientCategory blank,
  reliability int default 100 (0–100, calcolata: vedi sotto), origin char blank (Instagram, Google…),
  birthday date null/blank, since date null/blank,
  consents JSON default dict ({privacy, marketing, card_charge} bool),
  whatsapp_reminders bool default True,
  stripe_customer_id char blank, stripe_payment_method_id char blank,
  deposit_always bool default False, is_active bool default True.
  Lista nera: blacklisted_at datetime null (null = no), blacklist_reason
  char(255) blank db_default "", blacklisted_by FK user SET_NULL null.
  erased_at datetime null: quando i suoi dati personali sono stati cancellati
  (sotto, «Cancella i dati personali»).
  property `full_name`; property `contact_phone` (il numero a cui scrivere: il
  suo, altrimenti quello di `contact_client`, un livello solo, altrimenti "").
  Regole del contatto (`profiles.resolve_contact`): stesso salone, non sé
  stessa, attiva, con un numero suo, che non passi a sua volta da un'altra; chi
  fa da contatto non può passare da un'altra né togliersi il numero.
- `ClientNote`: client FK, text, visibility private/ai (TextChoices), author FK user null, created_at.
- `TechnicalSheet` (scheda tecnica, sola lettura una volta creata): client FK,
  appointment FK "agenda.Appointment" null/blank, category char (nail/hair/viso/extra…),
  treatment char, zone char blank, products text blank, params JSON default dict,
  outcome text blank, duration_hold char blank, advice text blank, protocol text blank,
  next_step char blank, photo ImageField null/blank, author FK user null, created_at.

**Service** (`clients.services`)
- Visite = GIORNI (fuso del salone) con almeno una visita chiusa o un passaggio
  al banco (`visit_days`): due appuntamenti in contemporanea con due operatrici
  sono una visita. Le vendite fatte solo di gift card o pacchetti
  (`line_type` gift_card/package) non sono visite, e nemmeno gli ordini del
  negozio online (vendita con `shop_order`, §13d), che però contano nella
  spesa. Spesa = denaro dato al salone: senza caparre né penali no-show, e senza
  gli abbuoni e quanto pagato con una carta (il pacchetto conta quando si compra,
  non di nuovo a ogni seduta). `client_stats(client)` →
  {visits, total_spent, last_visit}.
  Contano allo stesso modo lo storico (`counts.visits`) e le statistiche
  dell'operatrice (clienti di oggi, visite delle clienti servite).
- Affidabilità calcolata: 100 − 25 per ogni giorno con un no-show − 10 per ogni
  giorno con un annullamento tardivo (`cancelled_late`, e non già no-show)
  negli ultimi 12 mesi (dallo stesso giorno di un anno fa), fra 0 e 100
  (`reliability_basis`). `recompute_reliability(client)` la salva (UPDATE della
  sola colonna, log `client.updated` con `fields: ["reliability"]` se cambia):
  la chiamano no-show, annullamento tardivo e «torna indietro» dell'agenda e
  l'evento Yourang che arriva già no-show. Non è scrivibile dall'API.
- `client_facts(client) -> dict`: {reliability (calcolata ora, non la colonna),
  categories:[nomi], total_spent, visits (giorni), noshow_count,
  latecancel_count (giorni, di sempre), deposit_always}. Campi mancanti → 0/[].
- «Nuova» (`first_visit_days(salon, client_ids)` → {cliente: primo giorno in
  salone}, `never_visited(salon)` → Q): la stessa regola delle visite qui sopra
  (giorni con una visita chiusa o un passaggio al banco), per tante clienti in
  due query. Calcolata, mai scritta. Il segno (`is_new`, `client_is_new`) esce vero
  solo se il titolare l'ha acceso: `core.SalonSettings.new_client_badge` (bool, falso
  di serie, con `db_default`; PUT `/api/core/settings`, letto in `settings`). Spento,
  nessuna cliente è «Nuova»: chi usa solo l'agenda o ha importato la rubrica non
  chiude visite in Youty e vedrebbe «Nuova» su tutte. Il filtro `is_new` dell'elenco
  resta com'è (la dashboard lo offre solo col segno acceso).
- Lista nera (`clients.blacklist`): `set_blacklist` / `clear_blacklist` (lock
  sulla riga, log `client.updated` con `fields` e `blacklisted`). Effetti: l'app
  rifiuta prenotazione e lista d'attesa con 403 «Per prenotare contatta il
  salone» (mai «lista nera»), l'assistente vocale risponde `success: false,
  error: "not_allowed"`, gli annunci `slot.freed` la saltano. Lo staff la può
  prenotare (la dashboard chiede conferma). Treatwell: solo una scheda NATA
  dall'import con `blacklisted_at` su Treatwell entra in lista nera.

- «Cancella i dati personali» (`clients.erasure`, diritto all'oblio): una cliente
  venuta almeno una volta non si elimina (`Appointment.client` è PROTECT), si svuota.
  In una transazione, col lock del salone: via note, allegati, schede tecniche, foto,
  firme e moduli, dichiarazione di salute con le revisioni, preferenze e registro dei
  consensi, codici d'accesso, lista d'attesa, gli eventi in uscita già scritti su di
  lei, l'abbinamento con Treatwell; svuotati nome, numero, email, compleanno,
  etichette, lista nera, note degli appuntamenti, indirizzo degli ordini online,
  nome sulle gift card, «torna indietro» delle sue visite; tolti nome e numero dal
  registro attività. Restano visite, vendite, carte, fedeltà e statistiche su una
  scheda archiviata di nome «Dati cancellati», con `erased_at`. Le tabelle legate
  alla cliente stanno in uno di due elenchi, `DELETED` o `KEPT`: un test lo pretende
  anche per quelle nuove. Il consenso marketing è tolto prima del numero, così
  Yourang riceve la revoca; il contatto su Yourang va eliminato là a mano, e finché
  c'è la sincronizzazione lo riconosce dall'id e non lo riporta in rubrica. La carta
  salvata si toglie da Stripe (`Customer.delete`) dopo la transazione: se Stripe non
  risponde resta `stripe_customer_id`, e ripetendo la chiamata si riprova.
  Chi torna in salone ha una scheda nuova.

**Comando** `python manage.py recompute_reliability [--salon ID]`: ricalcola
l'affidabilità di tutte le schede (una query per salone, un UPDATE per
punteggio; log `client.reliability_recomputed` con `{changed}`). Da lanciare
dopo un import di visite da un altro gestionale e da programmare una volta al
giorno: un no-show di tredici mesi fa esce dalla finestra senza che nessun
gesto lo dica (la scheda aperta si corregge da sola, la lista no).

**Endpoint staff** (/api/clients)
- GET `/` (paginate) filtri: q (nome/telefono/email; un numero trova anche le
  schede senza telefono che passano da quel numero, mai le altre senza
  telefono), category_id, reliability_min/max, is_active, birthday_today
  (chi compie gli anni oggi; nati il 29/02 il 28 negli anni non bisestili). Ogni riga
  (`ClientListOut`) ha `contact` e `amount_due` (debito, null senza «vendite»).
- GET `/` accetta anche blacklisted (true/false: in lista nera o no) e is_new
  (true/false: mai venuta in salone, o già venuta); ogni riga ha `is_new`.
  Senza questi parametri l'elenco è quello di sempre.
- Ogni `ClientOut` ha anche `blacklisted`, `blacklisted_at`, `blacklist_reason`,
  `erased_at`. Le schede con i dati cancellati non sono mai nell'elenco; si aprono per
  id (dalle loro visite) e ogni scrittura risponde 409.
- POST `/{id}/blacklist` {reason?} (scope clients) → `ClientOut`: mette in lista
  nera (di nuovo: cambia solo il motivo, la data resta). DELETE `/{id}/blacklist`
  (scope clients) → `ClientOut`: la toglie.
- GET `/counts` (staff_auth) → `{active, categories: [{id, count}], birthdays_today}`:
  le schede attive, quante per etichetta e quante compiono gli anni oggi, in una risposta (la sezione Clienti), con lo
  stesso filtro per salone della lista.
- Modifica ed eliminazione di un'etichetta avvengono sotto il lock del salone,
  come il salvataggio di regole caparra e automazioni che la citano:
  un'etichetta (o una regola, o un'automazione) sparita nel frattempo è un 404.
- GET `/categories` + CRUD (scope clients). GET `/{id}` → dettaglio + computed
  {visits (giorni), total_spent, last_visit, amount_due (`sales.dues`); a
  zero/null con `stats_hidden` senza «vendite»}, `upcoming_visits` (gli appuntamenti
  ancora da fare, da oggi in poi), `dependents` (le schede attive
  che si contattano tramite lei), `reliability_basis` {no_shows,
  late_cancellations, since}. Ogni `ClientOut` ha `contact` {id, full_name,
  phone} o null. POST/PUT (scope clients, log): telefono facoltativo,
  `contact_client_id` (null sul PUT = scollega), `reliability` ignorato. Un
  numero già di un'altra scheda: 409 `archived_client_id` se archiviata (alla
  creazione; 400 in modifica), 400 {detail, phone_holder_id,
  phone_holder_name, contact_allowed} se attiva.
  DELETE (scope clients) → soft: is_active=False + log `client.deleted`; chi si
  contattava tramite lei perde il collegamento → {ok, unlinked_dependents:
  [{id, full_name, phone}]} (e un `client.updated` per ognuna).
- GET `/{id}/erasure` (solo il titolare) → {erased_at, blockers: [{code: visits | due |
  refunds | orders, count, amount}], visits, sales, credit, card_saved, on_yourang}: che
  cosa succederebbe cancellando i dati personali, e che cosa lo impedisce (appuntamenti
  aperti da oggi in poi, conti da saldare, caparre da rimborsare, ordini non conclusi).
  POST `/{id}/erasure` (solo il titolare, log `client.erased` senza nome) → {client,
  unlinked_dependents, card_left}; 409 con dei `blockers`. Non si torna indietro.
- POST `/import` {rows:[{first_name,last_name,email,phone,…,name_index}]} (scope
  clients) → upsert per telefono (poi email, poi per nome fra le schede senza
  numero, la n-esima omonima con `name_index`); le righe senza telefono entrano
  senza numero; un numero già in rubrica con un altro nome di battesimo → scheda
  senza telefono collegata a chi ha il numero (avviso). Ritorna {created,
  updated, skipped, linked, errors, warnings}. Log.
- Note: GET/POST/DELETE `/{id}/notes` (scope clients).
- Schede tecniche: GET `/{id}/sheets`, POST `/{id}/sheets` (scope clients, log).
  NESSUN endpoint update/delete (read-only dopo il salvataggio).
- GET `/{id}/history` (scope clients) → la timeline della scheda (visite con incasso,
  caparra, note e schede; vendite al banco; note e schede senza visita) e i conteggi.
  Chi vede solo alcune sedi trova anche le visite delle altre, perché la cliente è di tutto
  il salone (domani ha un appuntamento ad Africano), ma ridotte: `elsewhere: true` e un
  `appointment` con {id, location_id, location_name, start, end, status, total_duration_min,
  items: [{id, service_name, operator_name, duration_min}]}, senza prezzi, note interne,
  caparra né incasso; le vendite al banco di quelle sedi non ci sono. Note e schede sono della
  cliente e si leggono tutte, ma una nuova non si aggancia a una visita di quelle sedi (404).
  GET `/{id}/appointments` (scope clients), in forma d'agenda, ha solo le visite delle sue
  sedi e quelle senza sede.

**Tests**: import upsert, client_facts con dati minimi, immutabilità scheda
(nessuna rotta update), schede senza telefono e contatto (`test_no_phone`),
visite per giorno (`test_history_stats`), affidabilità e comando
(`test_reliability`).

---

## 5. apps/staff — operatrici, turni, assenze

**Models**
- `Operator`: salon FK, location FK "core.Location" null/blank, user OneToOne
  "accounts.User" null/blank, first_name, last_name, color (#hex), role_title char blank,
  services M2M "catalog.Service" blank related_name="operators",
  hourly_cost Decimal default 0, cycle_weeks int default 1, active bool default True, order int default 0.
  property `initials`.
- `WeeklyShift`: operator FK related_name="shifts", week_index int default 0 (< cycle_weeks),
  weekday int 0=lunedì, start_min, end_min, break_start_min null, break_end_min null,
  location FK "core.Location" null (CASCADE, related_name="weekly_shifts"): la sede in cui
  vale la riga, null = in tutte le sedi in cui lavora (com'era).
- `Absence`: operator FK related_name="absences", date_from, date_to,
  type vacation/holiday/other/sick/training/permit, note blank, start_time/end_time null
  (assenza a ore). `sick`, `training` e `permit` sono in coda: i valori di prima non
  cambiano. `holiday` è «Festività» (come l'ha sempre mostrata la dashboard: festività
  e chiusure), `permit` è «Permesso». `past_shifts` JSON null: il turno dei giorni già
  passati com'era prima dell'ultimo cambio, `{"2026-03-02": [[540, 780], …]}` (area HR).
- `ShiftOverride`: operator FK related_name="shift_overrides", date, windows JSON
  `[[start_min, end_min], …]` (vuoto = riposo), note; unico per (operator, date).
  L'orario di quel giorno al posto del pattern; senza righe vale il pattern.
  location FK "core.Location" null (CASCADE): la sede in cui lavora quel giorno (null =
  in tutte le sue sedi); nelle altre sedi quel giorno non è in turno.
- `LeaveAllowance`: operator FK related_name="leave_allowances", year, vacation_days
  Decimal null, permit_hours Decimal null; unico per (operator, year). Null o 0 =
  non gestito; un anno senza riga prende la più recente degli anni prima.
- `OperatorContract`: operator FK related_name="contracts", kind
  permanent/fixed_term/apprenticeship/part_time/freelance/other, start_date,
  end_date null, weekly_hours Decimal null, level, ccnl, gross_monthly_salary
  Decimal null, note, document (FileField sotto `staff_contracts/`, riservato:
  URL firmato), document_name.

**Service** `shift_windows(operator, date) -> list[tuple[int,int]]`:
finestre lavorabili in minuti per quella data = turno del weekday
(week_index = numero settimana ISO % cycle_weeks) meno la pausa; [] se assente
(Absence che copre la data) o senza turno. È LA funzione usata dall'agenda.
Un `ShiftOverride` della data prende il posto delle righe del pattern (assenze,
orari del centro e rapporto di lavoro valgono sopra); chi la chiama su molte
operatrici precarica `shifts`, `absences` e `shift_overrides`.
`planned_windows(operator, date)`: le stesse finestre senza togliere le assenze
(per contare ferie e permessi). Moduli: `days.py` (orario del giorno, visite
fuori turno), `hr.py` (monte, riepilogo dell'anno, contratti, malattia
mascherata), `stats.py` (KPI, `occupancy_series`).
Sedi: `shift_windows(operator, date, location=None)` e `planned_windows(…, location=None)`
(sede o id). Con la sede valgono le righe di quella sede e quelle senza sede (un orario
del giorno di un'altra sede = quel giorno lì non c'è), tagliate sugli orari della sede
(`opening_windows(salon, date, location)`: i suoi o quelli del salone). Senza sede tutte
le righe, ciascuna con gli orari della sua sede (o di quella dell'operatrice): il suo
lavoro del giorno, per HR e statistiche. Senza righe legate a una sede né orari di sede
il risultato è identico con e senza `location`, con le stesse query. La sede la passano
disponibilità (web app, dashboard, assistente vocale), conferma e spostamento di una
visita (la sua sede), viste giorno/settimana/mese dell'agenda con una sede sola,
`/roster`, `/{id}/days/{date}` e gli annunci dei posti liberi (la sede della visita, la
principale per una visita senza sede). Treatwell usa la firma senza sede.

**Endpoint** (/api/staff)
- GET `/` → operatrici attive con stato di oggi: {on_shift: bool, windows:[["09:00","13:00"]…],
  absence_type|null}, month_revenue (somma SaleLine dell'operatrice nel mese; per chi è limitato
  ad alcune sedi solo le vendite delle sue sedi e quelle senza sede, come la performance),
  today_clients (n. clienti di oggi; per chi è limitato ad alcune sedi solo le visite delle sue
  sedi e quelle senza sede, come l'incasso): i KPI stanno in `staff/stats.py`.
- CRUD operatrici (scope team, log). PUT `/{id}` {user_id, move_user: true} passa l'accesso di
  un membro da un'altra scheda del salone a questa, tutto insieme; senza `move_user`, un utente
  già collegato altrove → 400. PUT `/{id}/shifts` {shifts:[{week_index,weekday,start_min,end_min,break_start_min?,break_end_min?,location_id?}]} → sostituzione integrale del pattern (scope team).
  `location_id` (anche null = tutte le sedi) è la sede della riga; se manca la riga tiene
  la sede delle righe di quel giorno (la dashboard di prima non la manda). Sede di un altro
  salone → 404; una sede nuova non fra quelle di chi salva → 403; per un'operatrice di una
  sede sola, un'altra sede → 400. Assegnare una sede a un'operatrice con turni legati a
  un'altra sede, o con orari del giorno da oggi in poi in un'altra sede, → 400 (PUT `/{id}`,
  il messaggio dice la sede e il giorno). `WeeklyShiftOut` ha `location_id`.
  Chi vede solo alcune sedi riscrive i turni di un'operatrice che gira fra le sedi, ma
  le righe legate a una sede che non vede devono restare con lo stesso orario (pause
  tolte: 9–13 + 14–19 = 9–19 con pausa 13–14) e nella stessa sede: cambiate, spostate
  in un'altra sede o tolte → 403 (`operators.keep_shifts_elsewhere`).
  `cycle_weeks?`: la lunghezza del ciclo, quando cambia insieme ai turni (scritti
  insieme o niente). Se coi turni nuovi restano fuori visite ancora da fare che
  stavano in quelli di prima → 409 con le visite, niente salvato; `force: true`
  salva lo stesso (`days.visits_off_shift`).
- CRUD `/{id}/absences` (scope team). Se nell'assenza cadono visite ancora da fare,
  da oggi in poi, POST e PUT rispondono 409 con le visite e non salvano; con
  `force: true` salvano, e le visite restano dove sono (`days.confirm_absence`; in
  modifica contano solo quelle che non copriva già). Chi non ha lo scope team vede una
  malattia come `other` e senza nota (anche in `/`, `/roster` e in
  `/api/agenda/week`): è un dato sanitario.
- GET `/{id}/performance?months=6` → serie mensile {month, revenue, sales_count} da SaleLine (`stats.performance_series`),
  più `booked_min`, `shift_min`, `occupancy_pct` (null senza turni): minuti dei
  suoi servizi negli stati che occupano / minuti di `shift_windows`, la regola di Analisi.
  `services_count`: i servizi svolti nel mese, cioè le righe di visite chiuse fatte
  da lei (anche dentro la visita di una collega e anche senza incasso), non gli
  scontrini di `sales_count`; solo i trattamenti principali, gli aggiuntivi
  (`is_addon`) non contano; non è un dato di cassa (`stats.services_done_by_month`).
  `clients_count`: le clienti servite nel mese, ognuna una volta sola, con le visite
  di `/{id}/clients` (`stats.clients_by_month`).
  `location_id` (facoltativo): solo le vendite e le visite di quella sede e quelle senza
  sede, anche al numeratore dell'occupazione; al denominatore, per chi gira fra le sedi
  (senza sede), i suoi turni di quella sede e quelli senza sede, come Analisi per sede.
  Senza turni legati a una sede il denominatore è quello di sempre.
- Orario di un giorno (scope team): GET `/{id}/days/{date}` → {pattern_windows,
  override|null, windows, absence|null, partial_absences, out_of_team, opening,
  outside_visits, location_id}; PUT `/{id}/days/{date}` {windows:[{start_min,end_min}], note,
  force, location_id?} (vuoto = riposo); DELETE `/{id}/days/{date}` (torna il pattern); POST
  `/{id}/days/{date}/absence` {type, note, force} (assente tutto il giorno). Con
  visite da fare fuori dal nuovo orario PUT e POST rispondono 409 senza
  scrivere; con `force` scrivono e le visite restano dove sono.
  Sedi: `?location_id=` (tutti e quattro, facoltativo) è la sede della vista: pattern,
  finestre e `opening` di quella sede (403 se non è fra quelle di chi chiama). Nel corpo
  del PUT `location_id` è la sede in cui vale l'orario (null = tutte; 404 di un altro
  salone, 400 se l'operatrice è di un'altra sede); se manca resta quella che aveva, o
  per un orario nuovo `location_id` della risposta GET: nessuna senza turni legati a una
  sede (com'era), altrimenti la sede della vista o quella dei turni di quel giorno. Ogni
  visita da fare si controlla sulle finestre della sua sede. `override.location_id` e
  `outside_visits[].location_id` nella risposta. Per chi è limitato ad alcune sedi
  `outside_visits` sono solo le visite delle sue sedi e quelle senza sede (`location_q`);
  senza profilo sede tutte, anche con la sede della vista, come prima. Nel testo del 409
  di PUT e POST `/absence` le visite di un'altra sede contano, ma al posto del nome della
  cliente c'è «(altra sede)» (`days.conflict_message`). PUT e DELETE di un giorno in cui
  l'orario del giorno o una riga del pattern sono legati a una sede che chi chiama non
  vede → 403 (`days.require_day_within`): l'orario del giorno vale al posto dei turni di
  quel giorno in tutte le sedi. I giorni senza sede restano di chi ha «team», come prima.
- Area HR (scope team, la regola del costo orario): GET
  `/{id}/hr-summary?year=` → {allowance, vacation {used_days, residual_days|null,
  partial_hours}, permits {used_hours, residual_hours|null: solo le assenze `permit`,
  a ore o a giornata; le festività non scalano il monte}, sick {days,
  work_days, episodes}, by_type, history, counted_on_shifts}. Ogni assenza di `history`
  dice quanto conta (`work_days`, `hours`): i giorni già passati col turno di allora
  (`Absence.past_shifts`, scritto da `hr.keep_past_shifts` prima di cambiare turni,
  ciclo, sede o orari del centro), quelli da fare col turno di adesso. `with_shifts_now`
  {work_days, hours} = quanto conterebbe col turno di adesso, null se è lo stesso; POST
  `/{id}/absences/{aid}/recount` la riconta così (turno sbagliato, o aggiornato tardi).
  PUT `/{id}/leave-allowance/{year}` {vacation_days, permit_hours}; CRUD
  `/{id}/contracts` (PUT parziale), POST/DELETE `/{id}/contracts/{cid}/document`
  (multipart `file`: PDF, Word, JPEG/PNG).
- GET `/roster`: ogni cella ha anche `shift_override` (null = vale il pattern) e
  `location_ids` (le sedi dei suoi turni legati a una sede quel giorno, [] = nessuna in
  particolare). Con `location_id` finestre e `opening` sono quelli di quella sede.
- Sedi: elenco, `/roster` e schede seguono le sedi del membro (operatrici delle sue sedi e senza
  sede; la scheda di un'operatrice di un'altra sede è un 404, anche da orario del giorno,
  riepilogo HR, monte ferie e contratti). Chi è limitato ad alcune sedi crea operatrici solo in
  una sua sede (senza sede o in una non sua → 403), e PUT e DELETE `/{id}` toccano solo le
  operatrici delle sue sedi: quelle senza sede girano su tutte e le modifica chi le vede tutte
  (403; resta libero il solo `cycle_weeks`, che va con i turni). Spostarle fuori dalle sue sedi,
  anche in «tutte», → 403.
- GET `/{id}/clients?q=` → clienti serviti (da appuntamenti passati, `stats.served_clients`) + storico vendite.
  Di un'operatrice che gira, chi vede solo alcune sedi conta visite e speso di quelle (e quelli senza sede).
- Pubblico (no auth, tetto per IP): GET `/public/operators?salon=slug&location_id=` →
  operatrici prenotabili dall'app nella sede (`location_id` facoltativo: senza, la
  predefinita) e quelle senza sede.

**Tests**: shift_windows (turno normale, pausa, assenza, cycle_weeks=2).

---

## 6. apps/catalog — categorie servizi, servizi, pacchetti

**Models**
- `ServiceCategory`: salon FK, name_it, name_en blank, color (#hex pastello), order int.
- `Service`: salon FK, category FK, name_it, name_en blank, duration_min int, price Decimal,
  product_cost Decimal default 0, supplier_cost Decimal default 0 (per stima margine),
  active bool default True, order int default 0, is_addon bool default False.
  `is_addon` = aggiuntivo: si fa DURANTE un altro servizio (nail art durante la manicure,
  massaggio ai piedi durante la pedicure). In agenda aggiunge il prezzo, non il tempo
  (vedi §7, «Aggiuntivi»); `duration_min` resta la durata indicativa di listino (≥ 1).
  `addon_adds_time` bool default False (db_default): solo per un aggiuntivo, vero = la sua
  voce ALLUNGA la visita della sua durata (la variante «Capelli lunghi +15'»), vedi §7.
  `addon_for` M2M verso `Service` (related_name="addons", vuoto di serie): solo per un
  aggiuntivo, i servizi a cui si applica; vuoto = a tutti, come prima (vedi §7).
  `cabin` FK `Cabin` null (cabina occupata per attivo + posa del listino; un'attesa più lunga
  fra un servizio e il successivo è un buco, e la cabina è libera: `occupancy.soak_in_cabin`).
- `Cabin`: salon FK, name, quantity (postazioni, default 1), active, order, location FK
  "core.Location" null (SET_NULL). Senza sede vale per tutte le sedi (ogni visita del salone
  la occupa, com'era); con una sede la occupano solo le visite di quella sede e vincola solo
  le prenotazioni lì (una visita senza sede conta per la sede predefinita).
- `ServiceLocationOverride` (listino per sede): service FK related_name="location_overrides",
  location FK "core.Location" (CASCADE), price Decimal null, duration_min int null,
  available bool default True, cabin FK `Cabin` null (SET_NULL); unico per (service,
  location). Nessuna riga = listino del salone; prezzo/durata/cabina null = quelli del
  listino; `available` falso = in quella sede il servizio non si prenota. Lo legge l'aiuto
  unico `services.terms_for(service, location)` (`price_for`, `duration_for`,
  `available_at`, `cabin_for`): prenotazione (snapshot sulla voce), ricerca degli orari
  (durata), cabine (quale cabina occupa la voce di una visita in quella sede), listino
  pubblico, assistente vocale. La cassa prende il prezzo dalla voce della visita, già
  fissato alla prenotazione.
- `Package`: salon FK, name, description blank, price Decimal, active bool default True,
  validity_days int null (giorni per usare le sedute dalla vendita; null = senza scadenza).
- `PackageItem`: package FK related_name="items", service FK, qty int default 1
  (= sedute di quel servizio nel pacchetto).

**Endpoint** (/api/catalog)
- GET `/categories` + CRUD (scope pricing) + POST `/categories/reorder` {ids:[...]}.
- GET `/services?category_id=&active=` + CRUD (scope pricing).
  Su cambio prezzo → log `service.price_changed` con {old, new}. `is_addon` nel PUT:
  assente = invariato (come `color`), nel POST assente = falso. Lo stesso per
  `addon_adds_time`. `addon_for: [id]` (servizi del salone a cui si applica l'aggiuntivo,
  404 se uno non è del salone; [] = a tutti; nel PUT assente = invariato, nel POST assente
  = []); ogni servizio lo porta in uscita. Ogni servizio porta `location_prices: [{location_id, price|null,
  duration_min|null, available, cabin_id|null}]` (solo le sedi con un listino diverso); nel
  POST/PUT `location_prices` facoltativo: la lista completa sostituisce quella di prima (una
  sede assente torna al listino del salone per prezzo, durata e prenotabilità, una riga che
  non cambia niente non si salva), assente = invariato. `cabin_id` della riga: la cabina
  del servizio in quella sede (null = quella del servizio); ASSENTE nella riga, o sede
  assente dall'elenco = la sede tiene la cabina che aveva (la dashboard di prima non manda
  il campo). La cabina deve essere del salone (404) e della sede o di tutte le sedi (400).
  Sede di un altro salone → 404 prima di salvare il servizio; sede ripetuta → 400.
  Cambiando le righe → log `service.location_prices_changed`.
- GET `/cabins` + POST/PUT/DELETE `/cabins/{id}` (scope pricing): {name, quantity 1–50,
  active, order, location_id}. `location_id` null = tutte le sedi; nel PUT assente = invariato.
  Spostare in un'altra sede una cabina scelta per una sede nei prezzi per sede → 400.
  Eliminata una cabina, le sedi che la usavano tornano alla cabina del servizio.
- GET `/packages` + CRUD (scope pricing) — items nested nel payload
  {items:[{service_id, qty}]}, ricreati a ogni update; `validity_days` 1–3650 o null.
  Nel PUT `items` e `validity_days` assenti = invariati (null = senza scadenza).
  `on_sale` in uscita: attivo e senza servizi in archivio (`services.packages_on_sale`).
  Archiviato un servizio, i pacchetti che lo contengono non si vendono più (422 in cassa,
  fuori dal listino pubblico e dal catalogo Yourang) finché non lo si toglie o ripristina; un
  servizio solo in pausa non li ferma. Le sedute già vendute si prenotano dal banco (§7).
- Pubblici (no auth, per la web app prima del login): GET `/public/services?salon=slug&location_id=`
  → categorie ordinate con servizi attivi {id, name_it, name_en, duration_min, soak_min,
  price, is_addon, addon_adds_time, addon_for}. Prezzo e durata della sede `location_id` (facoltativo; 404
  se non è del salone), senza i servizi che lì non si prenotano; senza `location_id` quelli
  della sede su cui prenota l'app (la predefinita). GET `/public/packages?salon=slug` → {id, name, description, price,
  validity_days, items:[{service_id, name_it, name_en, soak_min, qty}]}. L'app cliente
  non prenota un aggiuntivo da solo: lo offre come «Aggiungi» dopo il servizio principale
  (solo sotto i servizi di `addon_for`, o sotto tutti se è vuoto).
- Un pacchetto venduto in cassa diventa una gift card a sedute per servizio
  (`marketing.credits.create_package_credits`, vedi §10), che scade dopo
  `validity_days` dalla vendita.

**Tests**: reorder, package con items, validità delle sedute, endpoint pubblico.

---

## 7. apps/agenda — appuntamenti, pause, disponibilità, lista d'attesa (CUORE)

**Models**
- `Appointment`: salon FK, location FK null/blank, client FK "clients.Client",
  operator FK "staff.Operator" (principale), start DateTimeField,
  status TextChoices: confirmed / checked_in / in_progress / closed / no_show / cancelled,
  deposit_status TextChoices: none / required / paid / refund_due / refunded / forfeited,
  deposit_payment_intent_id / no_show_payment_intent_id (PaymentIntent Stripe, per rimborso e idempotenza),
  deposit_amount Decimal default 0, note text blank, flexible bool default False,
  created_via dashboard/app/yourang/treatwell/import default dashboard, cancel_reason char blank,
  cancelled_late bool default False, created_at/updated_at.
  property `total_duration_min` (somma items), property `end` (start + durata),
  property `total_price`.
- `AppointmentService`: appointment FK related_name="items", service FK "catalog.Service",
  operator FK "staff.Operator" (chi esegue QUESTO servizio), duration_min int (snapshot),
  price Decimal (snapshot), order int default 0.
- `Pause`: salon FK, operator FK, start DateTimeField, duration_min int, note blank.
- `WaitlistEntry`: salon FK, client FK, service FK, operator FK null/blank (null = qualsiasi),
  location FK core.Location null/blank SET_NULL (null = qualsiasi sede, le iscrizioni di prima),
  preference TextChoices: morning / afternoon / weekend / any / exact,
  exact_days JSON default list (0=lun…6=dom), exact_time TimeField null/blank,
  status active/contacted default active, contacted_at null, created_at.

**services/** — un package, un modulo per argomento (la mappa è in
`docs/SVILUPPO.md` §1.1); si importa dal sottomodulo, la radice non ri-esporta niente.
- `availability.get_free_slots(salon, date, items, location=None) -> list[dict]`
  items = [{"service_id": int, "operator_id": int|None}] (None = qualsiasi idonea).
  Griglia da settings.AGENDA_SLOT_STEP_MIN (15'). Un orario t è valido se i servizi si
  concatenano in sequenza da t e per ciascuno esiste un'operatrice idonea
  (in `service.operators`) libera per l'intera finestra: dentro `staff.services.shift_windows`,
  senza sovrapposizioni con Appointment (status non in cancelled/no_show) né Pause.
  Ritorna [{"start": iso, "assignment": [{"service_id", "operator_id"}]}].
- `deposits.compute_deposit(salon, client, total_price) -> Decimal`:
  se client.deposit_always → prima regola attiva qualunque; altrimenti prima
  `core.DepositRule` attiva (per priority) le cui conditions matchano
  `clients.services.client_facts(client)`; pct → percentuale del totale, fixed → importo. 0 se nessuna.
- `appointments.create_appointment(salon, client, items, start, *, via, actor=None, flexible=False)`:
  transazione; rivalida che lo slot sia libero (altrimenti HttpError 409
  "Orario non più disponibile"); snapshot durata/prezzo dal servizio; operator principale =
  operatrice del primo item; calcola deposito → deposit_status required/none;
  log + emit `appointment.created` (payload: client nome/telefono/lang, servizi, start ISO, deposito).
- `freed_slots.free_slot_event(appointment)`: emit `slot.freed` {start, duration_min, operator_id,
  location, matching_waitlist: [entry_id...]} — waitlist attive compatibili per servizio+operatrice
  (mai quelle per un aggiuntivo, di chi il posto l'ha già preso o della cliente stessa della
  visita; per ogni pezzo liberato solo i servizi che quell'operatrice fa e che ci stanno con la
  durata della sede, `_services_that_fit`). Si annuncia solo il tempo dentro l'orario dell'operatrice
  quel giorno nella sede della visita (`staff.services.shift_windows` con la sede: turni di
  quella sede e senza sede, orario del giorno, assenze, orari della sede): una visita rimasta
  fuori turno dopo un «conferma comunque», o messa in una sede dove quel giorno lei non
  lavora, non libera niente.
  Un'operatrice senza nessun turno impostato resta com'era (tutta la visita).

**Aggiuntivi** (`services/addons.py`; servizi `catalog.Service.is_addon`)
- La voce (`AppointmentService`) di un aggiuntivo ha `duration_min = 0` e `soak_min = 0`:
  aggiunge il prezzo (conto, caparra, margine: niente manodopera) ma non il tempo, non
  allunga la visita e non occupa nessuno slot (né di chi la fa né nella ricerca). Le voci
  NUOVE lo sono se il servizio è un aggiuntivo; quelle già sulla visita restano come sono
  state concordate (una nail art prenotata a 15' prima del flag resta di 15').
- Si appoggia al servizio PRIMA di lei: un aggiuntivo non può essere la prima voce (422
  «Un aggiuntivo va dopo il servizio a cui si appoggia») e una visita non può essere di
  soli aggiuntivi (422 «Un aggiuntivo va insieme a un servizio»). Vale per creazione
  (dashboard, app, assistente vocale), modifica, ricerca degli orari (anche pubblica) e
  lista d'attesa (nessuna iscrizione per un aggiuntivo). Il 422 non si supera con `force`.
- Chi lo fa: l'operatrice indicata, se idonea (400 altrimenti, come ogni servizio); senza
  indicazione chi fa il servizio a cui si appoggia, se lo sa fare, altrimenti la prima idonea.
  Nessuna verifica di libertà né di turno: non occupa tempo. Ricerca e conferma scelgono
  allo stesso modo.
- Modifica (PUT): la durata di un aggiuntivo resta 0 qualunque `duration_min`/`soak_min`
  arrivi; lo 0 è ammesso solo per lui (su un altro servizio: 422).
- Spostamento: gli aggiuntivi seguono la loro colonna come ogni voce (idoneità compresa).
- Stacco (`/split`): un servizio si stacca INSIEME agli aggiuntivi che gli vengono dietro
  (le righe di chi aveva il servizio passano all'operatrice di arrivo); un aggiuntivo da
  solo no (422 «Un aggiuntivo non si stacca da solo: …»). Se servizio e aggiuntivi sono
  tutta la visita → 400 «usa Sposta». Il tempo lasciato in mezzo diventa attesa dopo
  l'ultimo servizio CON tempo prima del pezzo staccato.
- Messaggi a Yourang: l'aggiuntivo compare fra i `services` con `duration_min: 0`.
- Aggiuntivi che allungano (`addon_adds_time`): stesse regole di catena (mai da soli né in
  testa, 422), ma la voce NUOVA ha la durata del listino (della sede) e la visita si allunga.
  Senza operatrice indicata la fa chi fa il servizio a cui si appoggia, se lo sa fare
  (altrimenti un'idonea libera), cercata LIBERA per quel tempo: se è occupata subito dopo,
  l'orario non c'è (409 alla conferma). Ricerca e conferma scelgono allo stesso modo. In
  modifica lo 0 che la dashboard manda per le righe degli aggiuntivi vale «tempo del
  listino». Sulla visita la voce ha tempo ed è una voce come le altre (spostamento, stacco).
- Aggiuntivi legati ai loro servizi (`Service.addon_for`, `check_addon_targets`): un
  aggiuntivo con servizi legati si appoggia solo a loro, cioè all'ultimo servizio NON
  aggiuntivo prima di lui; sotto un altro è un 422 ««Capelli lunghi» non si aggiunge a
  «Manicure»» in creazione (dashboard, app, assistente vocale), ricerca degli orari e voci
  NUOVE di una modifica, mai superabile con `force`. Le voci già sulla visita restano;
  l'import da un altro gestionale non lo controlla. `addon_for` vuoto (di serie) = sotto
  tutti i servizi, come prima.

**Listino e cabine per sede** (`catalog.services.terms_for`, `occupancy._cabin_load`)
- Creazione e modifica (voci nuove): prezzo e durata della voce dalla sede della visita
  (`location`); senza sede, o senza riga per quella sede, il listino del salone. Le voci già
  sulla visita tengono prezzo e durata concordati.
- Un servizio `available` falso in quella sede: 400 «Servizio non disponibile in questa
  sede» in creazione, modifica (voci nuove) e ricerca degli orari; i servizi già sulla
  visita restano modificabili e spostabili.
- Ricerca degli orari (`availability.get_free_slots(..., location)`): durata della sede.
- Cabine: una cabina con sede conta solo le visite di quella sede e vincola solo le
  prenotazioni, gli spostamenti e gli stacchi lì; senza sede, come sempre, tutte. La cabina
  di una voce è quella del listino della sede della visita (`terms_for`: la cabina scelta
  per la sede, altrimenti quella del servizio; visita senza sede = quella del servizio, come
  il prezzo), in ricerca, conferma, spostamento, stacco e nel conteggio delle visite.
  `cabin_name` delle voci della visita: la cabina della sede della visita.

Gli endpoint stanno in `api/`, un modulo per risorsa (`agenda_views`, `appointments`,
`undo_routes`, `pauses`, `waitlist`, `availability`, `client_app`); la forma delle
risposte in `presenters.py`.

**Endpoint staff** (/api/agenda)
- Sedi: `/day`, `/week`, `/range`, `/day-money` senza `location_id` mostrano le sedi del membro
  (tutte se non ne ha), con `location_id` quella sede (403 se non è sua); visite e operatrici
  senza sede restano visibili. Una visita, una pausa o un'operatrice di un'altra sede è un 404
  (dettaglio, sposta, incassa, stati…); prenotare/importare in una sede non sua è un 403.
  Senza `location_id`, chi è limitato prenota, importa e cerca gli orari liberi
  (`/availability` per una visita nuova) nella sua sede se ne ha una sola, altrimenti 400 «Scegli
  la sede della visita»: una visita senza sede comparirebbe in ogni sede. Un'operatrice indicata
  in una prenotazione di una sede che non vede → 404; nell'import la riga finisce fra gli errori.
  Chi vede tutte le sedi prenota senza sede come prima.
  Ricerca, «da richiamare», pause e lista d'attesa (per sede dell'operatrice) filtrate allo stesso modo.
  In `/day-money` anche `cash_in` segue la sede della vista (le vendite di quella sede e quelle
  senza sede), come `/api/sales/today-summary` con lo stesso `location_id`.
  Con una sede sola nella vista (filtro o membro di una sede) i turni (`windows`,
  `shifts`, `capacity_min`) sono quelli di quella sede: righe di turno di un'altra sede
  escluse, orari della sede (vedi §5 «Sedi»). Disponibilità e conferma di una visita usano
  la sua sede allo stesso modo, anche la chiusura del centro per la posa finale.
- GET `/day?date=YYYY-MM-DD&location_id=` → per ogni operatrice attiva:
  {operator, windows di turno, appointments:[{...items, client{...}}], pauses, elsewhere}.
  `elsewhere`: [{start, end, location}] (HH:MM), quando l'operatrice è impegnata in una sede
  che la vista non mostra (posa compresa, mai con chi); `location` = nome della sede, null
  per chi non la vede. Senza filtro è vuoto. In `/week` sta in `shifts[]`.
- GET `/week?start=YYYY-MM-DD` → per giorno: conteggi + appuntamenti compatti.
  Ogni appuntamento compatto ha anche `location_id`, `client_note`, `client_is_new`,
  `client_blacklisted` e, per servizio, `operator_requested`.
- `AppointmentOut` (giorno, dettaglio, ogni gesto): `client.blacklisted`,
  `client_is_new` (prima del giorno della visita la cliente in salone non c'era
  mai stata: `clients.first_visit_days`), `client_note` (la nota della cliente,
  accanto alla nota interna `note`), `items[].operator_requested` (true = scelta
  dalla cliente nella web app, false = «prima disponibile» dall'app o assistente
  vocale, null = visite di prima, dashboard, sync Yourang, Treatwell, import: la
  reception clicca la colonna libera anche al telefono, quindi dalla dashboard
  l'operatrice indicata non è un segno). Un aggiuntivo senza operatrice,
  anche quello che allunga (`addon_adds_time`), prende il segno del servizio a
  cui si appoggia. Spostare, staccare, cambiare operatrice dal pannello e
  «Indietro» non cambiano `operator_requested`.
- GET `/appointments/{id}/history` (scope agenda) → `[{id, type, summary,
  actor_name, created_at, source}]` dalla più vecchia: le righe del registro
  attività con `payload.appointment_id` (o `created_id` dello stacco, o
  `appointment_ids` di «Indietro») di questa visita, filtrate come il feed dal
  vivo (`sale.*` solo con «vendite»). Con i profili sede la visita di una sede
  che chi chiama non vede è un 404, come il dettaglio.
- POST `/appointments` {client_id, items, start, flexible?} (scope agenda) → create_appointment via dashboard.
- POST `/appointments/import` {visits:[{first_name,last_name,phone,email,start,note?,
  items:[{service_id,operator_id,duration_min,price?}]}], location_id?} (scope agenda) → visite di un
  altro gestionale, già abbinate a listino e staff (`services/importer.py`). Cliente per telefono (senza
  numero: email, poi nome), creata se manca. Durata e prezzo del file; nessuna caparra e nessun evento
  verso Yourang (`created_via=import`); fuori turno o sovrapposta entra `forced`. Ritorna {created, duplicates, skipped,
  clients_created, errors, warnings}; log `appointment.imported`. È un doppione la visita della stessa cliente, alla stessa
  ora e con la stessa operatrice: con lo stesso servizio anche se poi annullata, con un altro servizio solo se ancora viva.
  E quella già importata dalla stessa riga (`Appointment.import_key`: ora, operatrice e servizio del file), ovunque sia
  finita. Se quel giorno la cliente ha già lo stesso servizio a un'altra ora si importa con un avviso in `warnings`.
- POST `/appointments/{id}/move` {start, operator_id?} (scope agenda) → rivalida slot,
  sposta (anche items stesso delta), log + emit `appointment.moved` + free_slot_event sul vecchio orario.
  La scadenza di una caparra richiesta si ricalcola sull'orario nuovo (anche con
  «Indietro» e con lo stacco del primo servizio).
  Chi riceve la visita (o il servizio staccato) ma lavora in un'altra sede → 409 «Marta lavora
  in un'altra sede: Nord», che lo staff può forzare; chi ce l'ha già la tiene, e una visita senza
  sede va a chiunque (`occupancy.ensure_works_at`). La sede della visita non cambia.
  Chi è limitato ad alcune sedi assegna solo le operatrici che vede (404), anche con la modifica
  dei servizi (PUT); resta chi è già sulla visita.
- POST `/appointments/{id}/check-in` (scope agenda) → status checked_in, log, emit `appointment.checked_in`.
- POST `/appointments/{id}/start` (scope agenda) → status in_progress.
- POST `/appointments/{id}/no-show` {reason} (scope agenda) → status no_show,
  deposit paid→forfeited, cancel_reason, log, emit `appointment.no_show`, free_slot_event.
  Con la caparra ancora «richiesta» il link di pagamento si ritira (messaggi non
  ancora partiti annullati, sessione Stripe chiusa); «Indietro» ne manda uno nuovo.
  (L'addebito Stripe dell'intero importo è responsabilità di sales: qui solo evento+stato.)
- POST `/appointments/{id}/cancel` {reason, by_client?} (scope agenda) → status cancelled.
  Di serie annulla il SALONE: nessuna penale, deposit paid→refund_due. Con `by_client: true`
  la reception registra la disdetta della cliente (al telefono, al banco: l'app sotto le ore
  minime la manda dal salone) e valgono le regole dell'app: cancelled_late = start − now <
  settings.CLIENT_MOVE_CANCEL_MIN_HOURS ore, e se late deposit paid→forfeited, altrimenti
  paid→refund_due. Resta un gesto della postazione: entra in «torna indietro».
  Con refund_due, fuori transazione si tenta il rimborso Stripe
  (sales.stripe_service.refund_deposit) e solo se riesce → refunded, altrimenti resta
  refund_due (conferma manuale: POST /appointments/{id}/deposit-refunded, scope sales).
  Lo stesso quando la visita la annulla un altro gestionale (`services.external`). Un
  rifiuto di Stripe si conta in `deposit_refunds`: il tentativo dopo ha una chiave nuova.
  Log, emit `appointment.cancelled` {…, reason, late, by_client}, free_slot_event.
- PUT `/appointments/{id}` {items?, note?} (scope agenda) → modifica trattamenti (snapshot nuovi), log.
  `items[].duration_min` da 1 a 720; 0 solo per un aggiuntivo (vedi «Aggiuntivi»).
  Se modifica o stacco liberano tempo, `slot.freed` lo annuncia come lo
  spostamento (nei match anche chi aspettava il servizio tolto o staccato). Se la
  caparra da pagare scende a 0 € diventa «nessuna», senza scadenza e con il link
  chiuso; il rilascio automatico non tocca le caparre richieste a 0 €.
- GET `/appointments/{id}/margin` (scope agenda e team: dentro c'è il costo orario) → stima margine: revenue = Σ item.price;
  supplier_cost/product_cost da Service (snapshot corrente); labor = Σ(duration/60 × operator.hourly_cost);
  → {revenue, supplier_cost, product_cost, labor_cost, margin, margin_pct}.
- CRUD `/pauses` (scope agenda).
- GET `/released` (scope agenda) → «da richiamare»: le visite liberate da sole per caparra non
  pagata negli ultimi 30 giorni, senza quelle di chi dopo il rilascio ha preso un'altra visita.
  POST `/appointments/{id}/restore` {force?} → di nuovo confermata alla stessa ora, con un termine
  e un link nuovi per la caparra (409 se il posto non è più libero: la dashboard forza e dice chi
  c'è). POST `/appointments/{id}/called-back` → «Fatto»: esce dall'elenco e resta annullata. Tutti e
  due si annullano con `/undo`: disfatto un ripristino la visita torna fra le «da richiamare», e
  alla cliente si riscrive «posto liberato» solo se la nuova conferma le era già arrivata.
- GET `/undo` (scope agenda) → i gesti che CHI CHIEDE può ancora annullare
  (`agenda.UndoEntry`, ultimi 20, finestra di 10 minuti, solo i propri).
  POST `/undo` {entry_id?} → rimette le cose com'erano (`agenda.undo.perform`):
  ripristina l'istantanea, cancella ciò che il gesto aveva creato e ferma i
  messaggi non ancora partiti (su un annullamento o un no-show la caparra da pagare
  ha un link nuovo, e il suo termine riparte); 409 se nel frattempo qualcuno ha toccato le
  stesse righe o il conto è passato in cassa. Anche per una pausa: 409 se il
  tempo che riprende è stato occupato da una visita o da un'altra pausa.
- GET `/waitlist` (scope agenda) → entries attive, e quelle contattate negli ultimi 14
  giorni (`status` contacted, `contacted_at`), con cliente/servizio (e
  `location_id`, `location_name`: null = qualsiasi sede), senza quelle di chi dopo
  l'iscrizione ha preso il posto (`waitlist.still_waiting`: una visita non annullata con
  quel servizio, l'operatrice e la sede chieste). Annullata la visita, l'iscrizione
  ricompare: lo stato non cambia. Chi vede solo alcune
  sedi vede le iscrizioni delle sue sedi e quelle per qualsiasi sede.
  POST `/waitlist/{id}/contacted` → status contacted, log; POST `/waitlist/{id}/waiting`
  → di nuovo active, e fra chi riceve `slot.freed` (404 per
  un'iscrizione di una sede che non è sua).
- GET `/availability?date=&items=<JSON>` (staff_auth) → get_free_slots. Un servizio uscito
  dal listino è un 404, salvo che la cliente l'abbia già pagato (una carta «a trattamento»
  che può spendere, `deposits.prepaid_off_list`): con `client_id` si cerca lo stesso, e POST e
  PUT `/appointments` dello staff glielo prenotano. Dall'app e dall'assistente vocale no.
  `exclude_appointment_id` (facoltativo): gli orari per spostare quella visita, con le sue
  righe al posto di `items`. Con `with_stay=true` solo quelli in cui ci sta tutta la
  permanenza: gli altri appuntamenti della cliente che POST
  `/appointments/{id}/move-stay` sposta con lei, alla stessa distanza e con le stesse
  operatrici (403 se la permanenza passa da una sede che chi chiama non vede).

**Endpoint cliente** (client_auth)
- GET `/client/appointments` → futuri e passati (compatti). I servizi hanno `name` (italiano)
  e `name_en` (vuoto se il salone non l'ha scritto); in lista d'attesa `service_name` e
  `service_name_en`, nel portafoglio `gift_service_name` e `gift_service_name_en`.
- GET `/client/availability?date=&items=<JSON urlencoded>` → get_free_slots.
- POST `/client/appointments` {items, start} → create_appointment via app;
  response include deposit_amount e deposit_status.
  Facoltativo `client_note` (max 500): la nota della cliente per il salone.
  Cliente in lista nera → 403 «Per prenotare contatta il salone» (anche POST
  `/client/waitlist`).
  Facoltativo `request_key`, come per gli incassi (`core.once.record_once`): la stessa
  richiesta con la stessa chiave ritorna la visita già creata, senza un secondo messaggio
  né un secondo link della caparra; se cambia solo `client_note` vale l'ultima; 409 se il
  resto è un altro o se la visita intanto è stata annullata. L'app la manda sempre, la
  ripete finché non ha una risposta, e prima di prenotare un altro orario controlla che
  quella rimasta senza risposta non ci sia (`screens/prenota/bookOnce.js`).
  Nella risposta, e in quella di `/move`, `confirmation_on_whatsapp`: la conferma alla
  cliente parte (`YOURANG_API_URL` c'è, il salone non è una demo, lei usa WhatsApp e non ha
  spento i promemoria). L'app lo promette solo allora.
- POST `/client/appointments/{id}/move` {start} → consentito solo se mancano ≥
  settings.CLIENT_MOVE_CANCEL_MIN_HOURS ore (altrimenti 400 con messaggio policy); rivalida slot.
- POST `/client/appointments/{id}/cancel` → stessa policy; oltre il limite → 400
  "Annullamento non consentito: contatta il salone" (la reception la registra poi con
  `by_client: true`). Non entra in «torna indietro».
- GET/POST/DELETE `/client/waitlist` {service_id, operator_id?, preference, exact_days?, exact_time?,
  location_id?}. `location_id` (facoltativo): la sede in cui la cliente vuole venire,
  controllata come per la prenotazione (`booking_location`: un'altra sede del salone
  non prenotabile online → 400, di un altro salone → 404; un servizio che in quella
  sede non si prenota → 400 «Servizio non disponibile in questa sede»,
  `occupancy._bookable_service`); senza, qualsiasi sede come prima. `slot.freed` la propone solo a chi aspetta in quella sede o in qualsiasi
  sede (una visita senza sede è della principale).
- Sede (saloni con più sedi): `location_id` facoltativo su GET `/client/availability`
  e nel corpo di POST `/client/appointments`; senza, la sede predefinita come prima.
  Una sede di un altro salone → 404; una sede che il titolare non ha reso
  prenotabile online → 400 «Questa sede non si prenota online: contatta il salone».
  Nello spostamento (`exclude_appointment_id`, `/move`) non conta: si resta sulla
  sede della visita (la principale per una visita senza sede, in ricerca e in conferma,
  anche dall'assistente vocale; la visita resta senza sede).
- Sede della visita nelle risposte (`ClientAppointmentOut.location`, anche in GET
  `/client/appointments`): `{id, name, address, phone}` solo se le sedi prenotabili
  online sono più di una (la sede della visita, la principale per una visita senza
  sede); altrimenti null. La web app la mostra in Home, Prenotazioni, Sposta e
  Annulla e la usa per «Indicazioni» e per l'evento del calendario.
- Sedi prenotabili online: `core.Location.bookable_online` (bool, falso di serie, con
  `db_default`), scritto da POST/PUT `/api/core/locations` (facoltativo: se manca resta
  com'è) e letto in `LocationOut`. La predefinita si prenota sempre; le altre solo se
  accese dal titolare (Impostazioni → Sedi). Un salone che aveva già più sedi resta
  con l'app sulla predefinita finché il titolare non ne accende un'altra. Scegliendo
  un'altra predefinita, quella di prima resta prenotabile (`bookable_online` acceso).

**Endpoint pubblici della web app** (no auth, salone per slug)
- GET `/public/locations?salon=slug` → `[{id, name, address, phone, is_default,
  opening_hours_week}]`: la predefinita per prima, poi le sedi `bookable_online`. Con
  più di una l'app chiede «Scegli la sede»; lo sa da `multi_location` di
  `/api/core/public/branding`, e senza l'elenco non prenota. `opening_hours_week` sono gli orari propri
  della sede (null = quelli del salone del branding): la Home li mostra. Tetto per IP
  come gli altri endpoint pubblici (120 ogni 5 minuti, poi 429).
- GET `/public/availability?salon=&date=&items=<JSON>&location_id=` → come
  `/client/availability` (tetto per IP); `location_id` facoltativo come sopra.

**Tests**: get_free_slots (turni+overlap+idoneità), compute_deposit (regola pct),
create_appointment collision → 409, cancel late → deposito forfeited.

---

## 8. apps/sales — checkout, POS, pagamenti, Stripe

**Models**
- `Sale`: salon FK, location FK null/blank, kind checkout/pos, appointment OneToOne
  "agenda.Appointment" null/blank, client FK null/blank, total Decimal,
  deposit_deducted Decimal default 0, amount_due Decimal default 0 (quanto la
  cliente deve ancora: 0 = saldato), created_by FK user null, created_at.
  Conto unico: le altre visite chiuse con la vendita la puntano con
  `Appointment.paid_in_sale` (related_name `covered_appointments`).
- `SaleLine`: sale FK related_name="lines", operator FK "staff.Operator" null/blank,
  line_type service/product/gift_card/package, service FK null, product FK "inventory.Product" null,
  gift_card FK "marketing.GiftCard" null (venduta), package FK "catalog.Package" null
  (venduto), qty int default 1, unit_price Decimal,
  discount_pct int default 0, is_gift bool default False, amount Decimal
  (= qty×unit_price×(1−discount/100), 0 se is_gift).
- `Payment`: sale FK related_name="payments", method cash/card/other/gift_card,
  amount Decimal, gift_card FK null (usata come pagamento), created_at (quando è
  arrivato il denaro: al conto la data della vendita, per un saldo il giorno del saldo),
  location FK null (la sede che ha incassato un saldo, quando non è quella della vendita).
- `CashAdjustment` (movimento di cassa manuale del titolare): salon FK, location FK
  null, day Date (il giorno di cassa, nel fuso del salone), amount Decimal (+ entrato,
  − uscito), method cash/card/transfer/other, reason, created_by FK user null,
  created_at. Non si modifica né si cancella.
- `CashCorrection` (registro delle rettifiche, append-only): salon FK, kind
  payments/movement, sale FK null (SET_NULL: resta se la vendita si annulla),
  adjustment FK null, before/after JSON, reason, actor FK user null, actor_name,
  created_at.
- `SaleRefund` (rimborso di una vendita in un giorno successivo: denaro che ESCE dalla
  cassa del giorno del rimborso, la vendita resta nel suo): salon FK, sale FK null
  (SET_NULL, related_name `refunds`), location FK null (la sede della vendita, copiata),
  key (unica per salone), amount Decimal (positivo = uscito), method, reason,
  created_by FK user null, created_at (il giorno di cassa in cui conta).

**Servizi**
- `finalize_sale(..., allow_due=False)` core condiviso checkout/POS, in transazione:
  calcola amounts; total = Σ amounts; per gift_card in pagamento →
  `marketing.gift_cards.redeem_gift_card(salon, code, amount)` (import nella funzione;
  con `sessions` > 1 nel pagamento anche `sessions=`);
  valida Σ payments == total − deposit_deducted (tolleranza 0.01, altrimenti 422
  "I pagamenti non corrispondono al totale"). Con `allow_due` e una cliente i
  pagamenti possono essere meno del dovuto: la differenza va in `amount_due`; più
  del dovuto → 422 "I pagamenti superano il totale da pagare"; senza cliente →
  422 "Per lasciare un conto da saldare scegli la cliente". Crea Sale/lines/payments
  (i pagamenti con la data della vendita);
  righe product (anche is_gift) → `inventory.services.deduct_stock_for_sale(sale)`;
  righe gift_card vendute → `marketing.gift_cards.create_gift_card(...)` (con
  `gift_service_id` e `sessions` è una carta «a trattamento»; `kind` gift | prepaid,
  con prepaid la destinataria è la cliente stessa e serve la cliente);
  righe package (`package_id`, del salone e in vendita: 422 se disattivato o con un
  servizio in archivio, che si nomina; prezzo di default quello del pacchetto, sconto e
  omaggio ammessi, qty spezzata in righe da 1, serve la cliente) →
  `marketing.credits.create_package_credits(salon, package, client, amount=line.amount,
  sale, line, paid_method=<primo metodo>, actor)`: le sedute della cliente;
  `marketing.loyalty.accrue_loyalty(sale)`; log `sale.created`.
- `settle_sale(salon, sale_id, payments, location=None)`: lock del salone, poi della
  vendita; aggiunge i pagamenti con la data di adesso e riduce `amount_due` (400 se già
  saldato, 422 se si paga più di quanto resta); log `sale.settled`. `location` = la
  sede che incassa: se non è quella della vendita resta scritta sul pagamento
  (`Payment.location`), e il denaro sta nella cassa di lì.
- `voiding.void_sale(salon, sale_id)`: annulla un conto chiuso per sbaglio. Lock
  del salone, poi della vendita; 422 con il motivo di `void_blocker(sale)` se il
  conto ha caparra, buono, gift card/pacchetti/Exclusive Card già usati o
  modificati, o pagamento con gift card (o è caparra / addebito no-show). Le carte
  emesse intatte si annullano con `cancel_gift_card` (una annullata a mano prima, e
  mai usata, non blocca: resta com'è), l'iscrizione Exclusive
  torna com'era (solo se è l'ultima operazione). Rimette a magazzino gli scarichi
  della vendita (movimento «adjustment»), `marketing.loyalty.reverse_loyalty`,
  le visite chiuse (`appointment` e `paid_in_sale`) tornano `in_progress`
  (`confirmed` se devono ancora cominciare) e
  visibili in agenda (log `appointment.reopened`); log `sale.voided` con righe e
  pagamenti, poi la vendita si cancella.
- `refunds.refund_sale(salon, sale_id, amount, method, key, reason)`: rimborso in un
  giorno successivo a quello della vendita (oggi: ordini del negozio online, §13d).
  Lock del salone, poi della vendita; la vendita e i suoi pagamenti restano; merce a
  magazzino (movimento «adjustment» col motivo), `reverse_loyalty`, `SaleRefund` con la
  data di adesso, log `sale.refunded`. Stessa `key` → ritorna il rimborso già scritto;
  importo ≤ 0 o più alto di quanto la vendita ha incassato → 422.
  `refunds.same_cash_day(sale)`: la vendita è del giorno di cassa di adesso.
- `reports.cash_movements(salon, start, end, location_ids=None)`: il denaro entra quando
  arriva, e dove arriva (`reports.paid_in`: la sede del pagamento, altrimenti quella
  della vendita). `due_left` = parte delle vendite del periodo non entrata in quella
  cassa nel periodo (dovuto ancora aperto + saldi arrivati dopo o in un'altra sede),
  `settled` = pagamenti del periodo per vendite di prima o di un'altra sede,
  `written_off` = abbuoni sulle vendite del periodo,
  `gift_card_redeemed` = pagamenti con gift card del periodo,
  `package_sold`, `adjustments` = movimenti di cassa manuali dei giorni del periodo
  (`CashAdjustment`, voce «Rettifiche»), `sale_refunded` = rimborsi del periodo su
  vendite di prima (`SaleRefund`). Lo usano il riepilogo di oggi e i KPI degli insight
  (`cash_in` = venduto + caparre incassate − gift card − caparre detratte
  − caparre restituite − due_left − written_off + settled + adjustments
  − sale_refunded, lo stesso numero nella Cassa del giorno e in Analisi).
- `corrections.correct_payments(salon, sale_id, payments, reason, payment_ids=None)`:
  lock del salone, poi della vendita; sostituisce i pagamenti cash/card/transfer/other
  `payment_ids` (di serie tutti, che devono essere dello stesso giorno e della stessa cassa) con
  `payments`, che devono sommare uguale (422 altrimenti, o se non cambia niente, o
  senza motivo); le righe nuove prendono l'istante di quelle vecchie, quindi la cassa
  di ogni giorno resta quella. 422 con `correction_blocker(sale)` per caparre,
  addebiti no-show e vendite degli ordini del negozio online (Stripe); le gift card
  non si toccano. `CashCorrection` + log
  `sale.payments_corrected`.
- `corrections.record_cash_movement(salon, amount, method, reason, day=oggi, location)`:
  importo ≠ 0, giorno non futuro, motivo; `CashAdjustment` + `CashCorrection` + log
  `sale.cash_movement`.
- Stripe (`stripe_service.py`): `_client()` → HttpError(503, "Stripe non configurato") se
  manca STRIPE_SECRET_KEY; `ensure_customer(client)`, `create_setup_intent(client)`,
  link di pagamento della caparra, rimborsi, `charge_full_amount(appointment)` (off-session sul
  payment method salvato; richiede consents.card_charge → altrimenti 400). È il gateway:
  tutte e sole le chiamate a Stripe. Gli eventi in arrivo da Stripe li gestisce
  `stripe_webhooks.py`, la chiusura del conto `checkout.py`, la caparra vista dalla cassa
  `deposits.py`, riepilogo e storico `reports.py`.

**Endpoint staff** (/api/sales)
- POST `/checkout/{appointment_id}` (scope sales)
  body {blocks:[{operator_id, lines:[{line_type, service_id?, product_id?, package_id?, qty,
  unit_price, discount_pct?, is_gift?, value?, recipient_name?, gift_service_id?, sessions?,
  kind?}]}], payments:[{method, amount, gift_card_code?, sessions?}], coupon_code?,
  leave_due?, write_off?, extra_appointment_ids?} →
  finalize_sale(kind=checkout, deposit_deducted = caparre ancora in cassa, allow_due=leave_due,
  write_off); con `write_off` si paga meno del dovuto e la differenza è un abbuono
  (`Sale.written_off`, niente da saldare, non è incasso; non serve la cliente);
  appuntamento → closed; emit `visit.completed` {client, services, total};
  response: sale + breakdown per operatrice.
  Già incassato (400): la visita ha la sua vendita o `paid_in_sale`.
  Conto unico: `extra_appointment_ids` (al più 10) sono altre visite della stessa
  cliente, nello stesso giorno del salone, non annullate né no-show, non già
  incassate, diverse dalla principale (altrimenti 400; 404 se non sono del salone);
  rilette sotto gli stessi lock. Le loro righe le manda il frontend nei blocchi, con
  la loro operatrice. Si detrae la somma delle caparre ancora in cassa di tutte le
  visite; l'eccedenza torna alla cliente ripartita sulle visite (la principale per
  prima) senza restituire a nessuna più di quanto ha versato. Dopo la vendita la
  principale è `closed` e le altre `closed` con `paid_in_sale` = la vendita, ognuna
  col suo `appointment.closed`. `visit.completed` è uno solo, per la visita
  principale, con i servizi di tutto il conto, e uno solo per visita: annullando il conto
  si ritira quello ancora in coda, e rifacendolo non se ne manda un altro se il primo è
  già partito (`visit_completed.py`).
- GET `/checkout/{appointment_id}/other-visits` (scope sales) → [AppointmentOut]: le
  altre visite aperte della cliente nello stesso giorno, ancora da incassare (la
  sezione «Altre visite oggi» della cassa).
- POST `/pos` (scope sales) {client_id?, blocks, payments, coupon_code?, leave_due?, write_off?} →
  finalize_sale(kind=pos). Vendita gift card dal POS: line_type gift_card con {value,
  recipient_name?} (o a trattamento: gift_service_id, sessions, kind); pacchetto:
  line_type package con {package_id}.
  `location_id?` (facoltativo, 403 se non è fra le sedi del membro): la sede della vendita; senza
  resta senza sede, com'era. Chi è limitato ad alcune sedi, senza, incassa nella sua se ne ha una
  sola, altrimenti 400 «Scegli la sede che incassa» (una vendita senza sede sta nella cassa di
  tutte); la stessa regola dell'agenda (`common.permissions.writing_location`), anche per la vendita
  di gift card, le ricariche, `mark-paid`, l'Exclusive Card e il saldo di una vendita senza sede.
  L'operatrice di una sede che non vede → 404.
- Gli incassi mandati due volte (`core.once.record_once`): POST `/pos`, `/{id}/settle`,
  `/cash-movements`, e in /api/marketing POST `/gift-cards`, `/gift-cards/{id}/top-up`,
  `/exclusive-cards/client/{id}/subscribe` accettano `request_key` (≤ 64 caratteri, scelta da
  chi manda la richiesta). La stessa richiesta con la stessa chiave ritorna quello che la
  prima ha registrato (la rete era caduta prima della risposta); con un corpo diverso, o se
  l'incasso intanto è stato annullato, 409. Un incasso rifiutato non consuma la chiave. Le
  chiavi (`core.SubmittedRequest`) si tengono 7 giorni.
- POST `/{id}/settle` (scope sales) {payments:[…], location_id?} → settle_sale; response:
  dettaglio vendita. Il debito è della cliente col salone: un conto si salda in qualunque
  sede, anche da chi non vede quella della vendita. `location_id` = la sede che incassa (403
  se non è fra quelle del membro, 400 se è chiusa); senza, quella della vendita o, per chi
  non la vede (o se è chiusa), l'unica sua (422 se ne ha più d'una).
- POST `/{id}/void` (scope sales + titolare) → void_sale; response {sale_id, total,
  reopened_appointment_ids, overlapping_appointment_ids: quelle tolte dall'agenda il cui
  posto è stato preso da un'altra cliente, che tornano `forced`}. Il dettaglio vendita porta
  `void_blocker` ("" = annullabile).
- GET `/dues?client_id=` (scope sales) → {client_id, amount_due, sales:[SaleOut]}: i
  conti da saldare della cliente, dal più vecchio.
- Sedi: storico, `/register` e `/today-summary` contano le vendite delle sedi del membro e quelle
  senza sede; una vendita di un'altra sede è un 404 (dettaglio, annullo), ma si salda. Storico,
  `/register` e `/today-summary` accettano `location_id` (facoltativo, 403 se non è sua). La
  dashboard lo manda solo con più sedi: Cassa del giorno e Storico hanno il selettore «Tutte le
  sedi / sede» («Tutte» di serie), il riepilogo di cassa dell'agenda segue la sede dell'agenda.
- GET `/` (paginate, scope sales) filtri: kind, date_from/to (data inesistente → 400), q (nome cliente), operator_id,
  due (solo i conti da saldare);
  response include KPI header {revenue, count, items_count, due_total} sul filtro corrente.
  SaleOut porta `amount_due` e `written_off` (abbuono); ogni pagamento la sua `created_at`.
- GET `/{id}` → dettaglio con righe (anche `package_id`/`package_name`), pagamenti e
  `covered_appointment_ids` (conto unico); `online_order` {id, code, status} se la
  vendita nasce da un ordine del negozio online (§13d), che dalla cassa non si
  annulla (`void_blocker`). `refunds`: i rimborsi della vendita fatti in un giorno
  successivo (come `/register`, dal primo; [] senza); una vendita rimborsata non si
  annulla più (`void_blocker` «Già rimborsata il gg/mm/aaaa…»).
- GET `/today-summary` (staff_auth) → {total, count, checkout_total, pos_total,
  gift_card_sold, package_sold, gift_card_redeemed, deposit_used, deposit_cashed,
  deposit_refunded, due_left, settled, written_off, cash_in} di oggi (il box dell'agenda): il
  venduto per data della vendita, `cash_in` il denaro arrivato oggi (vedi `cash_movements`).
- POST `/appointments/{appointment_id}/charge-no-show` (scope sales) → charge_full_amount, log.
  Solo su appuntamenti no_show; un solo addebito per appuntamento (no_show_payment_intent_id +
  idempotency key Stripe), il secondo tentativo → 409.
- POST `/client/setup-intent` (client_auth) → create_setup_intent (salvataggio carta dall'app):
  nei metadata `salon_id` e l'account firmato (`acct`), come per i pagamenti, e il
  webhook riconosce l'account allo stesso modo.
- POST `/stripe/webhook` (no auth) → firma OBBLIGATORIA (503 senza STRIPE_WEBHOOK_SECRET, 400 se non valida);
  payment_intent.succeeded con metadata.appointment_id e metadata.kind=deposit → deposit_status
  required→paid (una sola volta, importo ≥ caparra) + deposit_payment_intent_id + log;
  kind=no_show non tocca la caparra: registra la vendita della penale se la risposta
  dell'addebito si era persa (log sale.no_show_paid). I suoi rimborsi, fatti dalla
  dashboard di Stripe, stanno in `Appointment.no_show_refunds` ed escono dalla cassa del
  giorno in cui avvengono (`SaleRefund`, log `sale.no_show_refunded`);
  account.updated → lo stato dell'account del salone si rilegge da Stripe: gli eventi
  arrivano anche in disordine, e uno vecchio spegneva i pagamenti;
  `deposit.paid` ha la stessa forma online e con l'incasso al banco: i campi
  dell'appuntamento, come gli altri eventi dell'agenda, più `amount`;
  setup_intent.succeeded → salva payment_method sul cliente.
  Caparra pagata e non dovuta (`sales.unowed_payments`) → rimborso intero e una sola
  riga nel registro: `deposit.orphan_payment` (l'appuntamento non c'è più),
  `deposit.duplicate_payment` (già pagata da un altro link), `deposit.payment_ignored`
  (non più richiesta), `deposit.payment_mismatch` (meno della caparra). La riga è prima
  «in corso», poi dice l'esito; la chiamata a Stripe è fuori dalla transazione. Mentre
  un'altra consegna sta rimborsando, 503 «Rimborso della caparra in corso: riprova tra
  poco», così Stripe ritenta; una riga ferma «in corso» da più di 10 minuti si riprende
  con la stessa chiave di idempotenza.

- Rettifiche (solo il titolare, `require_owner`):
  POST `/{id}/correct-payments` {payments:[{method, amount>0}], payment_ids?, reason} →
  correct_payments; response: dettaglio vendita. POST `/cash-movements` {amount ±, method,
  reason, day?, location_id?} → CashMovementOut {id, day, amount, method, reason,
  location_id, created_by_name, created_at}. GET `/corrections` (date_from/to = giorno
  della rettifica, kind payments|movement, limit/offset) → {count, items:[{id, kind,
  sale_id, adjustment_id, day, before, after, reason, actor_name, created_at}]}.
  Il dettaglio vendita porta `correction_blocker` ("" = rettificabile) e `corrected`.
  `/today-summary` porta `adjustments` (già in `cash_in`); `/register` porta
  `adjustments`, `adjustments_by_method` e `movements` (già in `cash_in`, fuori da
  `by_method`, che resta dei soli pagamenti). Senza movimenti 0, {} e [].
  Sedi: come i pagamenti, la cassa di chi è limitato ad alcune sedi (e quella filtrata
  con `location_id`) conta i movimenti di quelle sedi e quelli senza sede.
- Rimborsi di vendite di giorni prima (`SaleRefund`): `/today-summary` porta
  `sale_refunded`; `/register` porta `sale_refunded`, `sale_refunds_by_method` e
  `refunds` [{id, sale_id, amount, method, reason, client_name, location_id,
  created_at}] (già tolti da `cash_in`, fuori da `by_method`). Senza rimborsi 0, {} e [].
  Sedi: la sede del rimborso è quella della vendita.
- Note di vendita (scope sales): GET `/notes?month=AAAA-MM`, POST `/notes` {operator_id?, amount,
  sold_on?, label?}, DELETE `/notes/{id}`. Chi è limitato ad alcune sedi vede, scrive e cancella
  le note delle operatrici delle sue sedi, di quelle senza sede e quelle senza operatrice
  (un'operatrice o una nota di un'altra sede → 404); totali calcolati sulle note che vede.

**Tests**: finalize_sale ok e mismatch pagamenti → errore; sconto/omaggio amounts;
deposito detratto; today-summary; conti da saldare e saldi (`test_dues`); conto
unico (`test_single_bill`); pacchetti, trattamenti già pagati e sedute (`test_prepaid`);
rettifiche di cassa (`test_corrections`).

---

## 9. apps/inventory — prodotti, fornitori, movimenti, ordini

**Models**
- `Supplier`: salon FK, name, email blank, phone blank, order_method email/whatsapp/pdf
  default email, address blank, vat_number blank, sdi_pec blank, notes blank.
- `ProductCategory`: salon FK, name, order int.
- `Product`: salon FK, name, sku blank, brand blank, category FK null/blank,
  usage TextChoices internal/retail/mixed, package_unit char blank (ml, pz…),
  package_qty Decimal default 1, supplier FK (obbligatorio, PROTECT),
  purchase_price Decimal default 0, purchase_discount_pct int default 0,
  sale_price Decimal default 0, vat_rate int default 22,
  stock_qty Decimal default 0 (denormalizzata, MAI modificata direttamente),
  min_threshold Decimal default 0, reorder_qty Decimal default 0, active bool default True.
  property `stock_state`: low se stock ≤ soglia, warning se ≤ soglia×1.5, ok.
- `StockMovement`: salon FK, product FK related_name="movements",
  kind TextChoices load/sale/internal_use/adjustment/transfer/return_supplier,
  qty Decimal (+ carico / − scarico), reason char blank, sale FK "sales.Sale" null/blank,
  order FK "inventory.PurchaseOrder" null/blank, invoice FileField null/blank,
  author FK user null, operator FK null, location FK "core.Location" null/SET_NULL (la sede,
  solo con le giacenze per sede accese; vuota per tutti i movimenti di prima), created_at.
- `PurchaseOrder`: salon FK, supplier FK, status draft/sent/received/partial default draft,
  sent_method blank, sent_at null, created_at. `PurchaseOrderLine`: order FK
  related_name="lines", product FK, qty_ordered Decimal, qty_received Decimal default 0.
- `StockAlertSettings` (facoltativa, una per salone): salon OneToOne, email_enabled bool
  default False, recipients JSON (email; vuoto = i titolari), updated_at.
- `InventorySettings` (facoltativa, una per salone): salon OneToOne, stock_by_location bool
  default False (db_default), updated_at. Spente = magazzino con la giacenza unica di sempre.
- `StockLevel` (solo con le giacenze per sede accese): salon FK, product FK, location FK
  (CASCADE: prima che la sede si elimini la sua merce passa alla predefinita), qty Decimal,
  min_threshold Decimal null (null = quella del prodotto), updated_at; unico (product,
  location). La somma delle righe di un prodotto è sempre `Product.stock_qty` (il totale);
  una sede senza riga ha zero.

**Servizi** — INTEGRITÀ: ogni variazione di stock passa da `apply_movement`.
- `apply_movement(product, kind, qty, *, reason="", sale=None, order=None, author=None, operator=None,
  invoice=None, location=None)`:
  transazione + `select_for_update` sul prodotto; vieta stock negativo per gli scarichi
  (HttpError 422 "Giacenza insufficiente"); crea movimento e aggiorna stock_qty con F().
  Con le giacenze per sede (letto DOPO il lock del prodotto) aggiorna anche la riga della
  sede `location` (None = la predefinita) e vieta che la sede vada sotto zero (422
  «Giacenza insufficiente a <sede>: …»); spente, `location` non conta.
- `transfer_stock(product, from_location, to_location, qty, *, reason, author, operator)`: solo con
  le giacenze per sede (422); due movimenti `transfer` (−qty partenza, +qty arrivo), totale
  invariato; log `stock.transferred`.
- `deduct_stock_for_sale(sale)`: per ogni riga product → apply_movement(kind=sale, qty=−qty,
  location=sale.location); i prodotti si bloccano prima in ordine di id (come l'accensione).
- Giacenze per sede (`locations.py`): `enable(salon)` (solo con più sedi, 422) sotto lock salone
  → prodotti: la giacenza di oggi di ogni prodotto va in una riga della sede predefinita (i
  prodotti non si riscrivono), log `stock.by_location_enabled`; `disable(salon)` cancella le
  righe (e le soglie per sede), il totale resta, log `stock.by_location_disabled`;
  `shop_stock_qty(product, location)` è la giacenza che vende il negozio online (il totale, o
  con le giacenze per sede quella della sede dell'ordine / predefinita). Segnale `pre_delete`
  su `core.Location`: la merce della sede eliminata passa alla predefinita con un
  trasferimento (non quando si elimina il salone).
- Sotto scorta (`alerts.py`): dentro apply_movement, il movimento che porta un prodotto
  ATTIVO con soglia > 0 da sopra la soglia a uguale o sotto → log `stock.low` (feed live,
  scope inventory) + emit `stock.low` {product_id, name, sku, brand, package_unit,
  stock_qty, min_threshold, reorder_qty, movement_id, movement_kind, supplier{id, name,
  email, phone}} + email al commit se `StockAlertSettings.email_enabled`. Un avviso per
  discesa (si riarma quando la giacenza torna sopra); soglia 0 → mai. Con le giacenze per
  sede l'avviso guarda prima la sede del movimento (soglia della sede se scritta, altrimenti
  quella del prodotto): «Sotto scorta a <sede>: …», log con `location`, evento con
  `location` e `total_stock_qty`; se la sede non scende, l'avviso sul totale come sempre.
  Un movimento manda al più un avviso.
- `orders.generate_draft_orders(salon, author)` (ordini ai fornitori in `orders.py`, carico da
  CSV in `csv_load.py`): prodotti attivi sotto soglia senza riga in ordini
  draft/sent → bozze raggruppate per fornitore, qty = reorder_qty (o soglia−stock se 0).

**Endpoint** (/api/inventory) — scritture scope inventory, log su tutto
- GET `/products` (paginate) filtri categoria/fornitore/brand/usage/stock_state/q;
  default ordering: sotto soglia prima. CRUD prodotti (DELETE → active=False).
  `location_id` facoltativo (solo con le giacenze per sede): stock_state e ordine guardano la
  giacenza e la scorta minima di quella sede (403 se non è fra le sedi di chi chiama).
  `ProductOut.stock_levels`: [{location_id, location_name, qty, min_threshold|null,
  stock_state}] delle sedi che chi chiama vede (vuoto con le giacenze per sede spente);
  `stock_qty` resta il totale del salone, visibile a tutti.
- PUT `/products/{id}/stock-levels/{location_id}` {min_threshold|null} → ProductOut: la scorta
  minima della sede (null = quella del prodotto); 422 se le giacenze per sede sono spente,
  403 se la sede non è di chi chiama.
- POST `/products/{id}/load` {qty, reason?, invoice?, location_id?} e POST `/products/{id}/unload`
  {qty, kind: internal_use/adjustment/transfer, reason?, operator_id?, location_id?,
  to_location_id?} → apply_movement. Con le giacenze per sede `location_id` è obbligatoria
  (422 «Scegli la sede…», 403 se non è di chi chiama) e `transfer` vuole `to_location_id`:
  → transfer_stock (ritorna il movimento in uscita). Spente, le sedi non contano e `transfer`
  scarica come sempre. Log `stock.loaded`/`stock.unloaded` con la sede nel testo, se c'è.
- POST `/load-csv` {rows:[{name|sku, qty, supplier_id?}], supplier_id?, location_id?} → carico
  multiplo (match per sku poi nome; non sovrascrive: somma); `location_id` come sopra.
- GET `/products/{id}/movements` + GET `/movements` (storico globale, paginate, filtri kind/date;
  data inesistente → 400). `location_id` facoltativo; chi è limitato ad alcune sedi vede i
  movimenti delle sue e quelli senza sede. `MovementOut.location_id`/`location_name`.
- CRUD `/suppliers` (la propagazione ai prodotti è automatica via FK).
- GET `/orders`; POST `/orders/generate` → generate_draft_orders (sul totale del salone:
  una sede scoperta quando il totale basta non genera ordini, si trasferisce la merce);
  PUT `/orders/{id}` {lines:[{id, qty_ordered}]} (la stessa riga due volte → 400 «La stessa
  riga d'ordine compare più volte»); POST `/orders/{id}/send` {method} →
  status sent + emit `supplier.order` {supplier, righe} + log;
  POST `/orders/{id}/receive` {lines:[{id, qty_received}], location_id?} → apply_movement load
  per riga (nella sede `location_id`, obbligatoria con le giacenze per sede),
  status received/partial (se discrepanze), response con discrepanze evidenziate.
- GET/PUT `/alert-settings` (solo il titolare) {email_enabled, recipients (≤5)} →
  {email_enabled, recipients, owner_emails, email_available}; spente di serie;
  indirizzo non valido → 422; log `stock.alerts_updated`.
- GET `/location-stock` (chiunque) → {enabled, locations_count, default_location_id};
  PUT `/location-stock` {enabled} (solo il titolare) → accende (`locations.enable`, 422 con una
  sede sola) o spegne (`locations.disable`).

**Tests**: apply_movement aggiorna stock e vieta negativi; generate_draft_orders raggruppa
per fornitore; receive con discrepanza → partial.

---

## 10. apps/marketing — coupon, gift card, fedeltà, comunicazioni

**Models**
- `Coupon`: salon FK, client FK "clients.Client" null/blank, code unique-per-salon
  (human_code(8)), kind percent/amount, value Decimal, origin manual/auto/loyalty,
  status active/redeemed/expired default active, expires_at null/blank,
  redeemed_at null, sale FK "sales.Sale" null/blank, created_at.
- `GiftCard`: salon FK, code (human_code(12)), initial_value, balance,
  buyer_client FK null/blank, recipient_client FK null/blank, recipient_name blank,
  payment_status paid/unpaid, paid_at null, paid_method blank,
  delivery_date null/blank, expires_at null/blank, status active/redeemed/expired, created_at.
  Trattamenti già pagati: gift_service FK null (carta «a trattamento»), kind
  gift (regalo) / prepaid (già pagato dalla cliente stessa) / package (sedute di un
  pacchetto: package FK, package_line FK alla SaleLine), sessions_total e
  sessions_left (1/1 per le carte a importo); `session_value` = saldo ÷ sedute
  rimaste per difetto, l'ultima seduta prende il resto.
- `LoyaltyProgram`: salon FK, name, type points/stamps/tiers/membership,
  earn_metric per_euro/per_visit/per_service, earn_ratio Decimal default 1,
  reward_type coupon_amount/discount_pct/free_service/free_product/gift_card,
  reward_value Decimal default 0, reward_service FK "catalog.Service" null/blank,
  threshold int, enrollment auto/request/paid default auto,
  points_expiry_months int default 0 (0 = mai), bonus JSON default dict
  ({birthday, referral, prebooking, review, double_days}): si salvano ma nessuno li
  legge (i punti non scadono), e la dashboard non li fa impostare. color (#hex),
  active bool.
- `LoyaltyAccount`: program FK related_name="accounts", client FK, points int default 0,
  joined_at. unique (program, client).
- `Communication`: salon FK, title, body, image ImageField null/blank, cta_label blank,
  cta_url blank, audience_type labels/clients, audience JSON default list
  (category ids o client ids), status draft/scheduled/sent default draft,
  scheduled_at null, sent_at null, created_at.

**Servizi**
Moduli: `codes.py` (codici e mascheramento), `coupons.py`, `gift_cards.py`, `credits.py`
(sedute dei pacchetti), `loyalty.py`, `communications.py`, `consent.py`, `wallet.py`.
- `gift_cards.create_gift_card(salon, value, *, gift_service=None, buyer_client=None,
  recipient_client=None, recipient_name="", paid=False, paid_method="", sold_by=None,
  sale=None, cash_in=True, kind="gift", sessions=1, package=None, package_line=None,
  expires_at=None)` → GiftCard (usata anche da sales). Valore fra 0 e MAX_MONEY (zero solo
  per un trattamento), sedute 1–100 e solo con `gift_service`.
- `gift_cards.redeem_gift_card(salon, code, amount, sessions=1)`: select_for_update; attiva,
  non scaduta, pagata, balance ≥ amount (altrimenti HttpError 422 con messaggio); scala
  balance, status redeemed se 0. Sulle carte a più sedute toglie `sessions` sedute e
  all'ultima azzera saldo e carta. Ritorna la card. Log `giftcard.redeemed`.
- `gift_cards.sell_gift_card(...)`: la vendita dallo staff (kind gift o prepaid; con
  `gift_service` valore = prezzo × sedute; prepaid = acquirente e destinataria la stessa
  cliente). `has_remaining_q()`: carte con saldo o con sedute di un trattamento ancora da
  fare — la regola di agenda (`spendable_gift_cards`), caparra e portafoglio.
- La «carta VIP» (`gift_cards.own_money_card(salon, client)`): la carta a importo della
  cliente ancora in uso, pagata, attiva e non scaduta. Chi ne compra un'altra per sé, dallo
  staff o in cassa, non ne ha due: il credito va su quella (`top_up_gift_card`,
  `load_onto_own_card`). Mai sulla carta premio della fedeltà (`paid_method="loyalty"`), che
  non si ricarica (422): quello che si spende con lei non dà punti. Il bonus
  (`gift_card_bonus_rules`, `add_vip_bonus`) è credito in più su ogni carta a importo
  venduta, incassata o ricaricata, contato sul denaro: non sulla parte pagata con un'altra
  gift card né su quella abbuonata. In cassa entra solo il pagato.
- `gift_cards.adjust_gift_card(salon, card, *, note, delta=None, new_balance=None, actor=None)`:
  modifica manuale del saldo di una carta a importo pagata e attiva/esaurita, senza
  vendita né pagamento; `note` obbligatoria; saldo mai sotto zero; anche
  `initial_value` si sposta di `delta`. Riga `GiftCardAdjustment` + log `giftcard.adjusted`.
  Endpoint POST `/gift-cards/{id}/adjust` {amount? (+/−) | new_balance?, note} (scope sales)
  e GET `/gift-cards/{id}/movements` → [{at, kind issued|load|use|adjust|cancel, amount,
  note, by, sale_id}] dal più vecchio (`gift_cards.gift_card_movements`; `issued` = la
  parte del valore iniziale non passata dalla cassa: carta importata, premio).
- `credits.create_package_credits(salon, *, package, client, amount, sale=None, line=None,
  paid_method="", actor=None, expires_at=None)`: una carta kind=package per servizio del
  pacchetto (sedute = qty), importo diviso in proporzione al listino, scadenza
  `validity_days` dalla vendita. La chiama la cassa per le righe «package».
- `loyalty.accrue_loyalty(sale)`: se sale.client None → no-op. Per ogni programma attivo:
  account esistente o auto-creato se enrollment=auto; accrue per earn_metric
  (per_euro: floor(pagato×ratio); per_visit: ratio; per_service: ratio×n righe servizio).
  «Pagato» = totale meno carte e pacchetti venduti, premi spesi e abbuono
  (`written_off`); le righe omaggio non sono servizi, e se il pagato è 0 niente visita;
  se points ≥ threshold → scala threshold + crea Coupon origin=loyalty
  (percent se discount_pct, altrimenti amount con value=reward_value) +
  emit `loyalty.reward` {client, program, coupon_code} + log.
  I punti dati restano scritti sulla vendita (`Sale.loyalty_points`, {id programma: punti}).
- `loyalty.reverse_loyalty(sale)` (vendita annullata o rimborsata): toglie quei punti. Un
  premio già emesso resta della cliente, quindi il saldo può andare sotto zero di quanto è
  costato (nell'app lei legge 0) e tornare in pari con le spese dopo: un conto annullato e
  rifatto non regala un secondo premio. Le vendite di prima del campo si ricalcolano con le
  regole di oggi e non scendono sotto zero.
- `coupons.validate_coupon(salon, code, client=None)` → coupon attivo non scaduto
  (e del cliente se client-bound), altrimenti HttpError 404/422.

**Endpoint staff** (/api/marketing) — scritture scope marketing, log
- CRUD `/coupons` (filtri origin/status/q) + POST `/coupons/{id}/redeem` {sale_id?} → un utilizzo.
  `max_uses`: 1 (default, monouso), N, o null = senza limite; `uses` conta gli utilizzi
  (cassa e redeem, `coupons.consume_coupon`: una UPDATE condizionata). All'ultimo
  utilizzo il coupon diventa `redeemed`; `sale_id`/`redeemed_at` sono dell'ultimo.
  In modifica `max_uses` non può scendere a quelli già fatti (422).
  Un coupon intestato si lega solo a una vendita della stessa cliente: su quella
  di un'altra, o senza cliente, 422 «Coupon riservato a un altro cliente:
  intestalo alla vendita» (come in cassa).
- GET `/gift-cards?status=&payment_status=&kind=&q=&client_id=` + KPI {sold_total,
  redeemed_total, outstanding} sulle carte filtrate (`sold_total` = quanto è stato incassato:
  le righe di vendita delle carte, ricariche comprese e bonus esclusi); `q` cerca anche
  trattamento e pacchetto. Ogni carta porta kind, sessions_total, sessions_left, session_value,
  package_id, package_name.
  POST `/gift-cards` (creazione/vendita manuale: se paid → vendita in cassa e log
  incasso) con `kind` gift | prepaid e `sessions` (1–100, solo con gift_service_id: il
  valore diventa prezzo × sedute). prepaid = acquirente e destinataria la stessa
  cliente (422 senza cliente o con due clienti diverse); package → 422 (nasce solo
  dalla vendita del pacchetto in cassa).
  POST `/gift-cards/{id}/mark-paid` {method, location_id?}. `paid_method`/`method` è uno dei metodi
  della cassa in denaro (`cash`, `card`, `transfer`, `other`; "" = non indicato), al massimo
  20 caratteri; altrimenti 422 «Metodo di pagamento non valido». Con un'altra gift card si
  paga solo dal Banco, che ne chiede il codice.
  Ogni incasso fuori dal Banco (POST `/gift-cards` pagata, `/top-up`, `/mark-paid`,
  `/exclusive-cards/client/{id}/subscribe`) prende `location_id`, la sede che incassa, con le
  regole di POST `/api/sales/pos`: 404 se non è del salone, 403 se chi chiama non la vede.
  Senza, la vendita non ha sede e conta nella cassa di tutte: con più sedi la dashboard
  manda quella attiva.
  `/subscribe` accetta anche `amount` e `expires_on`, la quota e la nuova scadenza mostrate a
  chi incassa: se intanto sono cambiate (l'ha iscritta un'altra postazione) risponde 409.
- In agenda (`appt.gifts`, `agenda.presenters._gifts_out`) ogni trattamento già pagato
  che copre un servizio della visita: {gift_card_id, code, service_id, service_name,
  balance, from_name, kind, sessions_total, sessions_left, session_value, covers_line,
  package_name, expires_at}. La caparra si calcola al netto: una carta a sedute copre una
  riga per seduta rimasta, per intero; una carta a una seduta fino al suo saldo. Fanno
  eccezione (`gift_cards.covers_line`, vero anche nell'uscita: il check-out dà alla riga il
  valore della carta) il trattamento già pagato, quello in omaggio e il «servizio omaggio»
  della fedeltà non ancora toccati: la riga è pagata anche dove il listino è più alto.
- CRUD `/loyalty-programs`; GET `/loyalty-programs/{id}/accounts` (paginate).
- CRUD `/communications`; POST `/communications/recipients` {audience_type, audience} →
  {chosen: clienti attive scelte, recipients: quelle con il consenso marketing}, senza
  scrivere niente. POST `/communications/{id}/send` {scheduled_at?, edits?} → risolve
  audience in client ids (labels → clienti con quelle categorie; consents.marketing True) →
  emit `communication.send` {title, body, cta, client_ids, langs per cliente} →
  status sent, sent_at; la risposta ha in più `recipients`, quante sono, e con zero è 422:
  la campagna resta com'era. `edits` (gli stessi campi della PUT) salva le modifiche nella
  stessa transazione dell'invio: è il modo di cambiare una programmata, che la PUT riporta
  in bozza; se l'invio è rifiutato resta programmata col testo di prima.
  Scheduled: status scheduled con scheduled_at; l'evento
  resta TRATTENUTO in outbox fino a scheduled_at e arriva a Yourang ALLA data
  (scheduled_at ≈ adesso): Yourang lo invia subito. Modificare, riprogrammare o
  eliminare una programmata ferma l'evento ancora in coda; per quello che Yourang
  può avere già ricevuto si emette `communication.cancel`
  {communication_id, outbox_event_ids, scheduled_at} (idempotente: gli id sono
  quelli degli eventi `communication.send` consegnati, cioè la loro
  Idempotency-Key «outbox-<id>»; `scheduled_at` è la data dell'invio più lontano
  che annulla, e tiene valido l'annullamento fino a lì).
- Consenso marketing cambiato (scheda cliente o app): `client.marketing_consent`
  {client_id, phone, lang, marketing}; con marketing=false Yourang toglie la
  cliente anche dagli invii che ha già in mano. Per la cliente che ha scelto
  almeno un canale (apps.consents) il payload ha in più `channels`
  {whatsapp, email, sms, phone: bool} — un canale vale se `marketing` è vero e
  il canale non è spento — e lo stesso evento parte quando cambia solo un
  canale. Senza preferenze l'evento è identico a prima. Ogni cambio del
  consenso principale finisce anche nel registro dei consensi
  (`consents.ConsentEvent`: `source` `dashboard` con l'autore dalla scheda
  cliente, `form` dal modulo contatti, `app` dall'app; vuota solo nelle righe
  scritte prima).

**Endpoint cliente**
- GET `/client/wallet` → {gift_cards (recipient o buyer, attive, non scadute; con
  `spendable`, `received`, `from_name` e, per i trattamenti già pagati, kind,
  sessions_total, sessions_left, session_value, package_name), coupons (attivi del
  cliente), loyalty:[{program, points, threshold, progress_pct}]}.
- POST `/client/gift-cards` {value, recipient_name?} → gift card unpaid
  (pagamento in salone; Stripe checkout in fase 2) → response con code.

**Tests**: redeem_gift_card (scala e blocca oltre saldo), accrue_loyalty soglia → coupon
origin=loyalty, validate_coupon scaduto, send communication → outbox event; carte a
sedute, pacchetti venduti, già pagato dallo staff, KPI e portafoglio (`test_credits`).

---

## 11. apps/automations — regole (l'esecuzione è di Yourang)

**Models**
- `Automation`: salon FK, name, event TextChoices: new_client / appointment_created /
  appointment_upcoming / visit_completed / birthday / client_inactive / no_show / slot_freed,
  offset_direction before/after default after, offset_value int default 0,
  offset_unit minutes/hours/days default hours, send_time TimeField null/blank
  (null = subito), conditions JSON default dict (formato common.conditions),
  trigger_origin yourang/webhook default yourang, webhook_token UUID auto unique,
  message_preview text blank (sincronizzata da Yourang, sola lettura),
  active bool default True, created_at/updated_at.

**Endpoint** (/api/automations) — scritture scope marketing
- GET `/` ; POST/PUT/DELETE (su create/update: log + emit `automation.updated`
  con la definizione completa — Yourang si sincronizza da qui). Create e update
  salvano sotto il lock del salone; un PUT su un'automazione eliminata nel
  frattempo → 404 «Automazione non trovata». Un anticipo (`before`) si accetta
  solo per gli eventi con una data già nota (`dated_events` del catalogo:
  `appointment_upcoming`, `birthday`), altrimenti 400: gli altri si conoscono
  quando succedono, e la regola non partirebbe mai.
- POST `/{id}/toggle` → active on/off + emit `automation.updated`.
- GET `/whatsapp-templates` → {state, templates, events, fields}: i modelli WhatsApp
  approvati su Yourang che una regola può inviare e i campi che ne riempiono i
  valori (`template_parameters`): first_name, full_name, date, time, services,
  operator, salon, location_name, location_address (la sede della visita; la
  principale per una visita senza sede). Questi due si offrono solo ai saloni con
  più sedi: con una sola l'elenco è quello di prima.
- Invio diretto (`automations.whatsapp.run`, comando `run_automations` ogni 5 minuti): una regola con
  modello parte per `appointment_created`, `appointment_upcoming` e `visit_completed`. «Appuntamento
  creato» vale solo per le visite prese qui (banco, app, assistente vocale): quelle importate da un file,
  arrivate da Treatwell o prenotate su Yourang la conferma l'hanno già avuta
  (`agenda.services.messages.confirmed_elsewhere`). Il promemoria e il «dopo la visita» valgono per tutte.
  Con `send_time` il messaggio parte a quell'ora del giorno in cui cade l'anticipo o il ritardo, contato sul
  calendario del salone: «1 giorno prima, 10:00» è la vigilia alle 10 per ogni visita del giorno dopo. Un
  promemoria non cade mai a visita cominciata (piuttosto alla stessa ora del giorno prima), un messaggio
  «dopo» mai prima dell'evento, e un ritardo in ore o minuti passa sempre per intero.
  Un giro saltato (server fermo, rilascio) si recupera entro due ore, un «dopo la visita» entro 24. Anche
  un promemoria per un altro giorno entro 24, ma dalle 8 alle 21 e solo se la visita non è cambiata da
  quando doveva partire: chi ha prenotato un'ora fa per domani lo sa già.
- GET `/events-catalog` (static): [{value, label_it, label_en}] per gli event sopra +
  operatori cmp disponibili + campi filtro standard (reliability, categories, total_spent,
  visits, noshow_count) + `dated_events` (i soli eventi con «prima») — serve al costruttore UI.
- POST `/hook/{webhook_token}` (no auth): trigger esterno → log `automation.triggered` +
  emit `automation.triggered` {automation_id, payload ricevuto}. Token sconosciuto → 404.
  L'URL endpoint mostrato in dashboard (sola lettura) è `/api/automations/hook/<token>`.

**Tests**: CRUD + toggle emette outbox; webhook con token valido/invalido.

---

## 12. apps/insights — KPI e analisi (permesso insights)

Nessun modello. Tutti gli endpoint: `require_scope(ctx, "insights")` (il titolare li ha
sempre); con i profili sede i numeri sono quelli delle sedi del membro (`location_scope`).
Periodi: `period=month|quarter|year` (+ opzionale `date=` ancora, default oggi) →
helper `periods.period_range(period, date)` → (start, end).

**Endpoint** (/api/insights)
- GET `/kpis?period=` → {
  revenue (Σ Sale.total), sales_count, avg_ticket,
  retail_revenue (Σ SaleLine product), appointments_count (closed),
  noshow_rate, cancel_rate (su appuntamenti del periodo),
  occupancy_pct (minuti prenotati closed+confirmed / minuti di turno da staff.shift_windows
  — calcolo per giorno del periodo, cap 100),
  return_rate (clienti con ≥2 appuntamenti closed nel periodo / clienti con ≥1),
  rebooking_rate (clienti con appuntamento closed nel periodo che hanno anche un
  appuntamento futuro ≥ oggi / totale), new_clients, returning_clients,
  avg_frequency (appuntamenti closed / clienti distinti),
  clients_by_category [{category, count}],
  cash_in (denaro entrato, regola di `sales.reports.cash_movements`), con le voci
  deposit_cashed, deposit_used, gift_card_redeemed, due_left, settled, written_off,
  adjustments (movimenti di cassa manuali del titolare, già dentro `cash_in` come nella
  Cassa del giorno) e sale_refunded (rimborsi del periodo su vendite di periodi prima,
  già tolti da `cash_in`; il venduto del periodo del pagamento non cambia) }.
  Ogni KPI fallito per dati mancanti → 0, mai errore.
- GET `/revenue-series?period=&granularity=day|week|month` → [{date, revenue, sales_count}] (sales_count = passaggi in cassa, senza le caparre).
- GET `/revenue-by-category?period=` → [{kind, category, category_en, revenue}]: righe service
  via service.category (`kind` service, category = name_it; tutte, anche a zero), righe product →
  "Prodotti" (sempre), poi solo se non sono zero "Gift card", "Pacchetti", "Exclusive Card"
  (`kind` = line_type) e "Altro" (`kind` other: servizi eliminati o senza categoria, mancate
  presentazioni, spedizioni). Stessa base dei KPI, senza le caparre: la somma è `revenue`.
- GET `/occupancy-by-weekday?period=` → [{weekday 0-6, occupancy_pct}].
- GET `/services?period=` (anche `date_from`/`date_to`, `location_id`) → {total, revenue,
  by_operator:[{operator_id, name, count, revenue}], by_service:[{service_id, name_it,
  name_en, category, count, revenue}]}: i servizi svolti nel periodo (righe di visite
  chiuse che cominciano nel periodo, anche senza incasso, dei soli trattamenti principali:
  gli aggiuntivi `is_addon` non contano) per operatrice e per servizio, dal più svolto;
  `revenue` = venduto delle righe servizio delle vendite del periodo, aggiuntivi compresi
  (la regola di «Per categoria»: un servizio venduto al banco, o un aggiuntivo, ha venduto
  e nessun svolto).
- GET `/payment-methods?period=` (anche `date_from`/`date_to`, `location_id`) → {methods:[{method
  cash|card|transfer|other|gift_card, payments, adjustments, refunds, net}], payments,
  adjustments, refunds, gift_card_redeemed, cash_in}: il denaro del periodo metodo per metodo
  con la regola della Cassa del giorno (`sales.reports.method_totals`): pagamenti arrivati
  nel periodo (saldi e caparre compresi), rettifiche del titolare, rimborsi (caparre e
  vendite di prima), `net` = payments + adjustments − refunds; solo i metodi con qualcosa.
  `cash_in` = somma dei `net` senza le gift card (denaro già incassato alla vendita della
  carta): lo stesso «Incassato» della Cassa e dei KPI. Per un giorno, i `payments` sono il
  `by_method` della Cassa di quel giorno.
- Sedi: ogni endpoint accetta `location_id` (facoltativo): i dati di quella sede più quelli senza
  sede (la regola dell'agenda); l'occupazione è quella della squadra della sede (operatrici della
  sede o senza sede), e di chi gira fra le sedi contano i turni di quelle sedi e quelli senza
  sede (`shift_windows` con la sede, come nell'agenda della sede: turni per sede, §5). Senza, i
  numeri di tutto il salone (identici a prima) o delle sedi del membro
  se ne ha di assegnate; una sede non sua → 403.
- GET `/by-location?period=` (scope insights) → {locations:[{location_id, name, revenue, cash_in,
  sales_count, avg_ticket, appointments_count, noshow_rate, occupancy_pct, new_clients}],
  unassigned:{revenue, sales_count, appointments_count}}: una riga per sede (le sedi del membro),
  ognuna con la regola del filtro; `unassigned` quantifica i dati senza sede contati in ogni riga.
- POST `/ask` {question} → HttpError(501, "Chiedi a Youty sarà disponibile nella fase 2").

**Tests**: period_range; kpis su dataset minimo (1 vendita, 1 appuntamento) senza eccezioni.

---

## 13a. apps/integrations — Yourang (OAuth diretto)

Il portale è il client OAuth di Yourang (OIDC + PKCE, vedi DEPLOY.md §8): token
del salone cifrati sulla connessione, segreto del webhook per salone.
- GET `/yourang/oauth/start` (staff, titolare) e GET `/yourang/oauth/login/start`
  (pubblico) → `{authorize_url, nonce}`. Lo `state` sta a database con il verifier
  PKCE (e, per il collegamento, salone e utente); il `nonce` (HMAC dello state)
  resta nel sessionStorage della finestra che avvia il flusso. Se Yourang non
  risponde (discovery) → 503 «Yourang non risponde: riprova tra qualche minuto»,
  senza salvare lo state; a ogni avvio si cancellano gli state scaduti.
  `/login/start` ha un tetto per IP: 30 avvii ogni 15 minuti, poi 429.
- POST `/yourang/oauth/exchange` `{code, state, nonce}`: il `nonce` si controlla
  prima di consumare lo state; senza, o non valido → 400. State sconosciuto,
  già usato o più vecchio di 10 minuti → 400. Il modo lo decide lo state (con
  salone → collegamento, senza → accesso), non la richiesta. Salone già collegato
  a un'altra organizzazione (o organizzazione già di un altro salone) → 409
  «scollegalo prima». `connect` → `{mode, status}` (webhook registrato di nuovo,
  prima sync in background); `login` → `{mode, session}`.
- Un'organizzazione Yourang si collega a UN salone. Per un solo numero WhatsApp e
  un solo assistente su più centri, i centri sono sedi dello stesso salone
  (`core.Location`, *Impostazioni → Sedi*; per l'app e l'assistente
  `bookable_online`), non saloni separati: un salone a sé (profilo Master,
  `switch-salon`) richiede un'organizzazione Yourang propria (altrimenti 409 sopra),
  quindi un altro numero e un altro assistente. Vedi DEPLOY.md («Un nuovo centro
  dello stesso titolare»).
- «Accedi con Yourang» collega da solo un salone solo se chi entra ne è il
  titolare ed è l'unico suo senza connessione; su un'org già collegata non
  ridefinisce la connessione, salvo rimetterla in piedi se è senza token o in
  errore.
- GET `/yourang/status` → `{connected, status, connected_at, last_sync_at, scope,
  yourang_org_id, last_error}`; `last_error` "" se l'ultima sync è andata bene.
- Contatti ↔ clienti (webhook `contact.*` e giro orario): sulla scheda già collegata si
  scrivono cognome ed email solo se sono cambiati DAVVERO su Yourang rispetto all'ultimo
  valore visto (`YourangContactSync`), con una riga `client.updated`; quello che il salone
  o la cliente correggono qui resta. Al primo collegamento si riempiono solo i campi
  vuoti. Le modifiche fatte qui non salgono su Yourang.
- Webhook in ingresso: firma col segreto del salone dell'`organization_id`;
  `contact.*` con `resource_id` riconcilia solo quel contatto. Gli annullamenti
  e gli spostamenti arrivati DA Yourang non vengono rimandati a Yourang come
  `appointment.cancelled`/`appointment.moved`; il posto che liberano va alla
  lista d'attesa (`slot.freed`), come per una visita cambiata su Treatwell
  (`agenda.services.external`).
- Assistente vocale (prenotazioni al telefono, `voice.py`): l'agente Yourang usa
  tre strumenti esterni con `Authorization: Bearer <chiave del salone>` (a
  database solo l'sha256, `Salon.voice_api_key_hash`; chiave assente o sbagliata
  → 401). GET `/voice/services` → `[{id, name, category, duration_min, price, addon,
  addon_for?}]` (il listino pubblico; `addon` = aggiuntivo, che non si prenota da solo, e
  solo per gli aggiuntivi `addon_for`: gli id dei servizi a cui si applicano, vuoto = a
  tutti, come `Service.addon_for`); GET `/voice/availability?date=YYYY-MM-DD&services=12,15`
  (`&customer_phone=` facoltativo) → `{success, date, date_label, times: ["HH:MM"]}`
  (gli orari dell'app, sede predefinita). Clienti nuove (nessuna visita dal
  numero, come la regola caparra «Prima visita»): i servizi che il salone ha
  spuntato in `Operator.new_client_services` (scheda operatrice, PUT
  `/api/staff/{id}` `new_client_service_ids`) si cercano e si prenotano solo fra
  quelle operatrici, se attive e idonee; GET `/voice/appointments` risponde anche
  `is_new_client`. POST `/voice/appointments` `{date, time, services, customer_name,
  customer_phone, notes}` → `{success, appointment_id, date, date_label, time,
  services, deposit_amount}`. Cliente trovata o creata dal telefono, prenotazione
  con `create_appointment` (`created_via=yourang`, caparra, conferma). Esiti per
  l'agente sempre 200: `{success: false, error: "unavailable", message,
  alternatives}` o `error: "invalid_request"`. Lo stesso orario ripetuto entro 10
  minuti restituisce l'appuntamento già creato. Chiave: GET `/voice/key` →
  `{active, created_at}`, POST → `{key, created_at}` (in chiaro una volta sola,
  la precedente smette di valere), DELETE la revoca; solo titolare.
  Prenotazione per una cliente in lista nera → `success: false, error:
  "not_allowed"` con un messaggio cortese (contattare il salone). Conta la
  cliente per cui si prenota: con il numero della mamma e il nome della figlia
  che si contatta tramite lei, la scheda della figlia. Una scheda archiviata
  torna attiva con la prenotazione (`client.updated`); se il nome è di un'altra
  persona resta archiviata e il salone riceve `client.reactivation_requested`
  (`clients/archived.py`, lo stesso per gli eventi di Yourang e per le
  prenotazioni di Treatwell). `notes` resta
  nella nota interna; `client_note` (facoltativa) va in
  `Appointment.client_note`; le operatrici le trova la ricerca
  (`operator_requested: false`).
- L'assistente si installa da solo al collegamento di Yourang (e a ogni ricollegamento),
  tranne quando l'ha spento il salone: DELETE `/voice/assistant` lo segna
  (`Salon.voice_switched_off`, `switched_off` in GET `/voice/assistant`), e resta spento
  finché non lo si riattiva con POST `/voice/assistant`. DELETE `/yourang/connection`
  (titolare) lo toglie: chiave revocata e strumenti via da Yourang.
- Assistente e sedi: le sedi dell'assistente sono quelle della web app
  (`online_locations`: la principale e le sedi `bookable_online`); una sede che
  il titolare non ha aperto alle prenotazioni non si conta, non si elenca e non
  si prenota (nominata dalla cliente → `invalid_request` con l'elenco giusto,
  anche quando la sede aperta è una sola). Con più sedi prenotabili si installa
  anche `list_locations` (GET
  `/voice/locations` → `{success, locations: [{name, address, phone, main}]}`) e
  `list_services`, `check_availability`, `create_appointment` ricevono `location`
  facoltativo (il nome della sede; basta un pezzo del nome o dell'indirizzo se
  indica una sede sola, altrimenti `invalid_request` con l'elenco). `list_services`
  risponde con prezzi, durate e servizi del listino di quella sede («Listino e
  cabine per sede», `terms_for`). Senza, la sede principale come prima; le risposte di disponibilità, prenotazione e appuntamenti
  dicono anche `location` (solo con più sedi). Spostare resta nella sede della
  visita. Con una sede prenotabile sola strumenti e risposte sono quelli di prima. Gli
  strumenti già installati su Yourang non si aggiornano da soli: GET
  `/voice/assistant` risponde `tools_outdated: true` se il salone ha più sedi
  prenotabili e gli strumenti sono di quando ne aveva una (`YourangConnection.voice_locations`);
  POST `/voice/assistant` (Reinstalla) li aggiorna, e intanto l'agente prenota
  nella principale.

## 13b. apps/treatwell — collegamento con Treatwell Pro (plugin Chrome)

Treatwell non ha API pubbliche: le chiamate le esegue il plugin Chrome «YouRang
Collegamento Agenda» dal browser della reception, una alla volta, su richiesta del
portale. Il plugin sta collegato al WebSocket `/ws/treatwell` (processo ASGI,
`config/asgi.py`; protocollo nel docstring di `apps/treatwell/consumers.py`) e
riceve al benvenuto la configurazione di `plugin_config.py`. Tutta la logica di
Treatwell è qui, in `driver.py`: prenota/sposta/disdici, recupero, import.
Le modifiche annunciate sul canale in tempo reale di Treatwell arrivano grezze e
le applica `inbound.py` (ORM come la sync Yourang: niente caparre né messaggi,
`created_via = "treatwell"`); le operazioni nascono in `outbound.py` (differenza fra
la visita e l'ultimo stato visto su Treatwell, una sola aperta per visita).
Abbinamenti in `ExternalRef` (sorgente «treatwell», tipi operatrice/servizio/cliente).
Multi-salone: il salone è quello della chiave del plugin; la venue di Treatwell si
fissa al primo collegamento e non può servire due saloni, né due sedi dello stesso.
Scollegare il plugin (o collegarne un altro) vale da subito, anche per il lavoro in corso.

**Da Treatwell all'agenda.** Una prenotazione di là entra confermata, anche sopra
altre visite. Se è già in agenda (stessa cliente, stessa operatrice, stesso inizio) si
collega e non se ne crea un'altra. Da lì la visita segue orario, operatrice, servizio e
durata; se la stessa visita è cambiata anche qui vale l'ultima modifica. Quello che qui
non si può scrivere (un'operatrice non abbinata, un servizio della visita passato a un
altro giorno) aspetta e si riprova a ogni notizia, e intanto là non si rimette com'era.
Una disdetta di là annulla la visita quando non ne resta attivo nessun servizio; se poi
là torna attiva torna attiva anche qui. Dal check-in in poi, e se l'ha annullata il
salone, la visita non segue più. I posti liberati si annunciano alla lista d'attesa e i
messaggi ancora trattenuti si ritirano; alla cliente non si scrive niente. A ogni
ritorno del plugin (connessione, login, canale) e comunque ogni quarto d'ora si legge
che cosa è cambiato dall'ultima lettura; dopo più di tre ore si rilegge l'agenda dei 91
giorni seguenti, sei mesi la prima volta e con «resync».

**Dall'agenda a Treatwell** (a scritture accese). Prenotazioni, spostamenti e
disdette partono in pochi secondi. Una visita con più servizi si scrive tutta o
niente. Un'operazione interrotta riparte da ciò che ha già scritto, e prima di
prenotare guarda se là la prenotazione c'è. I tentativi sono 5, con attese crescenti; col
plugin scollegato o senza login si aspetta senza consumarne. Poi l'operazione resta
«non riuscita» e lo dice il registro. All'accensione passano anche le visite future
già prese qui che là non ci sono; gli spostamenti e le disdette fatti qui a scritture
spente no. Una visita annullata qui per sbaglio e ripresa si riprenota; una annullata
di là resta a chi l'ha annullata.

**Più sedi, un collegamento per sede.** `TreatwellConnection` è FK sul salone: un
centro con due venue su Treatwell (Milano e Monza) ha due collegamenti, ognuno con
la sua chiave del plugin (un computer, o un profilo di Chrome, per sede), la sua
venue, la sua sede, il suo abbinamento (sorgente `ref_source`: «treatwell» per il
primo, `treatwell:<codice>` per gli altri: su Treatwell operatrici, servizi e
clienti hanno id per venue), la sua coda e le sue scritture, spente di serie. Le
righe del primo collegamento (visite collegate, operazioni) restano con
`connection` vuota, come prima. Vincoli: una sede un collegamento, al più un
collegamento senza sede per salone, un solo primo collegamento. Un secondo
collegamento si crea solo con più sedi e solo se ogni collegamento ha già la sua
sede (con più collegamenti «tutte le sedi» non si può). Entrano nella sede del
collegamento le prenotazioni della sua venue; escono verso la sua venue solo le
visite della sua sede (`mapping.serves`); il plugin di una sede esegue solo le
operazioni della sua venue. Import, abbinamento per nome (le operatrici candidate
sono quelle della sua sede o senza sede) e controllo dei turni sono per
collegamento; il listino resta del salone (i servizi con lo stesso nome si
abbinano, non si duplicano). Una visita spostata in un'altra sede resta allineata
sulla venue di prima come sempre (nessuna disdetta automatica là: decide la
reception) e si prenota sulla venue della sede nuova. Il protocollo del plugin non
cambia; con più sedi collegate il nome del salone nel benvenuto e
in `/pair` è «salone · sede». **Il secondo collegamento va provato dal vivo con un
salone vero (login, venue, una prenotazione in ogni verso) prima di accenderne le
scritture.** Con un collegamento solo non cambia niente.

Staff (scope `integrations`). Ogni rotta del pannello accetta `?connection_id=`
(il collegamento su cui lavorare); senza, lavora sul primo del salone, o (per chi è
limitato ad alcune sedi e non ne vede la sede) sul primo che vede. Il collegamento
di una sede che chi chiama non vede → 404; di un altro salone → 404. Profili sede:
ogni scrittura (`/pairing`, DELETE `/connection`, `/connections`, `/settings`,
`/location`, `/request`, PUT `/mapping`, `/ops/{id}/retry`) segue la regola unica
`common.permissions.within_my_locations`: chi è limitato ad alcune sedi tocca solo il
collegamento di una delle sue; quello per tutte le sedi (sede vuota) solo chi le vede
tutte (403). Le letture restano come sono; senza sedi assegnate non cambia niente.
- GET `/status` → `{paired, online, treatwell_logged_in, writes_enabled, ops: {pending, blocked, failed}, last_error, …}`
  del collegamento, più `connection_id`, `primary` (il primo del salone) e
  `connections`: `[{id, primary, location_id, paired, online, treatwell_logged_in,
  writes_enabled, last_error, ops}]`, uno per sede collegata fra quelle di chi chiama.
- POST `/pairing` → `{code, expires_at}`: codice di 6 cifre per il plugin, 10 minuti, una volta sola
  (senza collegamenti, crea il primo, che vale per tutte le sedi: 403 per chi è limitato ad
  alcune sedi, come se ci sono collegamenti ma nessuno delle sedi di chi chiama).
- DELETE `/connection`: scollega il plugin (chiave revocata, scritture spente).
- POST `/connections` `{location_id}` → `StatusOut` del collegamento nuovo (scollegato,
  scritture spente): collega un'altra sede a un'altra venue. 400 con una sede sola o se
  un collegamento vale per tutte le sedi (prima si sceglie la sua sede), 409 se la sede è
  già collegata, 404 per una sede di un altro salone, 403 per una sede che chi chiama non vede.
- DELETE `/connections/{id}` → `{ok}`: toglie il collegamento di una sede aggiunta dopo la
  prima (chiave, coda e abbinamenti suoi se ne vanno; visite e Treatwell restano come sono);
  il primo → 400 (si scollega). Una sede collegata (a qualunque collegamento) non si elimina:
  prima si toglie il collegamento o lo si porta su un'altra sede.
- PUT `/settings` `{writes_enabled}`: accese, si chiede da sé un «resync».
- PUT `/location` `{location_id}` → `StatusOut` (con `location_id`): la sede del
  salone che corrisponde al salone su Treatwell. Le prenotazioni prese là arrivano
  in quella sede; da qui là si prenotano solo le visite di quella sede (con la
  principale, anche quelle senza sede); le visite già su Treatwell restano allineate
  (spostamenti e disdette), nessuna si disdice per il cambio di sede. `null` (il
  valore di chi era già collegato) = come prima: arrivi nella principale, verso
  Treatwell le visite di tutte le sedi. Chi è limitato ad alcune sedi la sposta solo
  fra le sue (da una sua a una sua; `null` o una sede che non vede → 403). Le
  operatrici importate da Treatwell
  prendono la sede scelta. 404 per una sede di un altro salone. Con più sedi collegate
  `null` → 400 e una sede già collegata → 409.
- POST `/request` `{what: "import" | "catalog" | "resync"}`: si serve appena il plugin è
  collegato, e si toglie solo quando è riuscita (dopo 5 errori si lascia, e lo dice
  `last_error`). «resync» rilegge l'agenda dei prossimi sei mesi e, a scritture accese, ritenta
  le operazioni non riuscite e scrive le visite che là mancano.
- GET/PUT `/mapping`: operatrici e servizi di Treatwell e a cosa corrispondono (`null` = non
  abbinato; un abbinamento tolto a mano non torna da solo). Salvato, ripartono le
  operazioni ferme ed entrano le prenotazioni rimaste fuori.
- GET `/ops`, POST `/ops/{id}/retry` (409 a scritture spente o plugin scollegato).

Pubblico (con tetto per IP): POST `/pair` `{code}` → `{key, salon_id, salon_name, ws_url}`
(`salon_name` «salone · sede» con più sedi collegate).
Eventi nel registro attività: `treatwell.conflict`, `treatwell.failed` (feed live: scope `agenda`), `integration.treatwell`.

## 13c. apps/consents — moduli firmati, consenso informato, salute, preferenze marketing

Si affianca a `Client.consents` senza cambiarne il significato: il flag
`marketing` resta il consenso principale (il cancello di audience, automazioni e
Yourang), `privacy` il flag della scheda. Nessun modulo configurato e nessuna
preferenza = nessun cambiamento: niente avvisi, niente da firmare, ogni canale
segue il consenso principale. La web app delle clienti non cambia finché il
titolare non accende «Privacy e consensi nell'app» (`ConsentSettings`, spento di
serie): spento, il Profilo non ha la voce e gli endpoint `/client/...` rispondono
404; la dichiarazione di salute dall'app ha un interruttore suo, spento anche
quello. Il lato staff non dipende dagli interruttori.

**Models**
- `ConsentSettings` (OneToOne salone, nasce al primo salvataggio; senza riga
  valgono i default): `app_enabled` False («Privacy e consensi» nel Profilo
  dell'app: moduli da firmare col dito, firmati, canali delle promozioni),
  `app_health` False (dichiarazione di salute dall'app; vale solo con
  `app_enabled`), updated_at/by.
- `ConsentDocument`: salon, `series` (UUID comune a tutte le versioni), `version`,
  `is_current` (una sola per serie), kind privacy|informed|marketing|other,
  title/body/warnings it/en, requires_signature, is_active (falso = archiviato),
  services M2M catalog.Service (per quali trattamenti serve il consenso
  informato), content_hash (sha256 del testo), created_by, published_at.
  Una versione firmata è IMMUTABILE: cambiarne il testo crea la versione
  successiva (`documents.update_document`); servizi e archivio non sono testo e
  si cambiano sul posto.
- `ConsentSignature`: salon, client, document (la versione esatta, RESTRICT: il modulo firmato non si elimina),
  signed_at, channel tablet|app|paper|staff, lang, signature_image (PNG sotto
  `consent_signatures/`, prefisso riservato: solo URL firmato), signer_name, ip,
  user_agent, content_hash (copia di quello del modulo), actor, appointment,
  health_snapshot, revoked_at/revoked_reason/revoked_by. Non si cancella: si
  revoca. Nell'admin firme, dichiarazioni, revisioni, preferenze e registro sono
  in sola lettura e non si cancellano una per una; le portano via la cancellazione
  dei dati personali (§4) e, a cascata, l'eliminazione dall'admin del salone o di una
  cliente senza visite. Firma elettronica SEMPLICE (disegno + hash + data/ora + IP); la firma
  digitale qualificata richiede un fornitore certificato e non c'è.
- `HealthProfile` (OneToOne cliente): allergies, sensitivities,
  contraindications, medications, pregnancy ""|no|pregnant|breastfeeding,
  notes, updated_at/by/via; `HealthProfileRevision` append-only con i valori
  dopo ogni modifica, i campi cambiati, chi e da dove.
- `MarketingPreference` (client, channel whatsapp|email|sms|phone, allowed):
  nessuna riga = canale ammesso. `ConsentEvent` append-only: kind
  marketing|channel|document|privacy|reminders, channel, document, granted, at,
  source ""|dashboard|app|signature|import|form, actor, ip (solo un indirizzo
  valido), note. Ci finiscono: i consensi privacy e marketing dati alla
  creazione della scheda (dashboard, con l'autore e la nota «Scheda creata») o
  dal modulo contatti (`form`, con l'IP); ogni cambio di privacy, marketing e
  promemoria WhatsApp (`reminders`) dalla scheda (con l'autore) o dall'app;
  firme e revoche dei moduli, con il flag privacy che la firma accende o la
  revoca spegne; i cambi dei canali.

**Regole** (moduli `documents`, `signatures`, `health`, `preferences`, `checks`)
- Firmare un modulo privacy accende `consents.privacy` (con `privacy_at`); uno
  marketing dà il consenso principale passando da `marketing.consent`
  (registro, evento a Yourang). Revocare un modulo marketing revoca il consenso
  principale (la cliente esce dagli invii in coda), e revocare quello privacy
  spegne il flag, a meno che resti una firma valida su un modulo dello stesso
  tipo in uso: versione corrente e non archiviato (revocare il doppione di una
  versione vecchia non lo tocca).
- Canali: ammesso = consenso principale E canale non spento. Revocare il
  principale li spegne tutti; ridato, i canali spenti prima restano spenti. Le
  automazioni WhatsApp di categoria MARKETING saltano chi ha spento WhatsApp
  (`automations.whatsapp.skip_reason`); le comunicazioni non hanno un canale
  proprio: il canale lo sceglie Yourang, che riceve `channels`. Gli strumenti
  esterni con la chiave automazioni (n8n, Make: `/api/integrations/automation/
  birthdays`, `/visits`, `/exclusive-cards`) ricevono, accanto a `marketing`
  (il consenso principale, com'era), `marketing_channels` {whatsapp, email,
  sms, phone: bool} (tutti true se la cliente non ha mai scelto) e i campi
  pronti `marketing_whatsapp`, `marketing_email`, `marketing_sms`,
  `marketing_phone` (consenso E canale), con le preferenze lette in una query
  sola (`preferences.channel_fields`).
- Il registro attività dice quali campi della dichiarazione di salute sono
  cambiati, mai il contenuto (`client.health_updated`). Altri tipi:
  `client.consent_signed`, `client.consent_revoked`, `client.consent_updated`
  (canali), `consent_document.created|updated|versioned|archived|deleted` (feed
  live: scope `clients`).

**Endpoint staff** (/api/consents; scope `clients`)
- GET `/settings` → {app_enabled, app_health, updated_at}; PUT `/settings`
  {app_enabled?, app_health?} solo il titolare (403 per gli altri), solo i campi
  mandati; registro attività `consent_settings.updated`.
- GET `/documents?archived=` (versioni in uso, con `signatures_count`), POST
  `/documents`, GET `/documents/{id}` (anche versioni vecchie), GET
  `/documents/{id}/versions`, PUT `/documents/{id}` → {document, new_version}
  (409 su una versione non più in uso), DELETE `/documents/{id}` → {ok,
  archived} (mai firmato: eliminato; firmato: archiviato).
- GET `/clients/{id}` → {documents: [{document_id, kind, title_it/en, version,
  status signed|outdated|missing, consent_withdrawn, consent_withdrawn_at, …}],
  signatures, health, preferences, events, app_enabled, app_health} (gli ultimi
  due: se la cliente può firmare e dare la dichiarazione anche dall'app).
  `consent_withdrawn`: ha firmato, ma il consenso privacy o marketing della
  scheda è spento (tolto dalla scheda o dall'app); la firma non si tocca, è una
  prova, e la dashboard ripropone il modulo.
- GET `/clients/{id}/signatures/{sid}` (testo della versione firmata, immagine con
  URL firmato, health_snapshot, ip, user_agent); POST `/clients/{id}/signatures`
  {document_id, channel tablet|paper|staff, lang, signer_name, signature_png
  (data URL PNG), accepted, appointment_id?, health?, content_hash?} (firma
  obbligatoria se il modulo la chiede, tranne su carta; senza disegno serve
  `accepted`; 409 se la versione non è più in uso o se `content_hash`, l'impronta
  del testo mostrato, non è più quella del modulo, corretto sul posto nel
  frattempo; la riga del modulo è bloccata durante la firma, come durante la
  modifica; 412 se `health.expected_updated_at` non è più la copia salvata, anche
  senza altri campi: firmando si conferma la dichiarazione che si ha davanti);
  POST `/clients/{id}/signatures/{sid}/revoke` {reason}.
- PUT `/clients/{id}/health` {campi…, expected_updated_at?} (la data della copia da
  cui si parte, null = non c'era ancora una dichiarazione: 412 se nel frattempo è
  cambiata; assente = non si confronta); GET `/clients/{id}/health/revisions`.
- PUT `/clients/{id}/preferences` {marketing?, channels?: {canale: bool}}.
- GET `/appointments/{id}/check` (scope `agenda` o `clients`) → {missing:
  [{document_id, title_it/en, version, status missing|outdated, service_ids}],
  has_alerts, health|null}: solo avvisi, niente si blocca. Senza lo scope `clients`
  `health` è ridotta all'avviso (allergie, sensibilità, controindicazioni, gravidanza o
  allattamento): `medications`, `notes` e `updated_by_name` arrivano vuoti.
- Profili sede: le clienti e i loro consensi sono condivisi fra le sedi, ma la
  visita no. Per un membro limitato ad alcune sedi il controllo di una visita di
  un'altra sede e l'`appointment_id` di una firma che la indica rispondono 404,
  come gli altri endpoint della visita.

**Endpoint cliente** (web app, `client_auth`; scritture con tetto orario)
- GET `/client/settings` → {app_enabled, health_enabled}: risponde sempre; il
  Profilo mostra «Privacy e consensi» solo con `app_enabled`.
- Con `app_enabled` spento tutti gli altri rispondono 404 «Privacy e consensi non
  sono attivi nell'app di questo salone».
- GET `/client/overview` → {documents, signatures, health | null, preferences}: i
  consensi informati solo se generali o legati a una sua visita in arrivo;
  `health` è null se il salone non raccoglie la dichiarazione dall'app.
- GET `/client/documents/{id}` (in uso e attivo, o una versione che ha firmato),
  GET `/client/signatures/{id}`, POST `/client/signatures` {document_id, lang,
  signer_name, signature_png | accepted, health?, content_hash?} (`health` con
  la dichiarazione spenta → 400; `content_hash` come per lo staff → 409, e la
  copia della dichiarazione → 412), PUT `/client/preferences` {marketing?, channels?}, PUT
  `/client/health` (404 se la dichiarazione dall'app è spenta).

## 13d. apps/shop — negozio online (vetrina, ordini, pagamento con Stripe)

Spento di serie: un salone che non lo accende non ha né vetrina né ordini, gli
endpoint pubblici e della cliente rispondono 404 e la web app non mostra nessuna
voce. «Aperto» = acceso dal titolare E pagamenti online attivi
(`stripe_service.payments_enabled`): con Stripe scollegato il negozio resta
acceso ma per le clienti è chiuso.

**Models**
- `ShopSettings` (OneToOne salone, nasce al primo salvataggio; senza riga valgono i
  default): `enabled` False, `pickup_enabled` True, `shipping_enabled` False,
  `shipping_cost` Decimal, `free_shipping_over` Decimal null (null = mai gratuita),
  `terms_it`/`terms_en`, `notify_email` (mail «nuovo ordine pagato» al salone).
- `ShopListing`: salon FK, `product` OneToOne "inventory.Product" (un prodotto del
  magazzino, a rivendita o misto), titolo e descrizione it/en (vuoti = nome del
  prodotto), `image` (in `shop/`, pubblica), `online_price` null (null = `sale_price`
  del prodotto), `active`, `order`. La giacenza è quella del magazzino.
- `ShopOrder`: salon FK, `location` (sede predefinita: ritiro e vendita), `client` FK
  SET_NULL, `number` progressivo per salone (`code` = «00012»), `status`
  pending_payment | paid | ready | shipped | completed | cancelled | refunded,
  `fulfilment` pickup | shipping (+ `shipping_name/address/zip/city/province/phone`),
  `notes`, `tracking`, `subtotal`/`shipping_cost`/`total` Decimal, sessione Checkout,
  PaymentIntent e account Stripe, `checkout_url`/`checkout_expires_at`, `sale`
  OneToOne "sales.Sale" (related_name `shop_order`), istanti di ogni stato,
  `cancel_reason` (expired | out_of_stock | staff | payment_failed | checkout_failed |
  replaced | stripe | stripe_disconnected),
  `refund_id`/`refund_status` (l'ultimo rimborso), `stripe_refunds` JSON (tutti, uno per
  id Stripe, con le regole di `Appointment.deposit_refunds`). `ShopOrderLine`: nome, qty, prezzo e importo copiati
  al momento dell'ordine (listing e prodotto SET_NULL).

**Regole** (`services.py`, `orders.py`, `payments.py`)
- Carrello → `orders.create_order` sotto `lock_salon`: righe dello stesso prodotto
  sommate, al più 30 prodotti e 20 pezzi per prodotto, prezzi del server; i pezzi
  disponibili sono la giacenza intera meno quelli tenuti dagli ordini in attesa con
  il link non scaduto (`reserved_qty`): 409 «ne restano N» / «esaurito»; spedizione
  = `shipping_cost`, zero dalla soglia `free_shipping_over`; totale minimo € 0,50.
  Prima di contare i pezzi tenuti, gli ordini della stessa cliente ancora in attesa di
  pagamento si chiudono (`cancelled`, `replaced`) e smettono di tenere i pezzi: la
  cliente che torna indietro da Stripe e riprova non trova esaurito l'ultimo pezzo che
  si teneva da sola, e ha un solo link pagabile. Il loro link su Stripe scade dopo il
  commit (`expire_shop_checkout`); se il nuovo ordine non nasce (409, 422) i vecchi
  restano come sono. Un pagamento arrivato intanto su un ordine sostituito si
  rimborsa da solo, come per un ordine annullato. Prima di chiuderli si chiede a Stripe
  se la cliente ne ha appena pagato uno (l'evento può essere ancora in viaggio): quello
  si registra come pagato e resta. Due invii insieme (due schede): il secondo ordine
  sostituisce il primo, e la richiesta del primo risponde 409 «Hai appena avviato un
  altro pagamento: completa quello», senza lasciare aperto il suo link.
  Poi `stripe_service.create_shop_checkout` (account collegato del salone, metadata
  `kind=shop_order`, `shop_order_id`, `salon_id`, `acct` firmato, scadenza 31 minuti,
  righe in centesimi più la spedizione); se Stripe non crea la sessione l'ordine si
  annulla (`checkout_failed`). Nessuna vendita, nessuno scarico.
- Webhook (`sales.stripe_webhooks.handle_event` smista a `payments.handle_stripe_event`
  ogni evento con `metadata.kind=shop_order`): `checkout.session.completed` (pagato),
  `checkout.session.async_payment_succeeded`, `payment_intent.succeeded` → pagato,
  una volta sola (`paid_at`), sotto lock salone → ordine → prodotti; account
  riconosciuto come per le caparre; importo ≠ totale → non pagato, log
  `shop.payment_mismatch`. Pagato: `sales.services.finalize_sale(kind=pos,
  pagamento card, cliente, sede)` con le righe prodotto (scarico di magazzino, punti
  fedeltà) e la spedizione come riga senza servizio; log `shop.order_paid`, evento
  `shop.order_paid`, mail a `notify_email` dopo il commit. Prodotto finito nel
  frattempo, o ordine già annullato → niente vendita, rimborso automatico
  (`stripe_service.refund_shop_order`): `refunded`, oppure `cancelled` con
  `refund_status=failed` e log `shop.order_refund_failed` (il titolare lo rimborsa).
  `checkout.session.expired` / `async_payment_failed` → `cancelled` (expired |
  payment_failed), niente vendita né scarico.
- Rimborsi raccontati da Stripe (`refund.*`, `charge.refunded`): quelli il cui
  PaymentIntent non è di una caparra passano a `payments.on_refund`, che riconosce
  l'ordine dall'intent e dall'account e chiama `orders.record_refund`. Valgono anche per
  i rimborsi fatti a mano dalla dashboard di Stripe; un evento ripetuto o vecchio non
  cambia niente.
  - Restituito tutto (anche in più parti, anche ancora «pending») → come il rimborso dal
    gestionale: `refunded` (`cancel_reason=stripe`), vendita, merce, punti, evento.
  - Restituita una parte → l'ordine resta com'è, la parte esce dalla cassa del giorno
    (`SaleRefund` con chiave `shop_order:<id>:<refund>`), log
    `shop.order_partially_refunded`; merce e punti non cambiano.
  - Un rimborso già contato che Stripe fallisce (`refund.failed`) → `cancelled` con
    `refund_status=failed` e `refund_due`, log `shop.order_refund_failed`; vendita, merce
    e cassa restano come sono e il nuovo rimborso non le tocca due volte.
- Stripe scollegato, dal gestionale o da Stripe (`orders.close_unpaid_orders`): gli
  ordini in attesa si annullano (`stripe_disconnected`) e i loro link si chiudono, finché
  l'account si raggiunge; uno appena pagato si registra come pagato.
- Stati dal salone (`orders.set_status`): paid → ready → shipped (solo spedizioni) →
  completed (anche direttamente); eventi `shop.order_ready`, `shop.order_shipped`.
- Annullo (`orders.cancel_order`): non pagato → `cancelled` (staff) e link chiuso su
  Stripe. Pagato → solo il titolare: controllo `sales.voiding.content_blocker`,
  rimborso intero su Stripe (chiave per ordine; nuova dopo un rifiuto, la stessa se la
  risposta non è arrivata), poi `refunded` ed evento `shop.order_refunded`. Stripe che
  risponde «già rimborsato» vale come rimborso riuscito. La vendita dell'ordine:
  - rimborso nello stesso giorno di cassa del pagamento → vendita annullata con
    `void_sale(from_shop=True)` (merce a magazzino, punti tolti, log `sale.voided`),
    l'ordine non punta più nessuna vendita;
  - rimborso in un giorno successivo (decisione del titolare) → la vendita resta nel
    giorno del pagamento (cassa, venduto e mese di quel giorno non cambiano) e il
    rimborso è un'uscita di oggi (`sales.refunds.refund_sale`, `SaleRefund` con chiave
    `shop_order:<id>`, metodo carta, importo = totale dell'ordine), contata dalla cassa
    del giorno (`sale_refunded`), dai totali per metodo e dagli insight (`cash_in`);
    merce a magazzino e punti tolti come nell'annullo, log `sale.refunded`. L'ordine
    continua a puntare la vendita; la spesa della cliente (`client_stats`) non lo conta.
  Stripe che non rimborsa → 400 e niente cambia.
- La vendita di un ordine non si annulla dalla cassa: `void_blocker` lo dice, e il
  dettaglio vendita porta `online_order` {id, code, status}.

**Endpoint staff** (/api/shop)
- GET `/settings` (scope sales) → impostazioni + `payments_ready`, `open`.
  PUT `/settings` (titolare; solo i campi mandati): accendere senza Stripe attivo → 400,
  senza modo di consegna → 400.
- GET `/showcase` (staff) → `{enabled, product_ids}`: il segno «in vetrina» nel Magazzino.
- GET/POST `/listings`, PUT/DELETE `/listings/{id}`, POST/DELETE `/listings/{id}/image`
  (scope sales): prodotto a uso interno o disattivato → 400, già in vetrina → 409.
  `stock_qty` è la giacenza che vende il negozio, la stessa da cui parte la disponibilità
  della vetrina pubblica: il totale del magazzino, o, con le giacenze per sede, quella
  della sede dell'ordine online (`shop.services.shop_stock`).
- GET `/orders` (scope sales) `?status=` (uno stato, o `open` | `pending` | `done` |
  `closed`) `&q=` (cliente o numero) `&limit&offset` → `{items, count, open_count}`.
  `open` e `open_count` = chi aspetta il salone: pagati, pronti, spediti e gli annullati
  ancora da rimborsare (`refund_due`), che restano anche in `closed`.
  GET `/orders/{id}`. POST `/orders/{id}/status` `{status: ready|shipped|completed,
  tracking?}`. POST `/orders/{id}/cancel` (rimborso solo il titolare: 403).
- Profili sede: come le vendite della cassa, chi è limitato ad alcune sedi vede in
  `/orders` (anche in `count` e `open_count`) solo gli ordini di quelle e quelli
  senza sede; un ordine di un'altra sede per id → 404 (lettura, stato, annullo).
  Senza sedi assegnate si vede tutto, come prima.

**Endpoint pubblici** (rate limit per IP; 404 se il negozio è chiuso)
- GET `/public/shop?salon=` → consegne, spedizione, condizioni, indirizzo del ritiro.
- GET `/public/products?salon=` → vetrina con `price`, `in_stock`, `max_qty`
  (disponibilità con il tetto per riga, non la giacenza). Un prodotto senza prezzo non
  c'è: non si potrebbe ordinare (in dashboard resta, segnato). Con le giacenze per sede del
  magazzino (§9) la giacenza che vende il negozio è quella della sede dell'ordine, la
  predefinita (`inventory.locations.shop_stock_qty`): nella vetrina, nel carrello e nel
  controllo al pagamento (merce spostata intanto → esaurito, rimborso).

**Endpoint cliente** (client_auth)
- GET `/client/products` → come `/public/products`, ma senza contare fra i pezzi tenuti
  quelli dei suoi ordini ancora da pagare: li riprende il prossimo ordine. È la vetrina
  che usa la web app con la sessione aperta.
- POST `/client/checkout` `{lines:[{listing_id, qty}], fulfilment, shipping?, notes?}` →
  `{order, checkout_url}` (10 tentativi ogni 10 minuti per cliente).
- GET `/client/orders` (gli ultimi 50, senza quelli mai pagati e chiusi),
  GET `/client/orders/{id}`: `checkout_url` solo finché si può ancora pagare.

Eventi Yourang (`notify.order_event_payload`, chiave `shop_order:<id>`): ordine,
numero, stato, consegna, cliente (nome, telefono, email, lingua, `wa`), importi,
righe, indirizzo del ritiro, tracciamento. Feed live: prefisso `shop.` con scope `sales`.
