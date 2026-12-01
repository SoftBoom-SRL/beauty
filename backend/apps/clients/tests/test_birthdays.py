"""Compleanni del giorno nella sezione Clienti: card «Compleanni oggi» e filtro della lista.

Il centro voleva la lista delle clienti che compiono gli anni oggi; c'era solo
il segnalino accanto al nome, da cercare scorrendo tutta l'anagrafica.
"""

import datetime as dt
from unittest import mock

from apps.core.models import Salon

from ..models import Client
from .base import ClientsTestCase, _staff_http

OGGI = dt.date(2027, 2, 28)  # anno non bisestile: vale anche per chi è nata il 29/02


class BirthdaysTodayTests(ClientsTestCase):
    def setUp(self):
        super().setUp()
        self.make_client(first_name="Anna", phone="+393330000001", birthday=dt.date(1990, 2, 28))
        self.make_client(first_name="Bea", phone="+393330000002", birthday=dt.date(1992, 2, 29))
        self.make_client(first_name="Carla", phone="+393330000003", birthday=dt.date(1990, 3, 1))
        self.make_client(first_name="Dora", phone="+393330000004")  # senza compleanno
        self.make_client(first_name="Elsa", phone="+393330000005", birthday=dt.date(1980, 2, 28), is_active=False)
        other = Salon.objects.create(name="Altro salone", slug="altro-salone")
        Client.objects.create(salon=other, first_name="Fede", phone="+393330000006", birthday=dt.date(1985, 2, 28))
        _, self.auth = _staff_http(self.salon, [])

    def _get(self, url, params=None):
        # Il giorno di oggi è quello del fuso del salone, come lo dà timezone.localdate.
        with mock.patch("apps.clients.api.timezone.localdate", return_value=OGGI) as api_day, \
                mock.patch("apps.clients.labels.timezone.localdate", return_value=OGGI) as labels_day:
            res = self.client.get(url, params or {}, **self.auth)
        self.assertTrue(api_day.called or labels_day.called)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_the_list_shows_only_who_has_the_birthday_today(self):
        body = self._get("/api/clients/", {"is_active": "true", "birthday_today": "true"})
        self.assertEqual(sorted(c["first_name"] for c in body["items"]), ["Anna", "Bea"])
        self.assertEqual(body["count"], 2)

    def test_the_card_counts_the_same_clients_as_the_list(self):
        self.assertEqual(self._get("/api/clients/counts")["birthdays_today"], 2)

    def test_without_the_filter_the_list_is_unchanged(self):
        res = self.client.get("/api/clients/", {"is_active": "true"}, **self.auth)
        self.assertEqual(res.json()["count"], 4)
