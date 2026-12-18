"""Basi e aiuti comuni ai test dei consensi.

Le richieste passano dall'HTTP vero (client di test di Django, token staff o
cliente), perché permessi, schemi e forma delle risposte sono parte di ciò che
si prova. I membri staff hanno un ruolo di prova con un nome che non è quello
di un ruolo di sistema.
"""

import base64
import datetime as dt
import io
import shutil
import tempfile

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.catalog.models import Service, ServiceCategory
from apps.clients.models import Client
from apps.core.models import Salon
from common.testing import bearer, client_bearer, post_json, put_json

from ..models import ConsentDocument


def png_data_url(width: int = 300, height: int = 120) -> str:
    """Una firma finta ma vera: un PNG con un tratto, come data URL."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (width, height), (255, 255, 255, 0))
    ImageDraw.Draw(img).line((10, height - 20, width - 10, 20), fill=(20, 20, 20, 255), width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class ConsentsTestCase(TestCase):
    """Salone, una cliente con telefono, il titolare e un servizio «Laser»."""

    def setUp(self):
        self._media = tempfile.mkdtemp(prefix="consents-media-")
        media = override_settings(MEDIA_ROOT=self._media)
        media.enable()
        self.addCleanup(media.disable)
        self.addCleanup(shutil.rmtree, self._media, ignore_errors=True)

        from apps.accounts.models import Membership, User

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        self.owner = User.objects.create_user(email="sole@theparlour.it", password="x" * 12)
        Membership.objects.create(user=self.owner, salon=self.salon, is_owner=True)
        self.auth = bearer(self.owner, self.salon)
        self.client_obj = Client.objects.create(
            salon=self.salon,
            first_name="Sofia",
            last_name="Ricci",
            phone="+393331112222",
            consents={"privacy": False, "marketing": True, "card_charge": False},
        )
        self.client_auth = client_bearer(self.client_obj)
        self.category = ServiceCategory.objects.create(salon=self.salon, name_it="Viso")
        self.laser = Service.objects.create(
            salon=self.salon, category=self.category, name_it="Laser", duration_min=30, price="80.00"
        )
        self.manicure = Service.objects.create(
            salon=self.salon, category=self.category, name_it="Manicure", duration_min=30, price="25.00"
        )

    # ---- impostazioni ----

    def enable_app(self, *, health: bool = True):
        """Accende «Privacy e consensi» nell'app (e la dichiarazione di salute), come il titolare."""
        from ..models import ConsentSettings

        ConsentSettings.objects.update_or_create(
            salon=self.salon, defaults={"app_enabled": True, "app_health": health}
        )

    # ---- staff ----

    def staff_with(self, scopes, email="reception@theparlour.it"):
        """Header di un membro con un ruolo di prova e solo questi permessi."""
        from apps.accounts.models import Membership, Role, User

        user = User.objects.create_user(email=email, password="x" * 12)
        role = Role.objects.create(salon=self.salon, name=f"Ruolo prova {email}", scopes=list(scopes))
        Membership.objects.create(user=user, salon=self.salon, role=role, is_owner=False)
        return bearer(user, self.salon)

    def get(self, url, auth=None, **params):
        return self.client.get(url, params, **(auth or self.auth))

    def post(self, url, data, auth=None):
        return post_json(self.client, url, data, **(auth or self.auth))

    def put(self, url, data, auth=None):
        return put_json(self.client, url, data, **(auth or self.auth))

    # ---- dati ----

    def make_doc(self, **kwargs) -> ConsentDocument:
        """Un modulo creato dall'API, come lo crea la dashboard."""
        body = {
            "kind": "informed",
            "title_it": "Consenso informato laser",
            "body_it": "Dichiaro di essere stata informata sui rischi del trattamento laser.",
            "warnings_it": "Non esporsi al sole per 15 giorni.",
            "service_ids": [self.laser.id],
        }
        body.update(kwargs)
        res = self.post("/api/consents/documents", body)
        self.assertEqual(res.status_code, 200, res.content)
        return ConsentDocument.objects.get(pk=res.json()["id"])

    def sign(self, doc, *, client=None, **kwargs):
        """Firma sul tablet in salone (titolare); ritorna la risposta."""
        client = client or self.client_obj
        body = {"document_id": doc.id, "channel": "tablet", "signature_png": png_data_url()}
        body.update(kwargs)
        return self.post(f"/api/consents/clients/{client.id}/signatures", body)

    def appointment(self, services, *, days=3, client=None, status="confirmed"):
        """Una visita fra `days` giorni alle 10 (ora del salone) con questi servizi."""
        from apps.agenda.models import Appointment, AppointmentService
        from apps.staff.models import Operator

        operator = getattr(self, "_operator", None)
        if operator is None:
            operator = self._operator = Operator.objects.create(
                salon=self.salon, first_name="Giulia", last_name="Bianchi"
            )
        day = timezone.localdate() + dt.timedelta(days=days)
        start = timezone.make_aware(dt.datetime.combine(day, dt.time(10, 0)))
        appt = Appointment.objects.create(
            salon=self.salon,
            client=client or self.client_obj,
            operator=operator,
            start=start,
            status=status,
        )
        for i, service in enumerate(services):
            AppointmentService.objects.create(
                appointment=appt,
                service=service,
                operator=operator,
                duration_min=service.duration_min,
                price=service.price,
                order=i,
            )
        return appt
