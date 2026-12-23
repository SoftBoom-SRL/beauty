// useShop.js — il negozio online del salone, letto una volta sola per apertura
// dell'app: la Home, il Profilo e gli schermi del negozio lo condividono.
// `undefined` mentre arriva, `null` se il negozio è chiuso (404) o non si sa
// (rete): in tutti e due i casi l'app non mostra nessuna voce del negozio. Il
// «non si sa» non si ricorda: lo schermo dopo lo richiede.
import React from 'react';
import { SALON_SLUG } from '@youty/shared';
import { getShop } from '../api/client.js';

let cache = null;   // { slug, promise }

/** La promessa delle informazioni del negozio (null se chiuso), condivisa. */
export function loadShop(slug = SALON_SLUG) {
  if (!cache || cache.slug !== slug) {
    cache = { slug, promise: getShop(slug).catch((e) => { if (e?.status !== 404) cache = null; return null; }) };
  }
  return cache.promise;
}

/** Per i test e per chi deve rileggere (dopo un ritorno da Stripe). */
export function forgetShop() { cache = null; }

export function useShop() {
  const [shop, setShop] = React.useState(undefined);
  React.useEffect(() => {
    let alive = true;
    loadShop().then((s) => { if (alive) setShop(s || null); });
    return () => { alive = false; };
  }, []);
  return shop;
}
