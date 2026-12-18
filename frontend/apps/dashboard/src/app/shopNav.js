// app/shopNav.js — quando la voce «Negozio online» compare nel menu.
//
// Il negozio è una funzione che il salone sceglie: finché il titolare non
// l'accende, la voce la vede solo lui (per trovarla e accenderla); le
// receptionist con il permesso Vendite la vedono solo a negozio acceso.
// Prima compariva a tutti dal giorno dell'aggiornamento, e chi la apriva
// leggeva «Il negozio online è spento».

/** Vero se la voce va nel menu. `shopEnabled`: null finché non si sa (la
 *  voce non c'è: comparire e sparire subito dopo sarebbe peggio). */
export function shopNavVisible({ isOwner, canSell, shopEnabled }) {
  if (isOwner) return true;
  return Boolean(canSell && shopEnabled);
}

/** Si chiede al server solo quando serve: al titolare la voce c'è comunque,
 *  e chi non ha le Vendite non la vede in ogni caso. */
export const needsShopState = ({ isOwner, canSell }) => !isOwner && Boolean(canSell);
