// app/useActiveLocation.js — la sede attiva: contesto operativo, non solo
// un'etichetta.
import { useMemo } from 'react';
import { useStoredState } from '../hooks/useStoredState.js';

const readLocation = (v) => (v ? Number(v) : null);
const writeLocation = (id) => String(id);

/* Vive nel contesto (non nella sidebar) così agenda, disponibilità e
 * creazione appuntamenti la passano come `location_id`. Persistita per
 * postazione; se la sede salvata non esiste più si torna a quella
 * predefinita.
 *
 * `panelId` è la sede di ciò che mostra il pannello aperto (terzo argomento di
 * openModal): la richiesta in lista d'attesa che si propone, la visita trovata
 * con la ricerca. Guardando Prati, «Proponi» per una cliente che aveva chiesto
 * Africano prenotava a Prati, e la conferma le dava quell'indirizzo (09-05
 * della revisione del 22/12/2026). Finché il pannello è aperto l'agenda mostra
 * la sua sede; chiuso, torna a quella della postazione, che non si tocca: la
 * cliente dopo si prenoterebbe nella sede sbagliata. Le altre sezioni vedono
 * sempre quella della postazione: il pannello resta aperto anche passando alla
 * Cassa, e un incasso è di dove si sta.
 *
 * → { locationId, setLocationId, location, panelLocationId (la sede del
 *     pannello, se è fra quelle della persona; null senza) } */
export function useActiveLocation(locations, { panelId = null, onAgenda = false } = {}) {
  const [locationIdRaw, setLocationId] = useStoredState('dk-location', { read: readLocation, write: writeLocation, fallback: null });
  const panelLocationId = panelId && locations.some((l) => l.id === panelId) ? panelId : null;
  const locationId = useMemo(() => {
    if (!locations.length) return null;
    if (onAgenda && panelLocationId) return panelLocationId;
    if (locationIdRaw && locations.some((l) => l.id === locationIdRaw)) return locationIdRaw;
    return (locations.find((l) => l.is_default) || locations[0]).id;
  }, [locations, locationIdRaw, onAgenda, panelLocationId]);
  const location = useMemo(() => locations.find((l) => l.id === locationId) || null, [locations, locationId]);
  return { locationId, setLocationId, location, panelLocationId };
}
