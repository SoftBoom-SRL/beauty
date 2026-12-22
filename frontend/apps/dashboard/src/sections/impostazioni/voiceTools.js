// voiceTools.js — cosa l'assistente Yourang può leggere e fare (backend:
// integrations/voice.py, TOOL_NAMES e NEEDS). Scrivere porta con sé le letture
// che servono: senza gli id dei servizi o dell'appuntamento l'agente non
// prenota, non sposta e non annulla. Spegnere una lettura spegne chi ne ha bisogno.

export const VOICE_TOOLS = [
  { name: 'list_services', write: false, it: 'Servizi e prezzi', en: 'Services and prices' },
  { name: 'check_availability', write: false, it: 'Orari liberi', en: 'Free times' },
  { name: 'find_appointments', write: false, it: 'Appuntamenti della cliente che chiama', en: 'The caller’s appointments' },
  { name: 'create_appointment', write: true, it: 'Prenotare', en: 'Book' },
  { name: 'reschedule_appointment', write: true, it: 'Spostare un appuntamento', en: 'Reschedule an appointment' },
  { name: 'cancel_appointment', write: true, it: 'Annullare un appuntamento', en: 'Cancel an appointment' },
];

export const NEEDS = {
  create_appointment: ['list_services', 'check_availability'],
  reschedule_appointment: ['find_appointments', 'check_availability'],
  cancel_appointment: ['find_appointments'],
};

/** Gli strumenti su Yourang sono di quando il salone aveva una sede sola: vanno
 *  reinstallati perché l'agente chieda la sede (non si aggiornano da soli). */
export function needsToolsUpdate(status) {
  return !!(status?.active && status.connected && !status.needs_reconnect && status.tools_outdated);
}

/** Prima di attivarlo Yourang va collegato, o ricollegato: che cosa succede dopo.
 *  Si attiva da solo, tranne quando l'ha spento il salone. */
export function reconnectHint(status, t) {
  const old = status.connected;   // collegato, ma prima che esistesse l'assistente
  if (status.switched_off) {
    return old
      ? t('L’assistente è stato disattivato da qui, e il collegamento con Yourang è di prima che esistesse: ricollegalo, poi riattiva l’assistente da questa finestra.', 'The assistant was switched off here, and the Yourang connection predates it: reconnect it, then switch the assistant back on from this window.')
      : t('L’assistente è stato disattivato da qui: collega Yourang, poi riattivalo da questa finestra.', 'The assistant was switched off here: connect Yourang, then switch it back on from this window.');
  }
  return old
    ? t('Il collegamento con Yourang è di prima che esistesse l’assistente: ricollegalo e si attiva da solo.', 'The Yourang connection predates the assistant: reconnect it and it switches on by itself.')
    : t('Collega Yourang: l’assistente si attiva da solo.', 'Connect Yourang: the assistant switches on by itself.');
}

/** I permessi dopo aver acceso o spento `name`, nell'ordine di VOICE_TOOLS. */
export function toggleTool(tools, name, on) {
  const next = new Set(tools);
  if (on) {
    next.add(name);
    (NEEDS[name] || []).forEach((n) => next.add(n));
  } else {
    next.delete(name);
    Object.entries(NEEDS).forEach(([w, reads]) => { if (reads.includes(name)) next.delete(w); });
  }
  return VOICE_TOOLS.map((tool) => tool.name).filter((n) => next.has(n));
}
