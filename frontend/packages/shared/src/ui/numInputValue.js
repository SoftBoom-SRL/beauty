// numInputValue.js — la regola di NumInput su quando un valore si mostra come
// campo vuoto. Logica pura, senza JSX: la caricano anche i test con `node --test`.

// "vuoto" a video: null/undefined, stringa vuota, oppure qualunque zero
// (numerico o stringa tipo "0" / "0.00" che arriva dall'API), salvo che lo
// zero sia un valore (`zeroIsValue`): un prezzo di sede a 0 € riaperto
// sembrava vuoto, e passando col Tab sul campo diventava «come il listino».
export const isBlankNum = (v, zeroIsValue = false) => v == null || v === '' || (!zeroIsValue && Number(v) === 0);
