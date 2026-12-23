// counted.js — un conto con il suo nome: «1 cliente», «3 clienti», «0 clienti».
// In mezza dashboard il nome era sempre al plurale («1 clienti», «1 righe senza
// prezzo»). `one` e `many` sono coppie [italiano, inglese]; quando con l'uno cambia
// il resto della frase («resta», «restano») si scrivono le due frasi per intero.
export const counted = (n, t, one, many) => `${n} ${Number(n) === 1 ? t(...one) : t(...many)}`;
