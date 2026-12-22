"""Operatrici dall'API: creazione e modifica con la loro validazione, colore
in agenda, elenco (anche delle disattivate), endpoint pubblico
/public/operators (scelta stilista in prenotazione).

Caccia del 22/09:
- 09-03 / 16-04 / 04-04: le operatrici pubbliche sono quelle della sede su cui
  l'app prenota;
- 09-05 / 15-05 (C8): `include_inactive` per ritrovare le disattivate;
- 09-09 (C19): la PUT applica solo i campi presenti.

16/10: le date del rapporto di lavoro (nel team dal / fino al).
"""

import datetime as dt
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.core.models import ActivityLog, Location, Salon
from common.testing import aware, bearer, put_json

from ..models import Operator, WeeklyShift
from .base import StaffApiTestCase, _StaffSetup


class PublicOperatorsApiTests(TestCase):
    """GET /api/staff/public/operators: elenco operatrici attive, senza auth."""

    def setUp(self):
        from apps.catalog.models import Service, ServiceCategory

        self.salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        category = ServiceCategory.objects.create(salon=self.salon, name_it="Unghie")
        self.service = Service.objects.create(
            salon=self.salon,
            category=category,
            name_it="Manicure",
            duration_min=30,
            price=Decimal("20.00"),
        )
        self.op_active = Operator.objects.create(
            salon=self.salon, first_name="Giulia", last_name="Rossi", color="#AACCEE"
        )
        self.op_active.services.add(self.service)
        self.op_inactive = Operator.objects.create(
            salon=self.salon, first_name="Marta", last_name="Verdi", active=False
        )

    def test_public_operators_no_auth(self):
        resp = self.client.get(f"/api/staff/public/operators?salon={self.salon.slug}")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        ids = [o["id"] for o in data]
        self.assertIn(self.op_active.id, ids)
        self.assertNotIn(self.op_inactive.id, ids)
        active = next(o for o in data if o["id"] == self.op_active.id)
        self.assertEqual(active["service_ids"], [self.service.id])
        self.assertEqual(active["initials"], "GR")
        self.assertEqual(active["color"], "#AACCEE")

    def test_public_operators_unknown_salon_404(self):
        resp = self.client.get("/api/staff/public/operators?salon=inesistente")
        self.assertEqual(resp.status_code, 404, resp.content)


class OperatorColorApiTests(TestCase):
    """Il colore dell'operatrice in agenda è condiviso fra le postazioni."""

    def test_patch_color_is_persisted_and_logged(self):
        from apps.accounts.models import Membership, Role, User
        from apps.core.models import ActivityLog

        salon = Salon.objects.create(name="The Parlour", slug="the-parlour")
        operator = Operator.objects.create(salon=salon, first_name="Giulia", last_name="Rossi", color="#AAAAAA")
        user = User.objects.create_user(email="front@theparlour.it", password="x" * 10)
        role = Role.objects.create(salon=salon, name="Front desk di prova", scopes=["agenda"])
        Membership.objects.create(user=user, salon=salon, role=role)
        auth = bearer(user, salon)
        res = self.client.patch(f"/api/staff/{operator.id}/color", data='{"color": "#c9b8f2"}', content_type="application/json", **auth)
        self.assertEqual(res.status_code, 200, res.content)
        operator.refresh_from_db()
        self.assertEqual(operator.color, "#C9B8F2")
        self.assertTrue(ActivityLog.objects.filter(salon=salon, type="operator.updated").exists())
        res = self.client.patch(f"/api/staff/{operator.id}/color", data='{"color": "rosso"}', content_type="application/json", **auth)
        self.assertEqual(res.status_code, 400)


class OperatorValidationTests(StaffApiTestCase):
    """Colore, ciclo e ordine fuori range sono 400, non errori del database."""

    def test_invalid_color_is_refused(self):
        res = self.client.post(
            "/api/staff/",
            data=self.operator_payload(color="viola"),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(res.status_code, 400, res.content)
        self.assertFalse(Operator.objects.exists())

    def test_zero_cycle_weeks_is_refused(self):
        res = self.client.post(
            "/api/staff/",
            data=self.operator_payload(cycle_weeks=0),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(res.status_code, 400, res.content)

    def test_absurd_cycle_weeks_is_refused(self):
        res = self.client.post(
            "/api/staff/",
            data=self.operator_payload(cycle_weeks=100000),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(res.status_code, 400, res.content)

    def test_negative_order_is_refused(self):
        res = self.client.post(
            "/api/staff/",
            data=self.operator_payload(order=-3),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(res.status_code, 400, res.content)

    def test_valid_payload_creates_the_operator(self):
        res = self.client.post(
            "/api/staff/",
            data=self.operator_payload(cycle_weeks=2),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Operator.objects.get().cycle_weeks, 2)

    def test_a_user_cannot_be_linked_to_two_operators(self):
        first = Operator.objects.create(
            salon=self.salon, first_name="Anna", last_name="Bianchi", user=self.user
        )
        res = self.client.post(
            "/api/staff/",
            data=self.operator_payload(user_id=self.user.id),
            content_type="application/json",
            **self.auth,
        )
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn("Anna", res.json()["detail"])
        self.assertEqual(Operator.objects.count(), 1)
        first.refresh_from_db()
        self.assertEqual(first.user_id, self.user.id)


class ColumnLimitsTests(StaffApiTestCase):
    """Bug sospetti del 24/09, voce 21: gli schemi di operatrice e assenza non
    limitavano i testi che finiscono in colonne strette (nome e cognome 80,
    ruolo 120, nota dell'assenza 255). Su PostgreSQL la riga veniva rifiutata:
    500 invece di un errore che dice quale campo correggere."""

    def _send(self, method, url, body):
        return getattr(self.client, method)(
            url, data=json.dumps(body), content_type="application/json", **self.auth
        )

    def test_operator_texts_are_as_long_as_their_columns(self):
        operator = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="Bianchi")
        for field, size in (("first_name", 80), ("last_name", 80), ("role_title", 120)):
            res = self._send("post", "/api/staff/", self.operator_payload(**{field: "x" * (size + 1)}))
            self.assertEqual(res.status_code, 422, field)
            res = self._send("put", f"/api/staff/{operator.id}", {field: "x" * (size + 1)})
            self.assertEqual(res.status_code, 422, field)
        self.assertEqual(Operator.objects.count(), 1)
        operator.refresh_from_db()
        self.assertEqual((operator.first_name, operator.last_name, operator.role_title), ("Anna", "Bianchi", ""))
        full = self.operator_payload(first_name="x" * 80, last_name="x" * 80, role_title="x" * 120)
        self.assertEqual(self._send("post", "/api/staff/", full).status_code, 200)

    def test_the_absence_note_is_as_long_as_its_column(self):
        operator = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="Bianchi")
        body = {"date_from": "2026-08-10", "date_to": "2026-08-14", "type": "vacation", "note": "x" * 256}
        url = f"/api/staff/{operator.id}/absences"
        self.assertEqual(self._send("post", url, body).status_code, 422)
        self.assertFalse(operator.absences.exists())
        created = self._send("post", url, {**body, "note": "x" * 255})
        self.assertEqual(created.status_code, 200, created.content)
        res = self._send("put", f"{url}/{created.json()['id']}", body)
        self.assertEqual(res.status_code, 422, res.content)

    def test_the_hourly_cost_stays_within_the_column(self):
        """Stessa classe: il costo orario è numeric(10,2), e oltre i cento
        milioni PostgreSQL rifiutava la riga (un costo negativo era già un 400)."""
        operator = Operator.objects.create(salon=self.salon, first_name="Anna", last_name="Bianchi")
        res = self._send("post", "/api/staff/", self.operator_payload(hourly_cost="100000000.00"))
        self.assertEqual(res.status_code, 422, res.content)
        res = self._send("put", f"/api/staff/{operator.id}", {"hourly_cost": "100000000.00"})
        self.assertEqual(res.status_code, 422, res.content)
        operator.refresh_from_db()
        self.assertEqual(operator.hourly_cost, 0)
        res = self._send("post", "/api/staff/", self.operator_payload(hourly_cost="99999999.99"))
        self.assertEqual(res.status_code, 200, res.content)


class OperatorListQueryCountTests(StaffApiTestCase):
    """La lista operatrici è la pagina che il salone tiene aperta tutto il
    giorno: il numero di query non deve crescere con le operatrici."""

    scopes = ["team", "agenda"]

    def _make_operators(self, how_many):
        for index in range(how_many):
            operator = Operator.objects.create(
                salon=self.salon, first_name=f"Op{index}", last_name="Rossi"
            )
            WeeklyShift.objects.create(
                operator=operator, week_index=0, weekday=1, start_min=540, end_min=1080
            )

    def _count_queries(self, expected_rows):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as captured:
            res = self.client.get("/api/staff/", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(len(res.json()), expected_rows)
        return len(captured)

    def test_query_count_does_not_grow_with_the_team(self):
        self._make_operators(2)
        with_two = self._count_queries(2)
        self._make_operators(6)
        with_eight = self._count_queries(8)
        self.assertEqual(with_two, with_eight)

    def test_list_works_without_salon_settings(self):
        self._make_operators(1)
        res = self.client.get("/api/staff/", **self.auth)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(len(res.json()), 1)
        self.assertIn("on_shift", res.json()[0])


class PublicOperatorsLocationTests(_StaffSetup):
    """09-03: dall'app si prenota sulla sede predefinita."""

    def _public_ids(self):
        res = self.client.get(f"/api/staff/public/operators?salon={self.salon.slug}")
        self.assertEqual(res.status_code, 200, res.content)
        return {o["id"] for o in res.json()}

    def test_an_operator_of_another_location_is_not_offered(self):
        main = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        second = Location.objects.create(salon=self.salon, name="Mare")
        self.anna.location = main
        self.anna.save(update_fields=["location"])
        giulia = Operator.objects.create(
            salon=self.salon, first_name="Giulia", last_name="G", location=second
        )
        ids = self._public_ids()
        self.assertIn(self.anna.id, ids)
        self.assertIn(self.bea.id, ids)  # senza sede: lavora ovunque
        self.assertNotIn(giulia.id, ids)

    def test_a_salon_without_locations_lists_every_active_operator(self):
        Operator.objects.create(salon=self.salon, first_name="Spenta", last_name="S", active=False)
        self.assertEqual(self._public_ids(), {self.anna.id, self.bea.id})


class InactiveOperatorsTests(_StaffSetup):
    """09-05 + 15-05 (C8): la disattivata si ritrova e si riattiva."""

    def setUp(self):
        super().setUp()
        self.auth = self._member("titolare@parlour.it", owner=True)
        self.bea.active = False
        self.bea.save(update_fields=["active"])

    def test_the_default_list_keeps_only_the_active_ones(self):
        ids = {o["id"] for o in self.client.get("/api/staff/", **self.auth).json()}
        self.assertEqual(ids, {self.anna.id})

    def test_include_inactive_brings_her_back_and_she_can_be_reactivated(self):
        rows = self.client.get("/api/staff/?include_inactive=true", **self.auth).json()
        bea = next(o for o in rows if o["id"] == self.bea.id)
        self.assertIs(bea["active"], False)
        res = self.client.put(
            f"/api/staff/{self.bea.id}", data=json.dumps({"active": True}),
            content_type="application/json", **self.auth,
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.bea.refresh_from_db()
        self.assertTrue(self.bea.active)


class PartialOperatorUpdateTests(_StaffSetup):
    """09-09 (C19): la scheda salvava colore e servizi letti all'apertura."""

    def setUp(self):
        super().setUp()
        self.auth = self._member("titolare@parlour.it", owner=True)
        self.bea.services.add(self.cut)

    def _put(self, body):
        return self.client.put(
            f"/api/staff/{self.bea.id}", data=json.dumps(body), content_type="application/json", **self.auth
        )

    def test_changing_the_hourly_cost_keeps_what_others_changed_meanwhile(self):
        # Intanto: il colore cambiato dall'agenda e l'abilitazione al servizio
        # nuovo data dal listino.
        self.bea.color = "#112233"
        self.bea.save(update_fields=["color"])
        self.bea.services.add(self.color)
        res = self._put({"hourly_cost": "21.00"})
        self.assertEqual(res.status_code, 200, res.content)
        self.bea.refresh_from_db()
        self.assertEqual(self.bea.hourly_cost, Decimal("21.00"))
        self.assertEqual(self.bea.color, "#112233")
        self.assertEqual(set(self.bea.services.values_list("id", flat=True)), {self.cut.id, self.color.id})

    def test_service_ids_are_replaced_only_when_sent(self):
        res = self._put({"service_ids": [self.color.id]})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(list(self.bea.services.values_list("id", flat=True)), [self.color.id])

    def test_new_client_services_are_saved_and_kept_when_not_sent(self):
        # Le clienti nuove dell'assistente Yourang: il salone sceglie dalla scheda
        # quali servizi vanno a lei (vedi `integrations.voice`).
        res = self._put({"new_client_service_ids": [self.cut.id]})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["new_client_service_ids"], [self.cut.id])
        self.assertEqual(self._put({"hourly_cost": "20.00"}).json()["new_client_service_ids"], [self.cut.id])
        self.assertEqual(self._put({"new_client_service_ids": []}).json()["new_client_service_ids"], [])

    def test_nullable_fields_accept_null_and_the_others_do_not(self):
        location = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        self.bea.location = location
        self.bea.save(update_fields=["location"])
        self.assertEqual(self._put({"location_id": None}).status_code, 200)
        self.bea.refresh_from_db()
        self.assertIsNone(self.bea.location_id)
        self.assertEqual(self._put({"first_name": None}).status_code, 400)
        self.assertEqual(self._put({"color": "rosso"}).status_code, 400)
        self.assertEqual(self._put({"cycle_weeks": 0}).status_code, 400)
        self.bea.refresh_from_db()
        self.assertEqual(self.bea.first_name, "Bea")

    def test_a_full_body_still_works(self):
        body = {
            "first_name": "Beatrice", "last_name": "B", "color": "#a5b4fc", "role_title": "Senior",
            "location_id": None, "user_id": None, "service_ids": [], "hourly_cost": "19",
            "cycle_weeks": 1, "active": True, "order": 3,
        }
        res = self._put(body)
        self.assertEqual(res.status_code, 200, res.content)
        self.bea.refresh_from_db()
        self.assertEqual((self.bea.first_name, self.bea.color, self.bea.order), ("Beatrice", "#A5B4FC", 3))
        self.assertFalse(self.bea.services.exists())

    def test_shrinking_the_cycle_still_removes_the_orphan_shifts(self):
        self.bea.cycle_weeks = 2
        self.bea.save(update_fields=["cycle_weeks"])
        WeeklyShift.objects.create(operator=self.bea, week_index=1, weekday=0, start_min=540, end_min=600)
        self.assertEqual(self._put({"cycle_weeks": 1}).status_code, 200)
        self.assertFalse(WeeklyShift.objects.filter(operator=self.bea, week_index=1).exists())


class MoveUserTests(_StaffSetup):
    """11-19 della revisione del 22/12/2026: cambiare la scheda Staff di un membro
    erano due richieste, e se la seconda cadeva restava senza nessuna scheda."""

    def setUp(self):
        super().setUp()
        self.auth = self._member("titolare@parlour.it", owner=True)
        self._member("lina@parlour.it", scopes=["agenda"])
        self.lina = User.objects.get(email="lina@parlour.it")
        self.anna.user = self.lina
        self.anna.save(update_fields=["user"])

    def _move(self, **body):
        return put_json(self.client, f"/api/staff/{self.bea.id}", {"user_id": self.lina.id, **body}, **self.auth)

    def _linked(self):
        return list(Operator.objects.filter(user=self.lina))

    def test_the_access_moves_in_one_request(self):
        res = self._move(move_user=True)
        self.assertEqual((res.status_code, res.json().get("user_id")), (200, self.lina.id), res.content)
        self.assertEqual(self._linked(), [self.bea])
        summaries = ActivityLog.objects.filter(salon=self.salon).values_list("summary", flat=True)
        self.assertIn("Accesso passato dalla scheda di Anna a quella di Bea", list(summaries))
        # rimandata dopo una risposta persa: è già così
        self.assertEqual(self._move(move_user=True).status_code, 200)
        self.assertEqual(self._linked(), [self.bea])

    def test_without_asking_it_is_refused_as_before(self):
        res = self._move()
        self.assertEqual(res.status_code, 400)
        self.assertIn("già collegato a Anna", res.json()["detail"])
        self.assertEqual(self._linked(), [self.anna])

    def test_if_it_fails_halfway_the_card_of_before_keeps_the_access(self):
        with patch("apps.staff.operators.log_activity", side_effect=ValueError("imprevisto")) as log:
            with self.assertRaises(ValueError):
                self._move(move_user=True)
        log.assert_called_once()
        self.assertEqual(self._linked(), [self.anna])

    def test_the_card_of_another_salon_is_not_freed(self):
        other = Salon.objects.create(name="Altro", slug="altro")
        Operator.objects.filter(pk=self.anna.pk).update(salon=other)
        self.assertEqual(self._move(move_user=True).status_code, 400)
        self.assertEqual(self._linked(), [self.anna])


class EmploymentPeriodApiTests(_StaffSetup):
    """16/10: da quando a quando l'operatrice è nel team. Senza la data di
    inizio, il riempimento dei mesi passati contava i turni di chi è arrivata
    dopo come capacità vuota."""

    def setUp(self):
        super().setUp()
        self.auth = self._member("titolare@parlour.it", owner=True)

    def _put(self, body):
        return self.client.put(
            f"/api/staff/{self.bea.id}", data=json.dumps(body), content_type="application/json", **self.auth
        )

    def test_the_dates_are_written_read_back_and_cleared(self):
        res = self._put({"employed_from": "2026-03-02", "employed_until": "2026-12-31"})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["employed_from"], res.json()["employed_until"]), ("2026-03-02", "2026-12-31"))
        detail = self.client.get(f"/api/staff/{self.bea.id}", **self.auth).json()
        self.assertEqual(detail["employed_from"], "2026-03-02")
        # una PUT senza le date non le tocca; null le toglie
        self.assertEqual(self._put({"role_title": "Senior"}).status_code, 200)
        self.bea.refresh_from_db()
        self.assertEqual(self.bea.employed_from, dt.date(2026, 3, 2))
        self.assertEqual(self._put({"employed_until": None}).status_code, 200)
        self.bea.refresh_from_db()
        self.assertIsNone(self.bea.employed_until)
        self.assertEqual(self.bea.employed_from, dt.date(2026, 3, 2))

    def test_the_end_cannot_come_before_the_start(self):
        res = self._put({"employed_from": "2026-05-01", "employed_until": "2026-04-30"})
        self.assertEqual(res.status_code, 400)
        self.assertIn("prima dell'inizio", res.json()["detail"])
        # anche quando la PUT porta solo una delle due: l'altra è quella salvata
        self.assertEqual(self._put({"employed_from": "2026-05-01"}).status_code, 200)
        self.assertEqual(self._put({"employed_until": "2026-04-01"}).status_code, 400)
        self.assertEqual(self._put({"employed_until": "2026-05-01"}).status_code, 200, "lo stesso giorno va bene")
        res = self.client.post(
            "/api/staff/", data=json.dumps({"first_name": "Cleo", "last_name": "C", "employed_from": "2026-06-10", "employed_until": "2026-06-01"}),
            content_type="application/json", **self.auth,
        )
        self.assertEqual(res.status_code, 400)

    def test_the_card_suggests_the_day_of_her_first_service(self):
        detail = self.client.get(f"/api/staff/{self.bea.id}", **self.auth).json()
        self.assertIsNone(detail["first_work_day"])
        tz = timezone.get_current_timezone()
        # anche un servizio dentro la visita di una collega; un annullato più vecchio non conta
        self._visit(dt.datetime(2026, 2, 3, 23, 30, tzinfo=tz), [(self.cut, self.anna), (self.color, self.bea)])
        old = self._visit(dt.datetime(2025, 12, 1, 10, 0, tzinfo=tz), [(self.cut, self.bea)])
        old.status = "cancelled"
        old.save(update_fields=["status"])
        detail = self.client.get(f"/api/staff/{self.bea.id}", **self.auth).json()
        self.assertEqual(detail["first_work_day"], "2026-02-03", "il giorno nel fuso del salone")

    def test_the_card_says_the_visits_still_to_do_with_her(self):
        """Note dell'area 07, revisione del 22/12/2026: eliminandola restano in agenda, da spostare."""
        url = f"/api/staff/{self.bea.id}"
        detail = self.client.get(url, **self.auth).json()
        self.assertEqual((detail["booked_visits"], detail["last_booked_day"]), (0, None))
        today = timezone.localdate()
        self._visit(aware(today - dt.timedelta(days=2), 10), [(self.cut, self.bea)])  # già passata
        self._visit(aware(today + dt.timedelta(days=3), 10), [(self.cut, self.anna), (self.color, self.bea), (self.cut, self.bea)])
        last = today + dt.timedelta(days=9)
        self._visit(aware(last, 23), [(self.cut, self.bea)])
        off = self._visit(aware(last + dt.timedelta(days=5), 10), [(self.cut, self.bea)])
        off.status = "cancelled"
        off.save(update_fields=["status"])
        detail = self.client.get(url, **self.auth).json()
        self.assertEqual((detail["booked_visits"], detail["last_booked_day"]), (2, last.isoformat()))

    def test_today_status_and_the_public_list_know_the_period(self):
        today = timezone.localdate()
        self.bea.employed_until = today - dt.timedelta(days=1)
        self.bea.save(update_fields=["employed_until"])
        self.anna.employed_from = today + dt.timedelta(days=7)
        self.anna.save(update_fields=["employed_from"])
        rows = {o["id"]: o for o in self.client.get("/api/staff/", **self.auth).json()}
        self.assertEqual((rows[self.bea.id]["out_of_team"], rows[self.anna.id]["out_of_team"]), ("after", "before"))
        public = [o["id"] for o in self.client.get(f"/api/staff/public/operators?salon={self.salon.slug}").json()]
        # chi ha finito non si sceglie più; chi arriva fra una settimana sì (per le date da allora)
        self.assertEqual(public, [self.anna.id])


class DeleteOperatorTests(_StaffSetup):
    """DELETE /api/staff/{id}: senza storico si cancella, con lo storico si archivia."""

    def _delete(self, operator, auth=None):
        return self.client.delete(f"/api/staff/{operator.id}", **(auth or self._member("team@x.it", ["team"])))

    def test_an_operator_without_history_is_deleted(self):
        WeeklyShift.objects.create(operator=self.bea, weekday=0, start_min=540, end_min=1080)
        res = self._delete(self.bea)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["deleted"])
        self.assertFalse(Operator.objects.filter(pk=self.bea.pk).exists())

    def test_an_operator_with_visits_is_archived_with_her_history(self):
        visit = self._visit(timezone.now() - dt.timedelta(days=3), [(self.cut, self.anna)])
        res = self._delete(self.anna)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["deleted"])
        self.anna.refresh_from_db()
        self.assertFalse(self.anna.active)
        self.assertEqual(visit.items.get().operator_id, self.anna.id)
        listed = self.client.get("/api/staff/", **self._member("team2@x.it", ["team"])).json()
        self.assertNotIn(self.anna.id, [o["id"] for o in listed])

    def test_an_operator_with_sales_is_archived(self):
        from apps.sales.models import Sale, SaleLine

        sale = Sale.objects.create(salon=self.salon, kind="pos", total=Decimal("10"))
        SaleLine.objects.create(sale=sale, operator=self.bea, line_type="product", qty=1, unit_price=Decimal("10"), amount=Decimal("10"))
        self.assertFalse(self._delete(self.bea).json()["deleted"])
        self.assertTrue(Operator.objects.filter(pk=self.bea.pk, active=False).exists())

    def test_deleting_asks_for_the_team_permission(self):
        self.assertEqual(self._delete(self.bea, self._member("agenda@x.it", ["agenda"])).status_code, 403)
        self.assertTrue(Operator.objects.filter(pk=self.bea.pk, active=True).exists())
