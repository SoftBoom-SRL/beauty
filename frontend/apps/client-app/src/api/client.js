// client.js — gli endpoint dell'API che usa l'app cliente, una funzione per
// endpoint: stessi percorsi e parametri di sempre, `auth: false` per quelli
// pubblici (il salone arriva come slug e non serve la sessione). Accesso e
// registrazione col codice via SMS sono in clientAuth di @youty/shared.
// I parametri di query si passano come oggetto: l'ordine delle chiavi è
// l'ordine nella query string.
import { api } from '@youty/shared';
import { withLocation } from '../lib/locations.js';

/* ---- pubblici ---- */

/** Branding del salone: nome, colore, logo, fuso, lingua, soglia di preavviso. */
export const getBranding = (salon) => api.get('/api/core/public/branding', { params: { salon }, auth: false });

/** Listino pubblico: le categorie con i loro servizi. Con la sede scelta
 *  (`locationId`) il listino di quella sede; senza, la chiamata di sempre. */
export const getPublicServices = (salon, locationId = null) =>
  api.get('/api/catalog/public/services', { params: withLocation({ salon }, locationId), auth: false });

/** Pacchetti pubblici. */
export const getPublicPackages = (salon) => api.get('/api/catalog/public/packages', { params: { salon }, auth: false });

/** Operatrici attive, per la scelta dell'operatrice nella prenotazione: con la
 *  sede scelta (`locationId`) quelle di quella sede; senza, la chiamata di sempre. */
export const getPublicOperators = (salon, locationId = null) =>
  api.get('/api/staff/public/operators', { params: withLocation({ salon }, locationId), auth: false });

/** Le sedi del salone, la principale per prima: con più di una la prenotazione
 *  chiede «Scegli la sede». */
export const getPublicLocations = (salon) => api.get('/api/agenda/public/locations', { params: { salon }, auth: false });

/** Orari liberi per chi prenota senza sessione: { salon, date, items, location_id? }. */
export const getPublicAvailability = (params) => api.get('/api/agenda/public/availability', { params, auth: false });

/** Modulo contatti pubblico di /<slug>/hook. */
export const sendHook = (body) => api.post('/api/clients/public/hook', body, { auth: false });

/** Negozio online: consegne, spedizione, condizioni. 404 = negozio chiuso (nessuna voce nell'app). */
export const getShop = (salon) => api.get('/api/shop/public/shop', { params: { salon }, auth: false });

/** La vetrina del negozio: prodotti con prezzo e disponibilità (`max_qty`). Con la
 *  sessione aperta (`signedIn`) si chiede la sua: i pezzi che tiene un suo ordine
 *  ancora da pagare per lei sono liberi, il prossimo ordine li riprende. */
export const getShopProducts = (salon, signedIn = false) => (signedIn
  ? api.get('/api/shop/client/products')
  : api.get('/api/shop/public/products', { params: { salon }, auth: false }));

/* ---- della cliente, con la sessione ---- */

/** Orari liberi: { date, items, location_id? } (+ exclude_appointment_id per lo spostamento). */
export const getAvailability = (params) => api.get('/api/agenda/client/availability', { params });

/** I suoi appuntamenti: { upcoming, past }. */
export const getAppointments = () => api.get('/api/agenda/client/appointments');

/** Nuovo appuntamento: { items, start, client_note?, location_id?, request_key? }. Da
 *  chiamare con `bookOnce` (screens/prenota), che gli dà la chiave. */
export const createAppointment = (body) => api.post('/api/agenda/client/appointments', body);

export const moveAppointment = (id, start) => api.post(`/api/agenda/client/appointments/${id}/move`, { start });

/** Senza corpo, come sempre. */
export const cancelAppointment = (id) => api.post(`/api/agenda/client/appointments/${id}/cancel`);

/** Il link di pagamento della caparra, rifatto dal server a ogni richiesta. */
export const createDepositLink = (id) => api.post(`/api/sales/client/appointments/${id}/deposit-link`, {});

export const getWaitlist = () => api.get('/api/agenda/client/waitlist');

/** Richiesta di lista d'attesa: { service_id, preference, exact_days?, exact_time? }. */
export const joinWaitlist = (body) => api.post('/api/agenda/client/waitlist', body);

export const leaveWaitlist = (id) => api.del(`/api/agenda/client/waitlist/${id}`);

/** Portafoglio: gift card, coupon, programmi fedeltà. */
export const getWallet = () => api.get('/api/marketing/client/wallet');

/** Gift card comprata dall'app (si paga in salone): { value, recipient_name }. */
export const buyGiftCard = (body) => api.post('/api/marketing/client/gift-cards', body);

export const setMarketingConsent = (accepted) => api.post('/api/marketing/client/marketing-consent', { accepted });

export const getMe = () => api.get('/api/auth/client/me');

export const updateMe = (patch) => api.put('/api/auth/client/me', patch);

/** Dal carrello all'ordine: { lines, fulfilment, shipping?, notes } → { order, checkout_url } (Stripe). */
export const shopCheckout = (body) => api.post('/api/shop/client/checkout', body);

/** I suoi ordini del negozio online, dal più recente. */
export const getShopOrders = () => api.get('/api/shop/client/orders');
