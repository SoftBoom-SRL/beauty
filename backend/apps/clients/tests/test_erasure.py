"""«Cancella i dati personali» (`clients.erasure`): la cliente sparisce, i conti del salone restano.

07-03 della revisione del 22/12/2026: una cliente venuta almeno una volta non si
poteva eliminare (la visita la protegge) e la dashboard la archiviava soltanto,
con nome, numero, note, foto, firme e salute al loro posto.
"""

import datetime as dt
import json
import os
from decimal import Decimal
from unittest import mock

import stripe
from django.apps import apps
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from apps.agenda.models import Appointment, UndoEntry, WaitlistEntry
from apps.consents.tests.base import ConsentsTestCase, png_data_url
from apps.core import external_refs
from apps.core.models import ActivityLog, OutboxEvent, SalonSettings
from apps.core.services import log_activity
from apps.integrations import sync
from apps.integrations.models import YourangEventSync
from apps.integrations.tests.base import API_SETTINGS, FakeHttp, _connection
from apps.sales.models import Sale
from apps.sales.tests.base import FakeStripeHTTP
from common.testing import postgres_row_locks

from .. import erasure
from ..models import Client, ClientNoteAttachment, TechnicalSheet

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class ErasureTestCase(ConsentsTestCase):
    """Sofia Ricci, con tutti i dati che un salone può avere di lei."""

    def setUp(self):
        super().setUp()
        Client.objects.filter(pk=self.client_obj.pk).update(
            email="sofia@example.com", birthday=dt.date(1990, 3, 15), gender="female", yourang_contact_id="c-1",
            blacklisted_at=timezone.now(), blacklist_reason="Sofia salta gli appuntamenti", origin="Instagram",
        )
        self.client_obj.refresh_from_db()
        self.url = f"/api/clients/{self.client_obj.id}/erasure"

    def erase(self, auth=None):
        with self.captureOnCommitCallbacks(execute=True):
            return self.post(self.url, {}, auth)

    def card(self) -> Client:
        return Client.objects.get(pk=self.client_obj.pk)

    def past_visit(self, **fields):
        """Una visita chiusa dieci giorni fa, con il suo incasso."""
        visit = self.appointment([self.manicure], days=-10, status="closed")
        Appointment.objects.filter(pk=visit.pk).update(**fields)
        Sale.objects.create(
            salon=self.salon, kind="checkout", appointment=visit, client=self.client_obj, total=Decimal("25.00")
        )
        visit.refresh_from_db()
        return visit

    def wherever(self, *texts) -> list[str]:
        """Le colonne di tutto il database in cui compare ancora uno di questi testi."""
        found = set()
        for model in apps.get_models():
            for row in model._base_manager.all():
                for field in model._meta.concrete_fields:
                    value = field.value_from_object(row)
                    text = json.dumps(value, default=str) if isinstance(value, (dict, list)) else str(value)
                    if any(t.lower() in text.lower() for t in texts):
                        found.add(f"{model._meta.label}.{field.name}")
        return sorted(found)


class NothingIsLeftTests(ErasureTestCase):
    TRACES = ("sofia", "ricci", "3331112222", "varicella", "lattice", "via verdi", "1990-03-15")

    def _live_a_little(self):
        """Tutto quello che lascia una cliente: dall'API dove si può, a mano il resto."""
        client = f"/api/clients/{self.client_obj.id}"
        self.enable_app()
        for url, body in (
            (f"{client}/notes", {"text": "Sofia è allergica al lattice"}),
            (f"{client}/sheets", {"category": "hair", "treatment": "Colore", "notes": "Cute sensibile al lattice"}),
        ):
            self.assertEqual(self.post(url, body).status_code, 200)
        photo = SimpleUploadedFile("sofia.png", PNG, content_type="image/png")
        res = self.client.post(f"{client}/notes/upload", data={"text": "Prima", "files": [photo]}, **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        TechnicalSheet.objects.get().photo.save("dopo.png", SimpleUploadedFile("dopo.png", PNG))
        self.assertEqual(self.sign(self.make_doc(), signer_name="Sofia Ricci").status_code, 200)
        consents = f"/api/consents/clients/{self.client_obj.id}"
        self.assertEqual(self.put(f"{consents}/health", {"allergies": "Lattice"}).status_code, 200)
        self.assertEqual(self.put(f"{consents}/preferences", {"channels": {"sms": False}}).status_code, 200)

        visit = self.past_visit(note="Sofia preferisce il pomeriggio", client_note="Sono allergica al lattice")
        gone = self.appointment([self.laser], days=4)
        res = self.post(f"/api/agenda/appointments/{gone.id}/cancel", {"reason": "Malattia — ha la varicella"})
        self.assertEqual(res.status_code, 200, res.content)
        post = self.client.post
        waiting = post(
            "/api/agenda/client/waitlist", json.dumps({"service_id": self.laser.id}),
            content_type="application/json", **self.client_auth,
        )
        # In lista nera non si iscrive da sola: la iscrive il salone.
        self.assertEqual(waiting.status_code, 403)
        entry = WaitlistEntry.objects.create(salon=self.salon, client=self.client_obj, service=self.laser)
        self.post(f"/api/agenda/waitlist/{entry.id}/contacted", {})
        self._elsewhere(visit)

    def _elsewhere(self, visit):
        from apps.accounts.services import issue_otp
        from apps.automations.models import Automation, AutomationSend
        from apps.marketing.gift_cards import create_gift_card
        from apps.shop.models import ShopOrder
        from apps.treatwell import mapping
        from apps.treatwell.models import TreatwellOp

        issue_otp(self.client_obj)
        create_gift_card(
            self.salon, Decimal("50"), buyer_client=self.client_obj, recipient_client=self.client_obj,
            recipient_name="Sofia Ricci", paid=True, paid_method="cash",
        )
        ShopOrder.objects.create(
            salon=self.salon, client=self.client_obj, number=1, status="completed", fulfilment="shipping",
            shipping_name="Sofia Ricci", shipping_address="Via Verdi 3", shipping_phone="+393331112222",
            notes="Citofono Ricci", subtotal=Decimal("20"), total=Decimal("20"),
        )
        automation = Automation.objects.create(salon=self.salon, name="Promemoria", event="appointment_created")
        AutomationSend.objects.create(
            automation=automation, client=self.client_obj, appointment=visit, key="k", status="failed",
            error="+393331112222 non è su WhatsApp",
        )
        log_activity(
            self.salon, "automation.send_failed", "WhatsApp non inviato (Promemoria) a Sofia: +393331112222 assente",
            payload={"automation_id": automation.id, "appointment_id": visit.id},
        )
        YourangEventSync.objects.create(appointment=visit, remote_client="+393331112222|Sofia Ricci")
        customer = {"full_name": "Sofia Ricci", "phone": "+393331112222"}
        TreatwellOp.objects.create(
            salon=self.salon, appointment=visit, kind="book", status="done", payload={"customer": customer},
            result={"tried": [{"customer": customer}]},
        )
        mapping.link(self.salon, mapping.CUSTOMER, 77, self.client_obj)
        external_refs.link(self.salon, "areabeauty", "cliente", "12", self.client_obj)
        for status in ("sent", "failed", "pending"):
            OutboxEvent.objects.create(
                salon=self.salon, event_type="visit.completed", status=status,
                payload={"client_id": self.client_obj.id, "client_name": "Sofia Ricci"},
            )
        # Una visita di prova poi eliminata: nel registro resta solo la riga.
        log_activity(self.salon, "appointment.created", "Nuovo appuntamento per Sofia Ricci", payload={"appointment_id": 0})
        LogEntry.objects.create(
            user=self.owner, content_type=ContentType.objects.get_for_model(Client), object_id=str(self.client_obj.id),
            object_repr="Sofia Ricci", action_flag=CHANGE,
        )

    def test_no_trace_of_her_is_left_in_the_whole_database(self):
        self._live_a_little()
        files = [ClientNoteAttachment.objects.get().file.path, TechnicalSheet.objects.get().photo.path]
        self.assertTrue(all(os.path.exists(path) for path in files))
        before = self.wherever(*self.TRACES)
        for column in ("agenda.Appointment.note", "core.OutboxEvent.payload", "treatwell.TreatwellOp.payload"):
            self.assertIn(column, before)

        res = self.erase()
        self.assertEqual(res.status_code, 200, res.content)
        # Resta da consegnare la revoca del marketing: Yourang la ritrova dal numero.
        self.assertEqual(self.wherever(*self.TRACES), ["core.OutboxEvent.payload"])
        event = OutboxEvent.objects.get()
        self.assertEqual((event.event_type, event.payload["marketing"]), ("client.marketing_consent", False))
        self.assertEqual([path for path in files if os.path.exists(path)], [])
        for label in erasure.DELETED:
            self.assertFalse(apps.get_model(label).objects.filter(client=self.client_obj).exists(), label)
        self.assertEqual(UndoEntry.objects.count(), 0)

    def test_the_books_stay(self):
        self._live_a_little()
        logs = ActivityLog.objects.filter(type__startswith="appointment.").count()
        self.assertEqual(self.erase().status_code, 200)
        card = self.card()
        self.assertEqual((card.full_name, card.phone, card.is_active), ("Dati cancellati", "", False))
        self.assertIsNotNone(card.erased_at)
        self.assertEqual(Appointment.objects.filter(client=card).count(), 2)
        self.assertEqual(Sale.objects.get(client=card).total, Decimal("25.00"))
        cancelled = Appointment.objects.get(status="cancelled")
        self.assertEqual(cancelled.cancel_reason, "Malattia")  # per le statistiche
        self.assertEqual(ActivityLog.objects.filter(type__startswith="appointment.").count(), logs)
        # Un import rifatto dal gestionale di prima non deve ricrearla.
        self.assertEqual(external_refs.resolve(self.salon, "areabeauty", "cliente", "12", Client), card)
        log = ActivityLog.objects.get(type="client.erased")
        self.assertEqual((log.actor, log.payload), (self.owner, {"client_id": card.id}))

    def test_every_table_tied_to_a_client_has_a_fate(self):
        """Un modello nuovo con i dati della cliente dentro resterebbe fuori senza che nessuno lo sappia."""
        linked = {
            rel.related_model._meta.label
            for rel in Client._meta.get_fields(include_hidden=True)
            if rel.auto_created and not rel.concrete and not rel.related_model._meta.auto_created
        }
        self.assertEqual(linked, {*erasure.DELETED, *erasure.KEPT})

    def test_another_client_with_the_same_name_keeps_her_history(self):
        other = Client.objects.create(salon=self.salon, first_name="sofia", last_name="Ricci", phone="+393339998888")
        mine, hers = self.past_visit(), self.appointment([self.manicure], client=other)
        for visit in (mine, hers):
            log_activity(self.salon, "appointment.moved", "Appuntamento di Sofia Ricci spostato", payload={"appointment_id": visit.id})
        self.assertEqual(self.erase().status_code, 200)
        summaries = dict(ActivityLog.objects.filter(type="appointment.moved").values_list("payload__appointment_id", "summary"))
        self.assertEqual(
            summaries,
            {mine.id: "Appuntamento di Dati cancellati spostato", hers.id: "Appuntamento di Sofia Ricci spostato"},
        )

    def test_who_was_contacted_through_her_is_left_without_a_number(self):
        child = Client.objects.create(salon=self.salon, first_name="Anna", last_name="Ricci", contact_client=self.client_obj)
        res = self.erase()
        self.assertEqual([c["full_name"] for c in res.json()["unlinked_dependents"]], ["Anna Ricci"])
        child.refresh_from_db()
        self.assertIsNone(child.contact_client)
        # La bambina porta il suo cognome: il suo nome resta, quello di lei no.
        log = ActivityLog.objects.get(payload__client_id=child.id)
        self.assertEqual(log.summary, "Anna Ricci non si contatta più tramite Dati cancellati (archiviata)")


class WhenItIsRefusedTests(ErasureTestCase):
    def _codes(self):
        res = self.get(self.url)
        self.assertEqual(res.status_code, 200, res.content)
        return [(b["code"], b["count"], b["amount"]) for b in res.json()["blockers"]]

    def test_only_the_owner_does_it(self):
        clerk = self.staff_with(["clients", "agenda", "sales", "marketing", "team"])
        self.assertEqual(self.get(self.url, clerk).status_code, 403)
        self.assertEqual(self.erase(clerk).status_code, 403)
        self.assertEqual(self.card().first_name, "Sofia")

    def test_the_card_of_another_salon_is_not_found(self):
        from apps.core.models import Salon

        other = Client.objects.create(
            salon=Salon.objects.create(name="Altro", slug="altro"), first_name="Mia", phone="+393330001111"
        )
        self.assertEqual(self.post(f"/api/clients/{other.id}/erasure", {}).status_code, 404)
        other.refresh_from_db()
        self.assertIsNone(other.erased_at)

    def test_first_what_is_still_open_with_her(self):
        from apps.shop.models import ShopOrder

        visit = self.past_visit(deposit_status="refund_due", deposit_amount=Decimal("10"))
        Sale.objects.filter(appointment=visit).update(amount_due=Decimal("15.50"))
        self.appointment([self.manicure], days=0)
        self.appointment([self.manicure], days=5)
        ShopOrder.objects.create(
            salon=self.salon, client=self.client_obj, number=1, status="ready", subtotal=Decimal("20"), total=Decimal("20")
        )
        self.assertEqual(
            self._codes(), [("visits", 2, None), ("due", 1, "15.50"), ("refunds", 1, None), ("orders", 1, None)]
        )
        res = self.erase()
        self.assertEqual(res.status_code, 409)
        self.assertEqual(
            res.json()["detail"],
            "Dati non cancellati, la cliente ha 2 appuntamenti in agenda, deve ancora saldare € 15.50, "
            "aspetta il rimborso di una caparra, ha un ordine online non concluso",
        )
        self.assertEqual(self.card().first_name, "Sofia")
        self.assertFalse(ActivityLog.objects.filter(type="client.erased").exists())

    def test_what_is_over_does_not_stop_it(self):
        from apps.shop.models import ShopOrder

        self.past_visit(deposit_status="refunded")
        # Mai chiusa, ma è di dieci giorni fa: nessuno la aspetta.
        self.appointment([self.manicure], days=-10)
        self.appointment([self.manicure], days=5, status="cancelled")
        ShopOrder.objects.create(
            salon=self.salon, client=self.client_obj, number=1, status="refunded", subtotal=Decimal("20"), total=Decimal("20")
        )
        self.assertEqual(self._codes(), [])
        self.assertEqual(self.erase().status_code, 200)

    def test_before_asking_it_says_what_stays(self):
        from apps.marketing.gift_cards import create_gift_card

        self.past_visit()
        create_gift_card(self.salon, Decimal("50"), recipient_client=self.client_obj, paid=True, paid_method="cash")
        create_gift_card(self.salon, Decimal("30"), buyer_client=self.client_obj, recipient_name="Maria", paid=True, paid_method="cash")
        body = self.get(self.url).json()
        self.assertEqual(
            {k: body[k] for k in ("visits", "sales", "credit", "card_saved", "on_yourang", "erased_at")},
            {"visits": 1, "sales": 1, "credit": "50.00", "card_saved": False, "on_yourang": True, "erased_at": None},
        )

    def test_it_locks_the_salon_before_the_card(self):
        with postgres_row_locks(), transaction.atomic():
            self.assertEqual(self.erase().status_code, 200)


class ErasedCardTests(ErasureTestCase):
    """La scheda cancellata resta apribile dallo storico, ma non ridiventa qualcuno."""

    def setUp(self):
        super().setUp()
        self.visit = self.past_visit()
        self.assertEqual(self.erase().status_code, 200)

    def test_it_is_out_of_the_lists_and_still_opens(self):
        rows = self.get("/api/clients/").json()
        self.assertEqual(rows["count"], 0)
        body = self.get(f"/api/clients/{self.client_obj.id}").json()
        self.assertEqual((body["full_name"], body["visits"], body["phone"]), ("Dati cancellati", 1, ""))
        self.assertIsNotNone(body["erased_at"])
        history = self.get(f"/api/clients/{self.client_obj.id}/history").json()
        self.assertEqual(history["counts"]["visits"], 1)

    def test_nothing_can_be_written_on_it(self):
        base, consents = f"/api/clients/{self.client_obj.id}", f"/api/consents/clients/{self.client_obj.id}"
        doc = self.make_doc()
        calls = [
            (self.put, base, {"is_active": True}),
            (self.put, base, {"first_name": "Sofia"}),
            (self.post, f"{base}/notes", {"text": "È Sofia Ricci"}),
            (self.post, f"{base}/sheets", {"category": "hair", "treatment": "Colore"}),
            (self.post, f"{base}/blacklist", {"reason": "Sofia"}),
            (self.put, f"{consents}/health", {"allergies": "Lattice"}),
            (self.put, f"{consents}/preferences", {"marketing": True}),
            (self.post, f"{consents}/signatures", {"document_id": doc.id, "channel": "tablet", "signature_png": png_data_url()}),
        ]
        for call, url, body in calls:
            res = call(url, body)
            self.assertEqual((res.status_code, res.json()["detail"]), (409, erasure.ERASED_MESSAGE), url)
        self.assertEqual(self.client.delete(base, **self.auth).status_code, 409)
        booking = {
            "client_id": self.client_obj.id, "start": timezone.now().isoformat(), "force": True,
            "items": [{"service_id": self.manicure.id, "operator_id": self._operator.id}],
        }
        self.assertEqual(self.post("/api/agenda/appointments", booking).status_code, 404)

    def test_the_app_no_longer_opens(self):
        self.assertEqual(self.client.get("/api/auth/client/me", **self.client_auth).status_code, 401)

    def test_doing_it_again_changes_nothing(self):
        before = self.card().erased_at
        self.assertEqual(self.get(self.url).json()["blockers"], [])
        self.assertEqual(self.erase().status_code, 200)
        self.assertEqual(self.card().erased_at, before)
        self.assertEqual(ActivityLog.objects.filter(type="client.erased").count(), 1)

    def test_who_comes_back_gets_a_new_card(self):
        res = self.post("/api/clients/", {"first_name": "Sofia", "last_name": "Ricci", "phone": "333 111 2222"})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertNotEqual(res.json()["id"], self.client_obj.id)


@override_settings(**API_SETTINGS)
class YourangDoesNotBringHerBackTests(ErasureTestCase):
    """Il contatto su Yourang resta finché qualcuno non lo toglie là: la
    sincronizzazione oraria la riportava in rubrica con nome e numero."""

    def setUp(self):
        super().setUp()
        self.conn = _connection(self.salon, "org-c")
        FakeHttp.reset({"c-1": {
            "id": "c-1", "phone_number": "+393331112222", "first_name": "Sofia", "last_name": "Ricci",
            "email": "sofia@example.com",
        }})

    def sync(self):
        with mock.patch("apps.integrations.client.httpx.Client", FakeHttp):
            report = sync.sync_clients(self.conn)
            sync.sync_contact(self.conn, "c-1")
        self.assertEqual((report.errors, report.created), ([], 0))

    def test_the_hourly_sync_leaves_the_card_alone(self):
        self.past_visit()
        self.assertEqual(self.erase().status_code, 200)
        self.sync()
        self.assertEqual(Client.objects.get().full_name, "Dati cancellati")
        self.assertEqual(self.wherever("Ricci"), [])

    def test_if_she_comes_back_the_contact_is_hers_again(self):
        self.past_visit()
        self.assertEqual(self.erase().status_code, 200)
        again = Client.objects.create(salon=self.salon, first_name="Sofia", last_name="Ricci", phone="+393331112222")
        self.sync()
        again.refresh_from_db()
        self.assertEqual((again.yourang_contact_id, self.card().yourang_contact_id), ("c-1", ""))

    def test_an_old_booking_sent_again_does_not_say_who_she_was(self):
        """Yourang rimanda l'evento intero, con nome e numero, a ogni cambio di stato."""
        start = timezone.now() - dt.timedelta(days=3)
        event = {
            "client_full_name": "Sofia Ricci", "client_phone_number": "+393331112222", "status": "confirmed",
            "starting_date": start.isoformat(), "ending_date": (start + dt.timedelta(hours=1)).isoformat(),
        }
        self.appointment([self.manicure], days=-20)  # c'è un'operatrice a cui darla
        with mock.patch("apps.integrations.sync.YourangClient.get_event", return_value=event) as asked:
            visit = sync.import_event(self.conn, "ev-1")
            self.assertEqual(visit.client_id, self.client_obj.id)
            self.assertEqual(self.erase().status_code, 200)
            sync.import_event(self.conn, "ev-1")
        self.assertEqual(asked.call_count, 2)
        visit.refresh_from_db()
        self.assertEqual(visit.client_id, self.client_obj.id)
        self.assertEqual(Client.objects.count(), 1)
        self.assertEqual(self.wherever("Ricci"), [])


@override_settings(STRIPE_SECRET_KEY="sk_test_x")
class SavedCardTests(ErasureTestCase):
    def setUp(self):
        super().setUp()
        previous = stripe.default_http_client
        self.addCleanup(lambda: setattr(stripe, "default_http_client", previous))
        # La carta è nata sull'account di allora: il salone poi ne ha collegato un altro.
        Client.objects.filter(pk=self.client_obj.pk).update(
            stripe_customer_id="cus_1", stripe_payment_method_id="pm_1", stripe_account_id="acct_vecchio"
        )
        SalonSettings.objects.update_or_create(
            salon=self.salon, defaults={"stripe_account_id": "acct_nuovo", "stripe_charges_enabled": True}
        )
        self.past_visit()

    def stripe_says(self, *routes) -> FakeStripeHTTP:
        stripe.default_http_client = FakeStripeHTTP(list(routes))
        return stripe.default_http_client

    def saved(self):
        card = self.card()
        return card.stripe_customer_id, card.stripe_payment_method_id, card.stripe_account_id

    def test_it_leaves_stripe_too(self):
        http = self.stripe_says(("DELETE", "/v1/customers/cus_1", {"id": "cus_1", "deleted": True}))
        self.assertTrue(self.get(self.url).json()["card_saved"])
        self.assertFalse(self.erase().json()["card_left"])
        (call,) = http.calls
        self.assertEqual(call["headers"]["Stripe-Account"], "acct_vecchio")
        self.assertEqual(self.saved(), ("", "", ""))

    def test_if_stripe_does_not_answer_it_can_be_done_again(self):
        self.stripe_says(("DELETE", "/v1/customers/cus_1", ({"error": {"message": "giù", "type": "api_error"}}, 500)))
        with self.assertLogs("youty.stripe", level="WARNING"):
            res = self.erase()
        self.assertEqual((res.status_code, res.json()["card_left"]), (200, True))
        self.assertEqual((self.card().full_name, self.saved()[0]), ("Dati cancellati", "cus_1"))

        self.stripe_says(("DELETE", "/v1/customers/cus_1", {"id": "cus_1", "deleted": True}))
        self.assertFalse(self.erase().json()["card_left"])
        self.assertEqual(self.saved(), ("", "", ""))

    def test_a_customer_already_gone_there_is_fine(self):
        missing = {"error": {"code": "resource_missing", "message": "No such customer", "type": "invalid_request_error"}}
        self.stripe_says(("DELETE", "/v1/customers/cus_1", (missing, 404)))
        self.assertFalse(self.erase().json()["card_left"])
        self.assertEqual(self.saved(), ("", "", ""))
