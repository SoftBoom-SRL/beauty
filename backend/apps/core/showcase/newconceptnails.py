"""New Concept Nails (Roma): il salone dimostrativo per il centro unghie di https://newconceptnails.com/.

Due sedi (Prati e Africano), il listino del sito con prezzi e durate
esattamente come lì, aggiuntivi (decorazioni ed extra) com'è fatto il
listino. Gli orari non sono sul sito: sono esempi plausibili. Operatrici,
clienti, fornitori e prodotti sono inventati; i telefoni delle clienti sono
nella serie +39 300 000 …, che non è assegnata a nessuno (non è un numero
valido per libphonenumber): anche se un messaggio partisse, non arriverebbe
a una persona vera.
"""

from .profile import (
    AbsenceSpec,
    AccountSpec,
    AutomationSpec,
    CategorySpec,
    HabitSpec,
    LocationSpec,
    OperatorSpec,
    ProductSpec,
    ServiceSpec,
    ShiftSpec,
    ShowcaseProfile,
    SupplierSpec,
)


def _week(open_: str, close: str, days=range(6)) -> dict:
    """Gli stessi orari nei giorni `days` (0 = lunedì), chiuso negli altri."""
    return {str(day): ([[open_, close]] if day in days else []) for day in range(7)}


MON, TUE, WED, THU, FRI, SAT = range(6)

# ---- Listino (dal sito) -----------------------------------------------------------

CATEGORIES = (
    CategorySpec("manicure", "Manicure", "Manicure", "#F9DCDC"),
    CategorySpec("allungamento", "Allungamento e ritocco", "Extensions and infills", "#F3E1EE"),
    CategorySpec("pedicure", "Pedicure", "Pedicure", "#DCEFEA"),
    CategorySpec("decorazioni", "Decorazioni", "Nail art", "#FCEBD7"),
    CategorySpec("extra", "Extra", "Extras", "#E8E6F4"),
)

# I trattamenti con il semipermanente, quelli con lo smalto e quelli in gel:
# servono a legare gli extra ai servizi a cui si applicano (`addon_for`).
SEMI_MANI = ("mani_flash_semi", "mani_spa_semi", "rimozione_gel_semi")
SEMI = SEMI_MANI + ("pedi_flash_semi", "pedi_estetico_semi", "pedi_profondo_semi", "livellamento")
GEL = ("ricostruzione", "ritocco_gel", "livellamento")
SOFTGEL = ("softgel", "ritocco_softgel")

SERVICES = (
    # Manicure
    ServiceSpec("mani_flash_semi", "manicure", "Manicure flash con semipermanente",
                "Express manicure with gel polish", "24.90", 30, "1.60"),
    ServiceSpec("mani_spa_semi", "manicure", "Manicure profonda Spa con semipermanente",
                "Deep spa manicure with gel polish", "45.90", 60, "2.40"),
    ServiceSpec("mani_smalto", "manicure", "Manicure con smalto o fortificante + trattamento idratante",
                "Manicure with polish or strengthener + moisturising treatment", "21.90", 30, "1.10"),
    ServiceSpec("mani_kids", "manicure", "Manicure Kids (-12)", "Kids manicure (under 12)", "10.00", 30, "0.50"),
    ServiceSpec("mani_rimozione_semi", "manicure", "Rimozione semi + Manicure + fortificante + crema idratante",
                "Gel polish removal + manicure + strengthener + moisturiser", "23.90", 30, "1.30"),
    # Allungamento e ritocco
    ServiceSpec("ricostruzione", "allungamento", "Ricostruzione gel/acrilico",
                "Gel/acrylic full set", "69.90", 90, "5.20"),
    ServiceSpec("ritocco_gel", "allungamento", "Ritocco gel/acrilico", "Gel/acrylic infill", "51.90", 60, "3.40"),
    ServiceSpec("softgel", "allungamento", "Allungamento unghie in Softgel",
                "Softgel nail extensions", "59.90", 60, "4.60"),
    ServiceSpec("ritocco_softgel", "allungamento", "Ritocco Softgel", "Softgel infill", "47.90", 60, "3.20"),
    ServiceSpec("livellamento", "allungamento", "Livellamento rinforzato gel/semipermanente",
                "Reinforced gel / gel polish overlay", "47.90", 60, "2.90"),
    ServiceSpec("rimozione_gel_fortificante", "allungamento",
                "Rimozione gel/softgel/acrilico + Manicure flash + fortificante",
                "Gel/softgel/acrylic removal + express manicure + strengthener", "28.90", 30, "1.70"),
    ServiceSpec("rimozione_gel_semi", "allungamento",
                "Rimozione gel/softgel/acrilico + Manicure flash + semipermanente",
                "Gel/softgel/acrylic removal + express manicure + gel polish", "40.90", 60, "2.30"),
    # Pedicure
    ServiceSpec("pedi_flash_semi", "pedicure", "Pedicure flash con semipermanente",
                "Express pedicure with gel polish", "31.90", 30, "1.80"),
    ServiceSpec("pedi_estetico_semi", "pedicure", "Pedicure estetico con semipermanente + crema idratante",
                "Beauty pedicure with gel polish + moisturiser", "39.90", 30, "2.10"),
    ServiceSpec("pedi_profondo_semi", "pedicure", "Pedicure profondo con semipermanente",
                "Deep pedicure with gel polish", "53.90", 60, "2.80"),
    ServiceSpec("pedi_estetico_smalto", "pedicure", "Pedicure estetico con smalto o fortificante",
                "Beauty pedicure with polish or strengthener", "26.90", 30, "1.40"),
    ServiceSpec("pedi_profondo_smalto", "pedicure", "Pedicure profondo con smalto o fortificante",
                "Deep pedicure with polish or strengthener", "36.90", 60, "2.00"),
    ServiceSpec("pedi_kids", "pedicure", "Pedicure Kids (-14)", "Kids pedicure (under 14)", "10.00", 30, "0.50"),
    ServiceSpec("pedi_rimozione_flash", "pedicure", "Rimozione semi + Pedicure flash + fortificante",
                "Gel polish removal + express pedicure + strengthener", "30.90", 30, "1.60"),
    ServiceSpec("pedi_rimozione_estetico", "pedicure", "Rimozione semi + Pedicure estetico + fortificante",
                "Gel polish removal + beauty pedicure + strengthener", "35.90", 30, "1.90"),
    ServiceSpec("pedi_rimozione_profondo", "pedicure", "Rimozione semi + Pedicure profondo + fortificante",
                "Gel polish removal + deep pedicure + strengthener", "46.90", 60, "2.50"),
    # Decorazioni (aggiuntivi): senza tempo, o con il tempo che il listino aggiunge.
    ServiceSpec("dec_french", "decorazioni", "French / punto / linea / 5 colori",
                "French / dot / line / 5 colours", "5.00", 10, "0.40", addon=True, weight=8),
    ServiceSpec("dec_babyboomer", "decorazioni", "Baby Boomer / aura / blooming / carey / multilinea e colore",
                "Baby boomer / aura / blooming / tortoiseshell / multiline and colour", "12.00", 30, "1.20",
                addon=True, adds_time=True, weight=2.5),
    ServiceSpec("dec_effetto", "decorazioni", "Effetto speciale (glazed / cromo / cat eye)",
                "Special effect (glazed / chrome / cat eye)", "6.00", 10, "0.80", addon=True, weight=5),
    ServiceSpec("dec_art_semplice_2", "decorazioni", "Nail Art semplice (2 unghie)",
                "Simple nail art (2 nails)", "2.00", 5, "0.20", addon=True, weight=6),
    ServiceSpec("dec_art_intermedia_2", "decorazioni", "Nail Art intermedia (2 unghie)",
                "Intermediate nail art (2 nails)", "5.00", 10, "0.40", addon=True, weight=4),
    ServiceSpec("dec_art_premium_2", "decorazioni", "Nail Art premium (2 unghie)",
                "Premium nail art (2 nails)", "11.00", 30, "0.90", addon=True, adds_time=True, weight=1.2),
    ServiceSpec("dec_art_intermedia_10", "decorazioni", "Nail Art intermedia (10 unghie)",
                "Intermediate nail art (10 nails)", "20.00", 30, "1.50", addon=True, adds_time=True, weight=1),
    ServiceSpec("dec_art_premium_10", "decorazioni", "Nail Art premium (10 unghie)",
                "Premium nail art (10 nails)", "40.00", 60, "2.80", addon=True, adds_time=True, weight=0.4),
    # Extra (aggiuntivi senza tempo)
    ServiceSpec("ex_base_plus", "extra", "Base PLUS semipermanente", "Gel polish PLUS base", "2.00", 5, "0.40",
                addon=True, addon_for=SEMI, weight=9),
    ServiceSpec("ex_cuticole", "extra", "Taglio e rimozione delle cuticole", "Cuticle cutting and removal",
                "5.00", 10, "0.20", addon=True, weight=3),
    ServiceSpec("ex_smalto", "extra", "Extra smalto", "Extra polish", "5.00", 10, "0.50", addon=True, weight=1.5),
    ServiceSpec("ex_rimozione", "extra", "Rimozione gel/softgel/acrilico", "Gel/softgel/acrylic removal",
                "15.00", 15, "0.90", addon=True, addon_for=SEMI_MANI + ("mani_smalto",) + GEL + SOFTGEL,
                weight=0.8),
    ServiceSpec("ex_1unghia_semi", "extra", "Ricostruzione 1 unghia con semipermanente",
                "One-nail repair with gel polish", "3.00", 5, "0.30", addon=True, addon_for=SEMI_MANI, weight=2),
    ServiceSpec("ex_1unghia_gel", "extra", "Ricostruzione 1 unghia in gel", "One-nail gel repair",
                "5.50", 10, "0.60", addon=True, addon_for=GEL, weight=1),
    ServiceSpec("ex_1unghia_softgel", "extra", "Allungamento 1 unghia in Softgel", "One-nail softgel extension",
                "4.50", 10, "0.50", addon=True, addon_for=SOFTGEL, weight=1),
)

# ---- Chi fa cosa ------------------------------------------------------------------

_MANI_ADULTI = ("mani_flash_semi", "mani_spa_semi", "mani_smalto", "mani_rimozione_semi")
_ALLUNGAMENTO = ("ricostruzione", "ritocco_gel", "softgel", "ritocco_softgel", "livellamento",
                 "rimozione_gel_fortificante", "rimozione_gel_semi")
_PEDI_ADULTI = ("pedi_flash_semi", "pedi_estetico_semi", "pedi_profondo_semi", "pedi_estetico_smalto",
                "pedi_profondo_smalto", "pedi_rimozione_flash", "pedi_rimozione_estetico",
                "pedi_rimozione_profondo")
_DECORAZIONI = tuple(s.key for s in SERVICES if s.category == "decorazioni")
_DECORAZIONI_BASE = ("dec_french", "dec_effetto", "dec_art_semplice_2", "dec_art_intermedia_2")
_EXTRA = tuple(s.key for s in SERVICES if s.category == "extra")
_EXTRA_BASE = ("ex_base_plus", "ex_cuticole", "ex_smalto", "ex_1unghia_semi")

ONICOTECNICA = _MANI_ADULTI + _ALLUNGAMENTO + _DECORAZIONI + _EXTRA
ONICOTECNICA_PEDICURE = ONICOTECNICA + _PEDI_ADULTI + ("mani_kids",)
ESTETISTA = _MANI_ADULTI + ("mani_kids",) + _PEDI_ADULTI + ("pedi_kids",) + _DECORAZIONI_BASE + _EXTRA_BASE

OPERATORS = (
    # Prati (salone 9:30–20:00)
    OperatorSpec("martina", "Martina", "Colasanti", "Responsabile di sede · Onicotecnica", "#A8696F", "17.50",
                 "prati", (ShiftSpec((TUE, WED, THU, FRI, SAT), "09:30", "18:30", "13:30", "14:30"),),
                 ONICOTECNICA),
    OperatorSpec("giulia", "Giulia", "Ferrante", "Onicotecnica", "#E5989B", "15.00",
                 "prati", (ShiftSpec((MON, TUE, WED, THU, FRI), "11:00", "20:00", "15:00", "16:00"),),
                 ONICOTECNICA_PEDICURE),
    OperatorSpec("sara", "Sara", "Pellegrini", "Estetista · Pedicure", "#6D597A", "14.50",
                 "prati", (ShiftSpec((MON, WED, THU, FRI, SAT), "09:30", "17:30", "13:00", "14:00"),),
                 ESTETISTA),
    # Africano (10:00–19:30)
    OperatorSpec("chiara", "Chiara", "Marchetti", "Responsabile di sede · Onicotecnica", "#355070", "17.50",
                 "africano", (ShiftSpec((TUE, WED, THU, FRI, SAT), "10:00", "19:00", "14:00", "15:00"),),
                 ONICOTECNICA),
    OperatorSpec("federica", "Federica", "Lombardi", "Onicotecnica", "#E07A5F", "15.00",
                 "africano", (ShiftSpec((MON, TUE, WED, THU, FRI), "10:30", "19:30", "14:30", "15:30"),),
                 ONICOTECNICA_PEDICURE),
    OperatorSpec("noemi", "Noemi", "Santoro", "Estetista · Pedicure", "#2A9D8F", "14.50",
                 "africano", (ShiftSpec((MON, TUE, THU, FRI, SAT), "10:00", "18:00", "13:30", "14:30"),),
                 ESTETISTA),
    # Gira fra le due sedi: lunedì–mercoledì a Prati, giovedì–sabato ad Africano.
    OperatorSpec("alessia", "Alessia", "Rinaldi", "Nail artist · Prati e Africano", "#B08968", "16.00", "",
                 (ShiftSpec((MON, TUE, WED), "10:00", "19:00", "14:00", "15:00", location="prati"),
                  ShiftSpec((THU, FRI, SAT), "10:00", "19:00", "14:00", "15:00", location="africano")),
                 ONICOTECNICA),
)

# ---- Le clienti -------------------------------------------------------------------

HABITS = (
    HabitSpec("semi", 34, (14, 24),
              (("mani_flash_semi", 62), ("mani_spa_semi", 26), ("mani_rimozione_semi", 6), ("rimozione_gel_semi", 2)),
              (("pedi_flash_semi", 0.10), ("pedi_estetico_semi", 0.06))),
    HabitSpec("gel", 12, (18, 28),
              (("ritocco_gel", 74), ("ricostruzione", 16), ("rimozione_gel_semi", 5), ("rimozione_gel_fortificante", 5))),
    HabitSpec("softgel", 11, (18, 26),
              (("ritocco_softgel", 64), ("softgel", 30), ("rimozione_gel_semi", 6))),
    HabitSpec("livellamento", 8, (16, 26), (("livellamento", 85), ("mani_flash_semi", 15)),
              (("pedi_estetico_semi", 0.08),)),
    HabitSpec("pedi", 15, (24, 40),
              (("pedi_estetico_semi", 38), ("pedi_flash_semi", 30), ("pedi_profondo_semi", 18),
               ("pedi_rimozione_estetico", 5), ("pedi_rimozione_flash", 5), ("pedi_rimozione_profondo", 4)),
              (("mani_flash_semi", 0.18),)),
    HabitSpec("classico", 9, (20, 35),
              (("mani_smalto", 55), ("mani_rimozione_semi", 20), ("pedi_estetico_smalto", 15),
               ("pedi_profondo_smalto", 10))),
    HabitSpec("uomo", 0, (28, 50),
              (("mani_smalto", 55), ("pedi_estetico_smalto", 25), ("pedi_profondo_smalto", 20))),
    HabitSpec("kids", 0, (40, 80), (("mani_kids", 70), ("pedi_kids", 30))),
)

FIRST_NAMES = (
    "Giulia", "Francesca", "Chiara", "Sara", "Martina", "Valentina", "Alessia", "Federica", "Elisa",
    "Silvia", "Laura", "Elena", "Paola", "Roberta", "Ilaria", "Claudia", "Beatrice", "Alice", "Aurora",
    "Sofia", "Camilla", "Ludovica", "Benedetta", "Arianna", "Noemi", "Giorgia", "Serena", "Veronica",
    "Simona", "Daniela", "Manuela", "Cristina", "Monica", "Barbara", "Stefania", "Michela", "Eleonora",
    "Irene", "Marta", "Anna", "Maria", "Lucia", "Carlotta", "Rebecca", "Gaia", "Matilde", "Emma",
    "Ginevra", "Viola", "Bianca", "Nicole", "Jessica", "Debora", "Erika", "Cinzia", "Patrizia",
    "Antonella", "Rossella", "Tiziana", "Sabrina", "Elisabetta", "Margherita", "Costanza", "Livia",
    "Flavia", "Ottavia", "Agnese", "Diletta", "Miriam", "Teresa", "Giada", "Asia", "Melissa", "Greta",
    "Ambra", "Angela", "Lorena", "Alessandra", "Caterina", "Rachele", "Valeria", "Sonia", "Nadia",
    "Luisa", "Giovanna", "Carla", "Rita", "Mara", "Vanessa", "Marika",
)
MALE_FIRST_NAMES = (
    "Marco", "Luca", "Andrea", "Alessandro", "Davide", "Francesco", "Matteo", "Simone", "Stefano",
    "Riccardo", "Fabio", "Paolo", "Giorgio", "Lorenzo", "Daniele",
)
KID_FIRST_NAMES = ("Emma", "Sofia", "Aurora", "Ginevra", "Viola", "Matilde", "Gaia", "Bianca")
LAST_NAMES = (
    "Rossi", "Russo", "Ferrari", "Esposito", "Bianchi", "Romano", "Colombo", "Ricci", "Marino", "Greco",
    "Bruno", "Gallo", "Conti", "De Luca", "Mancini", "Costa", "Giordano", "Rizzo", "Moretti", "Barbieri",
    "Fontana", "Mariani", "Caruso", "Ferrara", "Galli", "Martini", "Leone", "Longo", "Gentile",
    "Martinelli", "Vitale", "Serra", "Coppola", "De Santis", "D'Angelo", "Parisi", "Villa", "Conte",
    "Ferraro", "Ferri", "Fabbri", "Bianco", "Marini", "Grasso", "Valentini", "Messina", "Sala",
    "De Angelis", "Gatti", "Palumbo", "Sanna", "Farina", "Rizzi", "Monti", "Cattaneo", "Morelli",
    "Amato", "Silvestri", "Mazza", "Testa", "Grassi", "Pellegrino", "Carbone", "Giuliani", "Benedetti",
    "Barone", "Rossetti", "Caputo", "Montanari", "Guerra", "Palmieri", "Bernardi", "Martino", "Fiore",
    "De Rosa", "Ferretti", "Bellini", "Basile", "Riva", "Donati", "Piras", "Vitali", "Battaglia",
    "Sartori", "Neri", "Costantini", "Milani", "Pagano", "Ruggiero", "Sorrentino", "D'Amico", "Orlando",
    "Bassi", "Valente", "Colonna", "Tedesco", "Proietti", "Ceccarelli", "Mastrangelo", "Cerroni",
    "Lucarelli", "Sabatini", "Tomassini", "Pietrangeli", "Massimi", "Ciampi", "Natali", "Federici",
    "Valeri", "Di Giacomo", "Del Vecchio", "Fiorentini", "Petrucci", "Graziani", "Angelini",
)

ORIGINS_HISTORIC = (
    ("Flowww (importata)", 55), ("Passaparola", 20), ("Instagram", 12), ("Google", 10), ("Sito web", 3),
)
ORIGINS_NEW = (("Instagram", 38), ("Google", 25), ("Passaparola", 25), ("Sito web", 8), ("TikTok", 4))

LABELS = (
    ("vip", "VIP", "#F5D0A9"), ("loyal", "Fedele", "#DCEFEA"), ("new", "Nuova", "#DBEAFE"),
    ("bride", "Sposa", "#FCE7F3"), ("student", "Studentessa", "#EDE9FE"),
)

NOTES = (
    "Preferisce forme a mandorla.",
    "Allergica al nichel: usare solo strumenti in acciaio chirurgico.",
    "Unghie sottili e fragili: proporre sempre la Base PLUS.",
    "Ama i colori nude e il rosa cipria.",
    "Forma squadrata corta, niente allungamento.",
    "Cuticole molto secche: consigliare l'olio cuticole.",
    "Arriva sempre con qualche minuto di anticipo.",
    "Diabetica: pedicure delicato, niente strumenti taglienti.",
    "Chiede sempre la french bianca.",
    "Lavora con le mani (pasticcera): smalto resistente, lunghezza corta.",
    "Sensibile all'acetone: rimozione con prodotto delicato.",
    "Preferisce la postazione vicino alla finestra.",
)
BLACKLIST_REASONS = (
    "Tre appuntamenti saltati senza avvisare.",
    "Appuntamenti saltati più volte, non risponde più al telefono.",
)
CANCEL_REASONS = ("Imprevisto di lavoro", "Malattia", "Figlio con la febbre", "Ha spostato a un altro giorno")
NO_SHOW_REASONS = ("Non si è presentata", "Non risponde al telefono")
VISIT_NOTES = (
    "Prima volta da noi: vuole una forma a mandorla naturale, colore nude.",
    "Porta una foto per la nail art.",
    "Unghia rotta sull'anulare sinistro: ricostruire.",
    "Vuole provare il cat eye.",
    "Colore rosso per le feste.",
)
APP_NOTES = (
    "Vorrei un colore nude, grazie!",
    "Arrivo con 5 minuti di ritardo, scusate.",
    "Posso portare una foto per la nail art?",
)

# ---- Magazzino --------------------------------------------------------------------

SUPPLIERS = (
    SupplierSpec("laboratorio", "Laboratorio Cosmetico Romano S.r.l.", "ordini@laboratorio-cosmetico.example.com",
                 notes="Produce la linea NCN: smalti vegan 15-free, oli e creme."),
    SupplierSpec("nailpro", "Nail Pro Distribuzione", "ordini@nailpro.example.com",
                 notes="Gel, basi, top e semipermanenti professionali."),
    SupplierSpec("forniture", "Forniture Estetica Lazio", "vendite@forniture-estetica.example.com",
                 notes="Lime, buffer, tips e monouso."),
)
PRODUCT_CATEGORIES = (
    ("smalti", "Smalti NCN vegan 15-free", "#F9DCDC"),
    ("cura", "Cura mani e piedi", "#DCEFEA"),
    ("kit", "Kit e idee regalo", "#FCEBD7"),
    ("tecnico", "Materiale tecnico", "#E8E6F4"),
    ("consumabili", "Consumabili", "#EDEDED"),
)


NCN = "New Concept Nails"


def _smalto(key, colour, prati, africano, weight):
    return ProductSpec(
        key, f"Smalto NCN vegan 15-free · {colour} 10 ml", "smalti", "laboratorio", "retail", "4.20", "12.90",
        3, {"prati": prati, "africano": africano}, reorder_qty=12, unit="pz", weight=weight, brand=NCN,
    )


PRODUCTS = (
    _smalto("smalto_nude", "Nude Rosé", 9, 6, 3),
    _smalto("smalto_rosso", "Rosso Roma", 7, 2, 3),  # sotto scorta ad Africano
    _smalto("smalto_bordeaux", "Bordeaux Velluto", 8, 5, 2),
    _smalto("smalto_mandorla", "Latte di Mandorla", 10, 7, 2),
    _smalto("smalto_pesca", "Pesca", 6, 4, 1.5),
    _smalto("smalto_lilla", "Lilla", 5, 5, 1),
    _smalto("smalto_nero", "Nero Notte", 4, 4, 1),
    _smalto("smalto_oro", "Oro Glitter", 6, 3, 1.5),
    ProductSpec("olio", "Olio cuticole NCN 15 ml", "cura", "laboratorio", "retail", "2.80", "9.90",
                4, {"prati": 12, "africano": 3}, reorder_qty=12, unit="pz", weight=3, brand=NCN),  # sotto scorta ad Africano
    ProductSpec("crema_mani", "Crema mani NCN 75 ml", "cura", "laboratorio", "retail", "4.50", "14.90",
                3, {"prati": 8, "africano": 6}, reorder_qty=10, unit="pz", weight=2, brand=NCN),
    ProductSpec("crema_piedi", "Crema piedi NCN 75 ml", "cura", "laboratorio", "retail", "4.20", "13.90",
                3, {"prati": 5, "africano": 4}, reorder_qty=10, unit="pz", weight=1, brand=NCN),
    ProductSpec("kit", "Kit cura unghie a casa NCN", "kit", "laboratorio", "retail", "11.00", "29.90",
                2, {"prati": 4, "africano": 3}, reorder_qty=6, unit="pz", weight=0.8, brand=NCN),
    ProductSpec("base", "Base semipermanente 15 ml", "tecnico", "nailpro", "internal", "9.50", "0",
                3, {"prati": 1, "africano": 4}, reorder_qty=6, unit="pz", weekly_use=1),  # sotto scorta a Prati
    ProductSpec("top", "Top coat lucido 15 ml", "tecnico", "nailpro", "internal", "9.50", "0",
                3, {"prati": 5, "africano": 4}, reorder_qty=6, unit="pz", weekly_use=1),
    ProductSpec("gel", "Gel costruttore rosa 50 g", "tecnico", "nailpro", "internal", "24.00", "0",
                2, {"prati": 3, "africano": 3}, reorder_qty=4, unit="pz", weekly_use=1),
    ProductSpec("remover", "Rimuovi semipermanente 500 ml", "tecnico", "nailpro", "internal", "8.90", "0",
                2, {"prati": 4, "africano": 1}, reorder_qty=6, unit="pz", weekly_use=1),  # sotto scorta ad Africano
    ProductSpec("lime", "Lime 100/180 · confezione da 50", "consumabili", "forniture", "internal", "12.00", "0",
                2, {"prati": 5, "africano": 4}, reorder_qty=6, unit="conf", weekly_use=1),
    ProductSpec("tips", "Tips Softgel · confezione da 500", "consumabili", "forniture", "internal", "19.00", "0",
                1, {"prati": 2, "africano": 2}, reorder_qty=2, unit="conf"),
    ProductSpec("cleaner", "Cleaner 500 ml", "consumabili", "forniture", "internal", "7.50", "0",
                2, {"prati": 3, "africano": 3}, reorder_qty=4, unit="pz"),
)

PROFILE = ShowcaseProfile(
    slug="newconceptnails",
    name="New Concept Nails",
    brand_color="#A8696F",  # rosa antico, leggibile con il testo bianco dei bottoni
    hours=_week("09:30", "20:00"),
    locations=(
        LocationSpec("prati", "Prati", "Via Tacito 28/30, 00193 Roma (Metro Lepanto)", "+39 379 105 6553"),
        LocationSpec("africano", "Africano", "Via Eritrea 70G/70H, 00199 Roma (Metro Sant'Agnese-Annibaliano)",
                     "+39 379 105 6553", hours=_week("10:00", "19:30")),
    ),
    accounts=(
        AccountSpec("titolare@newconceptnails.demo", "Titolare", "New Concept Nails", owner=True),
        AccountSpec("reception.prati@newconceptnails.demo", "Reception", "Prati",
                    role="Front desk", locations=("prati",)),
        AccountSpec("reception.africano@newconceptnails.demo", "Reception", "Africano",
                    role="Front desk", locations=("africano",)),
    ),
    categories=CATEGORIES,
    services=SERVICES,
    operators=OPERATORS,
    habits=HABITS,
    # Per due sedi con sette operatrici e quattro-sei visite a testa al giorno
    # servono centinaia di clienti: con ottanta ognuna sarebbe venuta ogni due
    # giorni, e in Analisi la frequenza media e le clienti nuove del mese
    # sarebbero state numeri da salone finto.
    clients=560,
    kids=6,
    first_names=FIRST_NAMES,
    male_first_names=MALE_FIRST_NAMES,
    kid_first_names=KID_FIRST_NAMES,
    last_names=LAST_NAMES,
    origins_historic=ORIGINS_HISTORIC,
    origins_new=ORIGINS_NEW,
    labels=LABELS,
    notes=NOTES,
    blacklist_reasons=BLACKLIST_REASONS,
    cancel_reasons=CANCEL_REASONS,
    no_show_reasons=NO_SHOW_REASONS,
    visit_notes=VISIT_NOTES,
    app_notes=APP_NOTES,
    suppliers=SUPPLIERS,
    product_categories=PRODUCT_CATEGORIES,
    products=PRODUCTS,
    absences=(
        AbsenceSpec("giulia", 8, 3, "vacation", "Ferie"),
        AbsenceSpec("noemi", 15, 2, "vacation", "Ferie"),
        AbsenceSpec("federica", -40, 1, "sick"),
        AbsenceSpec("chiara", -24, 1, "training", "Corso di aggiornamento nail art"),
    ),
    automations=(
        AutomationSpec("Promemoria 24 ore prima", "appointment_upcoming", "before", 24, "hours",
                       "Ciao {nome}, ti ricordiamo l'appuntamento di domani alle {ora} da New Concept Nails "
                       "{sede}. Se non puoi venire avvisaci rispondendo a questo messaggio."),
        AutomationSpec("Richiesta recensione", "visit_completed", "after", 2, "hours",
                       "Grazie per essere passata da New Concept Nails! Ti piacciono le tue unghie? "
                       "Lasciaci una recensione: ci aiuta tantissimo."),
        AutomationSpec("Ci manchi", "client_inactive", "after", 45, "days",
                       "Ciao {nome}, è da un po' che non ci vediamo! Le tue unghie meritano una coccola: "
                       "prenota dall'app quando vuoi."),
    ),
    loyalty={
        "name": "NCN Club", "earn_ratio": "1", "reward_value": "10.00", "threshold": 250,
        "points_expiry_months": 12,
    },
    package={
        "name": "5 Manicure flash con semipermanente",
        "description": "Cinque sedute di Manicure flash con semipermanente da usare entro sei mesi.",
        "price": "112.00", "service": "mani_flash_semi", "qty": 5, "validity_days": 180, "buyers": 8,
    },
    welcome_coupon={"code": "BENVENUTA10", "percent": "10", "valid_days": 365, "use_rate": 0.5},
    gift_card_values=("30.00", "50.00", "50.00", "80.00", "100.00"),
    communication={
        "title": "Natale da New Concept Nails",
        "body": "Quest'anno regala una gift card New Concept Nails: la trovi in salone a Prati e ad "
                "Africano, da 30 € in su. Buone feste!",
        "labels": ("loyal", "vip"),
    },
    privacy_holder="New Concept Nails — salone dimostrativo con dati di prova (clienti e numeri inventati).",
    male_habit="uomo",
    kid_habit="kids",
    blacklist_habits=("semi", "pedi"),
    bride_note="Sposa a giugno: prova della nail art a maggio.",
)
