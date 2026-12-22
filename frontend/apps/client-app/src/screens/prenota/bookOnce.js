// bookOnce.js — la prenotazione mandata una volta sola, anche quando la risposta
// si perde per strada.
//
// Con la rete ballerina (o un 502 durante un aggiornamento) il POST può andare a
// buon fine senza che la cliente lo sappia. Ritoccando «Conferma» le visite erano
// due; tornando agli orari le sue 18:00 non c'erano più, le credeva prese da
// un'altra e confermava le 18:30 (12-02 della revisione del 22/12/2026). Ogni
// prenotazione porta quindi una chiave: la stessa, rimandata, ritrova la visita già
// fatta. E finché di una non si sa com'è andata, prima di mandarne un'altra si
// guarda fra le visite della cliente se c'è.
import { SALON_SLUG, forgetSent, sendOnce, unanswered } from '@youty/shared';
import { createAppointment, getAppointments } from '../../api/client.js';
import { sameBooking } from '../../lib/appointments.js';

const SENT = `booking:${SALON_SLUG}:`;

/* Che cosa si prenota. La nota no: corretta fra un tocco e l'altro non fa un'altra
 * prenotazione, e il server tiene l'ultima. */
const nameOf = ({ items, start, location_id = null }) => SENT + JSON.stringify([start, items, location_id]);

/** Prenota: la visita creata, o quella che lo stesso invio aveva già creato. */
export async function bookOnce(body) {
  const about = { start: body.start, serviceIds: body.items.map((i) => i.service_id), locationId: body.location_id };
  const visit = await sendOnce(nameOf(body), (request_key) => createAppointment({ ...body, request_key }), { about });
  forgetSent(SENT);
  return visit;
}

/** La prenotazione `body` è partita e non si sa com'è andata. */
export const isUnknown = (body) => unanswered(SENT).some((sent) => sent.what === nameOf(body));

/** La visita di una prenotazione di cui non si sapeva l'esito, o null. `except`:
 *  quella che si sta per rimandare, che la riconosce il server. L'elenco delle
 *  visite si chiede solo se c'è qualcosa da cercare; se non arriva, lancia. */
export async function findSent(except = null) {
  const sent = unanswered(SENT).filter(({ what }) => !except || what !== nameOf(except));
  if (!sent.length) return null;
  const { upcoming = [] } = (await getAppointments()) || {};
  const visit = upcoming.find((a) => sent.some(({ about }) => sameBooking(a, about)));
  if (visit) forgetSent(SENT);
  return visit || null;
}
