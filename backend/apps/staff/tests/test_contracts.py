"""Contratti dell'operatrice: storico, permessi, documento firmato.

Dati salariali: li vede e li scrive solo chi vede il costo orario (titolare o
permesso «team»); il documento si scarica solo dall'URL firmato.
"""

import shutil
import tempfile

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from apps.core.models import ActivityLog
from common.testing import post_json, put_json

from ..models import OperatorContract
from .base import _StaffSetup


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="youty-test-media-"))
class ContractApiTests(_StaffSetup):
    def setUp(self):
        super().setUp()
        self.owner = self._member("titolare@theparlour.it", owner=True)
        self.url = f"/api/staff/{self.anna.id}/contracts"
        self.body = {
            "kind": "part_time", "start_date": "2026-01-15", "weekly_hours": "24",
            "level": "3°", "ccnl": "Acconciatura ed estetica", "gross_monthly_salary": "1250.50",
        }

    def tearDown(self):
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def test_create_list_update_delete(self):
        res = post_json(self.client, self.url, self.body, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        contract = res.json()
        self.assertEqual(contract["gross_monthly_salary"], "1250.50")
        self.assertIsNone(contract["document_url"])
        res = put_json(self.client, f"{self.url}/{contract['id']}", {"end_date": "2026-12-31", "note": " proroga "}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["end_date"], res.json()["note"], res.json()["kind"]), ("2026-12-31", "proroga", "part_time"))
        post_json(self.client, self.url, {**self.body, "kind": "permanent", "start_date": "2027-01-01"}, **self.owner)
        rows = self.client.get(self.url, **self.owner).json()
        self.assertEqual([r["kind"] for r in rows], ["permanent", "part_time"], "dal più recente")
        self.assertEqual(self.client.delete(f"{self.url}/{contract['id']}", **self.owner).status_code, 200)
        self.assertEqual(OperatorContract.objects.count(), 1)

    def test_the_activity_log_never_carries_the_salary(self):
        post_json(self.client, self.url, self.body, **self.owner)
        log = ActivityLog.objects.get(type="hr.contract_created")
        self.assertNotIn("1250", log.summary)
        # le chiavi, non le cifre: su PostgreSQL un id può valere 1250
        self.assertEqual(set(log.payload), {"operator_id", "contract_id"})

    def test_only_who_sees_the_hourly_cost_can_read_or_write(self):
        manager = self._member("manager@theparlour.it", scopes=["agenda", "clients", "sales", "pricing"])
        self.assertEqual(self.client.get(self.url, **manager).status_code, 403)
        self.assertEqual(post_json(self.client, self.url, self.body, **manager).status_code, 403)
        team = self._member("team@theparlour.it", scopes=["team"])
        self.assertEqual(post_json(self.client, self.url, self.body, **team).status_code, 200)
        self.assertEqual(len(self.client.get(self.url, **team).json()), 1)

    def test_validation(self):
        bad = (
            {**self.body, "kind": "boh"},
            {**self.body, "end_date": "2025-12-31"},
        )
        for body in bad:
            self.assertEqual(post_json(self.client, self.url, body, **self.owner).status_code, 400, body)
        self.assertEqual(post_json(self.client, self.url, {**self.body, "weekly_hours": "200"}, **self.owner).status_code, 422)
        self.assertEqual(post_json(self.client, self.url, {**self.body, "gross_monthly_salary": "-1"}, **self.owner).status_code, 422)
        contract = post_json(self.client, self.url, self.body, **self.owner).json()
        res = put_json(self.client, f"{self.url}/{contract['id']}", {"start_date": None}, **self.owner)
        self.assertEqual(res.status_code, 400)
        res = put_json(self.client, f"{self.url}/{contract['id']}", {"end_date": "2025-01-01"}, **self.owner)
        self.assertEqual(res.status_code, 400)

    def test_another_operator_contract_is_404(self):
        contract = post_json(self.client, self.url, self.body, **self.owner).json()
        res = put_json(self.client, f"/api/staff/{self.bea.id}/contracts/{contract['id']}", {"note": "x"}, **self.owner)
        self.assertEqual(res.status_code, 404)

    def test_document_is_private_and_replaced(self):
        contract = post_json(self.client, self.url, self.body, **self.owner).json()
        doc_url = f"{self.url}/{contract['id']}/document"
        content = b"%PDF-1.4 contratto"
        res = self.client.post(doc_url, data={"file": SimpleUploadedFile("contratto.pdf", content, content_type="application/pdf")}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        out = res.json()
        self.assertEqual(out["document_name"], "contratto.pdf")
        path, _, query = out["document_url"].partition("?")
        self.assertTrue(path.startswith("/media/staff_contracts/"))
        self.assertEqual(self.client.get(path).status_code, 403, "senza firma non si scarica")
        res = self.client.get(out["document_url"])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(b"".join(res.streaming_content), content)
        # un .html travestito da pdf non passa
        fake = SimpleUploadedFile("x.html", b"<script>", content_type="application/pdf")
        self.assertEqual(self.client.post(doc_url, data={"file": fake}, **self.owner).status_code, 400)
        res = self.client.delete(doc_url, **self.owner)
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.json()["document_url"])


    def test_the_document_leaves_with_the_contract_row(self):
        """Un'operatrice cancellata per intero (dall'admin, o con il salone di prova)
        portava via i contratti in cascata, ma il PDF restava su disco."""
        import os

        from ..models import Operator

        contract = post_json(self.client, self.url, self.body, **self.owner).json()
        pdf = SimpleUploadedFile("contratto.pdf", b"%PDF-1.4 contratto", content_type="application/pdf")
        res = self.client.post(f"{self.url}/{contract['id']}/document", data={"file": pdf}, **self.owner)
        self.assertEqual(res.status_code, 200, res.content)
        path = OperatorContract.objects.get(pk=contract["id"]).document.path
        self.assertTrue(os.path.exists(path))
        with self.captureOnCommitCallbacks(execute=True):
            Operator.objects.filter(pk=self.anna.pk).delete()
        self.assertFalse(os.path.exists(path))


class DeleteOperatorWithHrDataTests(_StaffSetup):
    """Contratti e monte ferie sono storico: l'operatrice si archivia, non si cancella."""

    def _delete(self, operator):
        return self.client.delete(f"/api/staff/{operator.id}", **self._member("team@x.it", ["team"]))

    def test_an_operator_with_a_contract_is_archived(self):
        import datetime as dt

        from ..models import Operator

        OperatorContract.objects.create(operator=self.bea, kind="part_time", start_date=dt.date(2026, 1, 15))
        res = self._delete(self.bea)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()["deleted"])
        self.assertTrue(Operator.objects.filter(pk=self.bea.pk, active=False).exists())
        self.assertTrue(OperatorContract.objects.filter(operator=self.bea).exists())

    def test_an_operator_with_a_leave_allowance_is_archived(self):
        from decimal import Decimal

        from ..models import LeaveAllowance, Operator

        LeaveAllowance.objects.create(operator=self.bea, year=2026, vacation_days=Decimal("26"))
        self.assertFalse(self._delete(self.bea).json()["deleted"])
        self.assertTrue(Operator.objects.filter(pk=self.bea.pk, active=False).exists())
