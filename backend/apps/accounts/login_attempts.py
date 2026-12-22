"""Il tetto ai tentativi di password su un account, uguale da ogni porta.

Stava dentro il login, e l'accettazione di un invito (che a un account già
esistente chiede la sua password) contava solo l'IP: chi poteva invitare
faceva un invito all'email di un'altra persona e da lì le provava le password
senza il limite del login (04-11 della revisione del 22/12/2026).
"""

import hashlib

from common import ratelimit

# Tentativi di accesso staff. Le due chiavi servono a scopi diversi: quella per
# account ferma chi prova mille password su una casella conosciuta, quella per IP
# ferma chi prova la stessa password su mille caselle. Nessun blocco permanente:
# la finestra scade da sola, altrimenti basterebbe sbagliare apposta la password
# di una collega per tenerla fuori dal gestionale. Un accesso riuscito azzera il
# contatore dell'account, così chi conosce la propria password non paga i
# tentativi di altri.
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_PER_ACCOUNT = 10
LOGIN_MAX_PER_IP = 50


def login_account_key(email: str) -> str:
    """Chiave del contatore per account, di lunghezza sempre accettabile.

    L'email arriva dal client senza nessuna validazione e finiva tale e quale
    dentro `RateLimitCounter.key`, che è un CharField(200): bastava mandarne una
    di trecento caratteri per far esplodere l'INSERT con un DataError, cioè un
    500 su un endpoint pubblico (su PostgreSQL; su sqlite passava e basta).
    Oltre una lunghezza plausibile si usa l'impronta: la chiave resta univoca e
    corta, e il caso normale resta leggibile in tabella.
    """
    normalized = email.lower()
    if len(normalized) > 120:
        normalized = hashlib.sha256(normalized.encode("utf-8", "replace")).hexdigest()
    return f"login-account:{normalized}"


def hit_account(email: str) -> bool:
    """Conta un tentativo di password sull'account; falso oltre il tetto."""
    return ratelimit.hit(login_account_key(email), LOGIN_MAX_PER_ACCOUNT, LOGIN_WINDOW_SECONDS)


def hit_login(request, email: str) -> bool:
    """Conta un tentativo da una pagina di accesso (dashboard, /admin/), per
    indirizzo e per account; falso oltre uno dei due tetti."""
    ip_ok = ratelimit.hit(f"login-ip:{ratelimit.ip_key(request)}", LOGIN_MAX_PER_IP, LOGIN_WINDOW_SECONDS)
    account_ok = hit_account(email)
    return ip_ok and account_ok


def reset_account(email: str) -> None:
    """La password era giusta: il contatore dell'account riparte da zero."""
    ratelimit.reset(login_account_key(email))
