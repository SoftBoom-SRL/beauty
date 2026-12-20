// useHomeLocations.js — le sedi prenotabili online per gli orari della Home
// (lib/hours.js), lette una volta sola per apertura dell'app, come il negozio
// (useShop). La Home si ridisegna a ogni ritorno, e il tetto per IP di
// `/public/locations` lo dividono tutte le clienti sul wifi del salone: con un
// 429 la prenotazione non saprebbe più che le sedi sono due.
// `undefined` mentre arrivano, `null` se non si sa (rete, 429): allora la
// Home mostra gli orari del salone, come sempre.
import React from 'react';
import { SALON_SLUG } from '@youty/shared';
import { getPublicLocations } from '../api/client.js';

let cache = null;   // { slug, promise }

/** La promessa delle sedi prenotabili (null se non arrivano), condivisa. */
export function loadHomeLocations(slug = SALON_SLUG) {
  if (!cache || cache.slug !== slug) {
    cache = { slug, promise: getPublicLocations(slug).catch(() => null) };
  }
  return cache.promise;
}

/** Per i test: la prossima Home rilegge le sedi. */
export function forgetHomeLocations() { cache = null; }

export function useHomeLocations() {
  const [locations, setLocations] = React.useState(undefined);
  React.useEffect(() => {
    let alive = true;
    loadHomeLocations().then((l) => { if (alive) setLocations(Array.isArray(l) ? l : null); });
    return () => { alive = false; };
  }, []);
  return locations;
}
