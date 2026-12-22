"""Il modulo di accesso a /admin/ (config/unfold.py), con i tetti ai tentativi
della pagina di accesso della dashboard: la password è la stessa, e contano
sugli stessi contatori."""

from django.core.exceptions import ValidationError
from unfold.forms import AuthenticationForm

from .login_attempts import hit_login, reset_account


class AdminLoginForm(AuthenticationForm):
    def clean(self):
        email = self.cleaned_data.get("username")
        if email and not hit_login(self.request, email):
            raise ValidationError("Troppi tentativi di accesso: riprova tra qualche minuto", code="throttled")
        cleaned = super().clean()  # password sbagliata: si ferma qui
        if email:
            reset_account(email)
        return cleaned
