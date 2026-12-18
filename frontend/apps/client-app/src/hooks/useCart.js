// useCart.js — il carrello del negozio, uno per salone e per dispositivo.
// Sta fuori dagli schermi (vetrina → carrello → Stripe e ritorno) e si salva in
// localStorage: chi torna indietro dal pagamento ritrova i suoi prodotti. Le
// regole (aggiungi, quantità, totali) sono pure, in lib/shop.js.
import React from 'react';
import { SALON_SLUG } from '@youty/shared';
import { EMPTY_CART, parseCart } from '../lib/shop.js';

const key = () => `youty-cart:${SALON_SLUG}`;
let state = null;
const listeners = new Set();

function read() {
  try {
    return parseCart(JSON.parse(localStorage.getItem(key()) || 'null'));
  } catch { return EMPTY_CART; }   // niente localStorage (navigazione privata) o dato rotto
}

function write(cart) {
  state = parseCart(cart);
  try { localStorage.setItem(key(), JSON.stringify(state)); } catch { /* resta in memoria */ }
  listeners.forEach((fn) => fn(state));
}

/** Svuota il carrello (dopo un ordine pagato). */
export function clearCart() { write(EMPTY_CART); }

/** [carrello, aggiorna]: `aggiorna(cart)` o `aggiorna((cart) => nuovo)`. */
export function useCart() {
  const [cart, setCart] = React.useState(() => state || (state = read()));
  React.useEffect(() => {
    listeners.add(setCart);
    return () => { listeners.delete(setCart); };
  }, []);
  const update = React.useCallback((next) => {
    const current = state || read();
    write(typeof next === 'function' ? next(current) : next);
  }, []);
  return [cart, update];
}
