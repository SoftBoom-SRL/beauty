"""Saloni dimostrativi per i potenziali clienti: i profili e il loro costruttore.

`seed_showcase <profilo>` crea (anche in produzione) un salone dimostrativo
con i dati di un salone vero che si vuole convincere: il suo listino, le sue
sedi, clienti e storico inventati ma credibili. Un profilo nuovo è un modulo
accanto a `newconceptnails.py` con un `PROFILE`, e una riga qui sotto.
"""

from .newconceptnails import PROFILE as NEW_CONCEPT_NAILS

PROFILES = {
    NEW_CONCEPT_NAILS.slug: NEW_CONCEPT_NAILS,
}
