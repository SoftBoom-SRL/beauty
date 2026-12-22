// agendaApi.js — le chiamate dell'agenda all'API, una funzione per endpoint.
// Gli indirizzi erano scritti a mano in ogni file (lo spostamento in cinque
// posti): qui si leggono tutti insieme. I corpi e i parametri passano così
// come li costruisce chi chiama — stessi campi, stesso ordine —, e le
// risposte e gli errori (ApiError) arrivano come da `api`.
// NON lo importano i moduli puri di lib/: il sostituto di '@youty/shared' dei
// test con `node --test` non ha `api`.
import { api } from '@youty/shared';

const appt = (id) => `/api/agenda/appointments/${id}`;

/* ---- giornate: giorno, settimana, mese ---- */
export const getDay = (date, locationId) => api.get('/api/agenda/day', { params: { date, location_id: locationId } });
/** La sede va nei parametri solo se c'è (senza, il server mostra tutte le sedi). */
export const getWeek = (start, locationId) => api.get('/api/agenda/week', { params: { start, ...(locationId ? { location_id: locationId } : {}) } });
export const getRange = (start, end, locationId) => api.get('/api/agenda/range', { params: { start, end, location_id: locationId } });
/** I soldi di un giorno (atteso, fatto, entrato, da incassare): la scheda sulla testata in settimana. */
export const getDayMoney = (date, locationId) => api.get('/api/agenda/day-money', { params: { date, ...(locationId ? { location_id: locationId } : {}) } });
/** Orari liberi: `params` com'è, perché ogni pannello li scrive nel suo ordine. */
export const getAvailability = (params) => api.get('/api/agenda/availability', { params });

/* ---- colonna di destra, lista d'attesa, «torna indietro» ---- */
export const getWaitlist = () => api.get('/api/agenda/waitlist');
export const getReleased = () => api.get('/api/agenda/released');
/** Gli incassi di oggi; con `locationId` quelli di quella sede (e delle vendite senza sede). */
export const getTodaySummary = (locationId) => api.get('/api/sales/today-summary', locationId ? { params: { location_id: locationId } } : undefined);
export const markWaitlistContacted = (id) => api.post(`/api/agenda/waitlist/${id}/contacted`);
/** POST /waitlist/{id}/waiting — la cliente contattata torna in attesa. */
export const markWaitlistWaiting = (id) => api.post(`/api/agenda/waitlist/${id}/waiting`);
export const getUndoStack = () => api.get('/api/agenda/undo');
/** Annulla la voce `entryId`, o l'ultima di chi guarda se manca. */
export const undoGesture = (entryId) => api.post('/api/agenda/undo', entryId ? { entry_id: entryId } : {});

/* ---- appuntamenti ---- */
export const getAppointment = (id) => api.get(appt(id));
// gli appuntamenti delle clienti che rispondono a `q` (nome o telefono): la ricerca della barra in alto
export const searchAppointments = (q) => api.get('/api/agenda/appointments/search', { params: { q } });
// la permanenza: gli appuntamenti della cliente attaccati a questo (services/stay.py)
export const getStay = (id) => api.get(`${appt(id)}/stay`);
export const createAppointment = (body) => api.post('/api/agenda/appointments', body);
/** Visite di un altro gestionale, a blocchi: { visits, location_id }. */
export const importAppointments = (body) => api.post('/api/agenda/appointments/import', body);
export const updateAppointment = (id, body) => api.put(appt(id), body);
export const moveAppointment = (id, body) => api.post(`${appt(id)}/move`, body);
/** La visita e gli altri appuntamenti della sua permanenza, dello stesso scarto: { appointment, moved_ids }. */
export const moveStay = (id, body) => api.post(`${appt(id)}/move-stay`, body);
export const splitAppointment = (id, body) => api.post(`${appt(id)}/split`, body);
export const restoreAppointment = (id, force) => api.post(`${appt(id)}/restore`, { force });
/** «Fatto» su una visita «da richiamare»: esce dall'elenco, resta annullata. */
export const markCalledBack = (id) => api.post(`${appt(id)}/called-back`);
/** check-in, start, no-show, cancel: il comando è l'ultimo pezzo del percorso. */
export const appointmentAction = (id, action, body, params) => api.post(`${appt(id)}/${action}`, body, params ? { params } : undefined);
export const getMargin = (id) => api.get(`${appt(id)}/margin`);
/** Lo storico della visita: le righe del registro attività, dalla più vecchia. */
export const getAppointmentHistory = (id) => api.get(`${appt(id)}/history`);

/* ---- caparra ---- */
export const sendDepositLink = (id) => api.post(`/api/sales/appointments/${id}/deposit-link`, {});
// `amount` solo se diverso dalla caparra chiesta, o se la visita non ne chiedeva
export const cashDeposit = (id, method, amount) => api.post(`${appt(id)}/deposit-cashed`, amount ? { method, amount } : { method });
export const markDepositRefunded = (id) => api.post(`${appt(id)}/deposit-refunded`, {});

/* ---- pause ---- */
export const createPause = (body) => api.post('/api/agenda/pauses', body);
export const updatePause = (id, body) => api.put(`/api/agenda/pauses/${id}`, body);
export const deletePause = (id) => api.del(`/api/agenda/pauses/${id}`);

/* ---- clienti e gift card (picker cliente, prenotazione) ---- */
export const getClient = (id) => api.get(`/api/clients/${id}`);
export const searchClients = (q) => api.get('/api/clients/', { params: { q, limit: 7, is_active: true } });
export const createClient = (body) => api.post('/api/clients/', body);
export const addClientNote = (id, body) => api.post(`/api/clients/${id}/notes`, body);
export const reactivateClient = (id) => api.put(`/api/clients/${id}`, { is_active: true });
export const getClientGiftCards = (clientId) => api.get('/api/marketing/gift-cards', { params: { client_id: clientId, status: 'active', payment_status: 'paid' } });

/* ---- consensi (apps.consents): avvisi della visita e firma dal dettaglio ---- */
/** { missing: [{ document_id, title_it, status, service_ids }], has_alerts, health } — solo avvisi. */
export const getConsentCheck = (id) => api.get(`/api/consents/appointments/${id}/check`);
/** Per «Fai firmare» dal dettaglio: i moduli in uso con lo stato della cliente e la sua dichiarazione. */
export const getClientConsents = (clientId) => api.get(`/api/consents/clients/${clientId}`);
