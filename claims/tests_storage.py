import importlib.util
import json
import os
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib import admin
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts.models import User

from .ai.pipeline import process_claim
from .ai.review import ReviewError, apply_review
from .ai.schema import BRIEF_KEYS
from .ai.storage import StorageError, sign, store_verified
from .models import AuditLog, Claim, ClaimDocument, ExtractedClaim, VerifiedClaimData
from .tests import make_claim, make_user

Status = ExtractedClaim.Status
DATA = {
    "customer_name": "Asha Rao", "policy_number": "POL-123456", "accident_description": "Hit from behind.",
    "vehicle_details": {"make": "Maruti", "model": "Swift", "year": 2019}, "damage_description": "Bumper cracked",
    "images": ["/documents/1/"], "damage_severity": "minor", "confidence": 0.9,
}


def new_extraction(claim, data=None, status=Status.NEEDS_REVIEW):
    return ExtractedClaim.objects.create(claim=claim, data=data or dict(DATA), status=status)


def tamper(table_column, value, pk):
    """Change a stored row directly in the database, bypassing Django (what an attacker or a bad script could do)."""
    table = VerifiedClaimData._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {table} SET {table_column} = %s WHERE id = %s", [value, pk])


class StoreVerifiedTests(TestCase):
    def setUp(self):
        self.claim = make_claim(make_user("owner"), policy_number="POL-123456")
        self.ex = new_extraction(self.claim)

    def test_first_store_writes_version_one_with_searchable_columns(self):
        r = store_verified(self.ex, "reviewer", user=make_user("rev", role=User.Role.AGENT))
        self.assertEqual((r.version, r.source), (1, "reviewer"))
        self.assertEqual((r.customer_name, r.policy_number, r.vehicle_make, r.vehicle_year), ("Asha Rao", "POL-123456", "Maruti", 2019))
        self.assertEqual(r.damage_severity, "minor")
        self.assertEqual(r.verify_integrity(), [])
        self.assertEqual(VerifiedClaimData.objects.filter(policy_number="POL-123456").count(), 1)  # searchable

    def test_same_data_is_not_stored_twice_but_a_change_adds_a_version(self):
        a = store_verified(self.ex, "reviewer")
        self.assertEqual(store_verified(self.ex, "reviewer").pk, a.pk)
        self.ex.data = {**DATA, "customer_name": "Asha K Rao"}
        b = store_verified(self.ex, "reviewer")
        self.assertEqual(b.version, 2)
        self.assertEqual(VerifiedClaimData.objects.filter(claim=self.claim).count(), 2)
        self.assertEqual(a.customer_name, "Asha Rao")  # the old version is untouched

    def test_a_reviewer_approval_after_an_automatic_pass_is_its_own_version(self):
        store_verified(self.ex, "automatic")
        self.assertEqual(store_verified(self.ex, "reviewer").version, 2)

    def test_data_that_fails_validation_is_refused(self):
        self.ex.data = {**DATA, "customer_name": None}
        with self.assertRaisesMessage(StorageError, "Customer name was not found"):
            store_verified(self.ex, "reviewer")
        self.ex.data = {**DATA, "confidence": 5}
        with self.assertRaisesMessage(StorageError, "confidence"):
            store_verified(self.ex, "reviewer")
        self.assertFalse(VerifiedClaimData.objects.exists())

    def test_current_record_only_while_the_extraction_is_verified(self):
        store_verified(self.ex, "reviewer")
        self.assertIsNone(self.ex.current_record())  # still "needs review"
        self.ex.status = Status.VERIFIED
        self.assertEqual(self.ex.current_record().version, 1)


class AppendOnlyTests(TestCase):
    def setUp(self):
        claim = make_claim(make_user("owner"))
        self.record = store_verified(new_extraction(claim), "reviewer")
        self.entry = AuditLog.objects.create(action="x", claim=claim, claim_number=claim.claim_number)

    def test_rows_cannot_be_changed_or_deleted(self):
        for row in (self.record, self.entry):
            row.save() if False else None
            with self.assertRaises(PermissionError):
                row.save()
            with self.assertRaises(PermissionError):
                row.delete()
        for model in (VerifiedClaimData, AuditLog):
            with self.assertRaises(PermissionError):
                model.objects.all().update(id=1)
            with self.assertRaises(PermissionError):
                model.objects.all().delete()

    def test_a_claim_with_verified_data_cannot_be_deleted(self):
        from django.db.models import ProtectedError

        with self.assertRaises(ProtectedError):
            self.record.claim.delete()


class IntegrityTests(TestCase):
    def setUp(self):
        self.claim = make_claim(make_user("owner"))
        self.record = store_verified(new_extraction(self.claim), "reviewer")

    def reload(self):
        return VerifiedClaimData.objects.get(pk=self.record.pk)

    def test_editing_a_column_directly_in_the_database_is_detected(self):
        tamper("customer_name", "Somebody Else", self.record.pk)
        problems = self.reload().verify_integrity()
        self.assertEqual(problems, ["column 'customer_name' differs from the signed JSON"])

    def test_editing_the_signed_json_directly_is_detected(self):
        forged = json.dumps({**DATA, "customer_name": "Somebody Else"})
        tamper("data", forged, self.record.pk)
        problems = self.reload().verify_integrity()
        self.assertTrue(any("signature does not match" in p for p in problems))

    def test_a_forger_without_the_key_cannot_make_a_valid_signature(self):
        forged = {**DATA, "customer_name": "Somebody Else"}
        with override_settings(RECORD_SIGNING_KEY="guess"):
            fake = sign(self.claim.claim_number, 1, "reviewer", forged)
        tamper("data", json.dumps(forged), self.record.pk)
        tamper("signature", fake, self.record.pk)
        self.assertTrue(self.reload().verify_integrity())

    def test_changing_the_signing_key_makes_old_records_fail(self):
        with override_settings(RECORD_SIGNING_KEY="a-different-key"):
            self.assertTrue(self.reload().verify_integrity())

    def test_command_reports_clean_and_tampered_databases(self):
        out = StringIO()
        call_command("verify_records", stdout=out)
        self.assertIn("All 1 verified record(s) are unchanged.", out.getvalue())
        tamper("policy_number", "POL-000000", self.record.pk)
        with self.assertRaisesMessage(CommandError, "1 of 1 record(s) failed"):
            call_command("verify_records", stdout=StringIO())
        self.assertTrue(AuditLog.objects.filter(action="integrity_failed").exists())


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class StorageInThePipelineTests(TestCase):
    def setUp(self):
        self.user = make_user("devi", first_name="Devi", last_name="Nair")
        self.claim = make_claim(self.user, claim_type=Claim.ClaimType.HEALTH, description="Rear-ended at a signal. Bumper cracked.")

    def tearDown(self):
        from django.conf import settings

        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def add_text(self, text):
        ClaimDocument.objects.create(claim=self.claim, file=SimpleUploadedFile("form.txt", text.encode()), original_name="form.txt")

    def test_a_claim_that_passes_every_check_is_stored_automatically(self):
        self.add_text("Customer Name: Devi Nair\nPolicy Number: POL-123456\nVehicle: Maruti Swift 2019\nDamage: Rear bumper cracked")
        ex = process_claim(self.claim)
        self.assertEqual(ex.status, Status.AUTO_VERIFIED)
        record = ex.current_record()
        self.assertEqual((record.source, record.verified_by, record.customer_name), ("automatic", None, "Devi Nair"))
        process_claim(self.claim)  # running again with the same result adds nothing
        self.assertEqual(self.claim.verified_records.count(), 1)

    def test_a_flagged_claim_stores_nothing_until_a_person_approves(self):
        self.add_text("Customer Name: Devi Nair\nPolicy Number: POL-999999")  # mismatch -> flagged
        ex = process_claim(self.claim)
        self.assertEqual(ex.status, Status.NEEDS_REVIEW)
        self.assertFalse(VerifiedClaimData.objects.exists())

    def test_approval_stores_the_corrected_data_and_audits_without_personal_data(self):
        self.add_text("Customer Name: Devi Nair\nPolicy Number: POL-999999")
        ex = process_claim(self.claim)
        reviewer = make_user("rev", role=User.Role.AGENT)
        apply_review(ex, reviewer, "approve", edits={"policy_number": "POL-123456", "customer_name": "Devi K Nair"})
        record = VerifiedClaimData.objects.get()
        self.assertEqual((record.policy_number, record.customer_name, record.source, record.verified_by), ("POL-123456", "Devi K Nair", "reviewer", reviewer))
        approved = AuditLog.objects.get(action="review_approved")
        self.assertEqual(approved.detail["corrected_fields"], ["Customer name", "Policy number"])
        everything = json.dumps(list(AuditLog.objects.values_list("detail", flat=True)))
        for secret in ("Devi", "POL-123456", "POL-999999"):
            self.assertNotIn(secret, everything)

    def test_if_storing_fails_the_approval_is_rolled_back(self):
        self.add_text("Customer Name: Devi Nair\nPolicy Number: POL-999999")
        ex = process_claim(self.claim)
        with mock.patch("claims.ai.review.store_verified", side_effect=StorageError("Not stored: test")):
            with self.assertRaisesMessage(ReviewError, "Not stored: test"):
                apply_review(ex, make_user("rev", role=User.Role.AGENT), "approve", edits={"policy_number": "POL-123456"})
        self.assertEqual(ex.status, Status.NEEDS_REVIEW)  # in memory...
        ex.refresh_from_db()
        self.assertEqual(ex.status, Status.NEEDS_REVIEW)  # ...and in the database
        self.assertFalse(AuditLog.objects.filter(action="review_approved").exists())

    def test_reject_and_reopen_store_nothing_and_leave_the_old_record_unused(self):
        self.add_text("Customer Name: Devi Nair\nPolicy Number: POL-123456\nVehicle: Maruti Swift 2019\nDamage: Rear bumper cracked")
        ex = process_claim(self.claim)  # stored automatically
        reviewer = make_user("rev", role=User.Role.AGENT)
        apply_review(ex, reviewer, "reject", note="documents look altered")
        self.assertIsNone(ex.current_record())  # a rejected extraction has no valid stored record
        apply_review(ex, reviewer, "reopen")
        self.assertIsNone(ex.current_record())
        self.assertEqual(self.claim.verified_records.count(), 1)  # history kept
        self.assertEqual([a.action for a in AuditLog.objects.order_by("id")], ["ai_check", "record_stored", "review_rejected", "review_reopened"])


class JsonExportTests(TestCase):
    def setUp(self):
        self.owner = make_user("owner")
        self.agent = make_user("agent1", role=User.Role.AGENT)
        self.claim = make_claim(self.owner)
        self.ex = new_extraction(self.claim)
        self.url = reverse("claims:review_json", args=[self.claim.pk])

    def approve(self):
        apply_review(self.ex, self.agent, "approve")

    def test_not_verified_yet_is_a_clear_409(self):
        self.client.force_login(self.agent)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["status"], "needs_review")

    def test_verified_export_is_exactly_the_brief_format(self):
        self.approve()
        self.client.force_login(self.agent)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(r.json()), list(BRIEF_KEYS))
        self.assertEqual(r.json()["vehicle_details"], {"make": "Maruti", "model": "Swift", "year": 2019})
        self.assertIn(f'{self.claim.claim_number}.json', r["Content-Disposition"])
        self.assertEqual(self.client.get(self.url + "?full=1").json()["damage_severity"], "minor")
        self.assertEqual(AuditLog.objects.filter(action="json_exported").count(), 2)

    def test_a_tampered_record_is_not_exported(self):
        self.approve()
        tamper("customer_name", "Somebody Else", VerifiedClaimData.objects.get().pk)
        self.client.force_login(self.agent)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 500)
        self.assertIn("integrity", r.json()["error"])
        self.assertTrue(AuditLog.objects.filter(action="integrity_failed").exists())

    def test_only_staff_who_can_see_the_claim(self):
        self.approve()
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.claim.assigned_agent = make_user("agent2", role=User.Role.AGENT)
        self.claim.save()
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_review_page_shows_the_stored_record_and_a_tamper_warning(self):
        self.approve()
        self.client.force_login(self.agent)
        page = reverse("claims:review_detail", args=[self.claim.pk])
        r = self.client.get(page)
        self.assertContains(r, "Stored record")
        self.assertContains(r, "Unchanged since stored")
        self.assertContains(r, "review_approved")
        tamper("vehicle_make", "Tata", VerifiedClaimData.objects.get().pk)
        self.assertContains(self.client.get(page), "CHANGED")


class AdminReadOnlyTests(SimpleTestCase):
    def test_nobody_can_add_change_or_delete_from_the_admin_site(self):
        request = mock.Mock()
        for model in (VerifiedClaimData, AuditLog):
            model_admin = admin.site._registry[model]
            self.assertFalse(model_admin.has_add_permission(request))
            self.assertFalse(model_admin.has_change_permission(request))
            self.assertFalse(model_admin.has_delete_permission(request))


class DatabaseSslSettingTests(SimpleTestCase):
    """The settings file is loaded under a different name so the running settings stay untouched."""

    def database(self, **env):
        keys = ("DEBUG", "DATABASE_URL", "DB_SSL_REQUIRE")
        clean = {k: v for k, v in os.environ.items() if k not in keys}
        spec = importlib.util.spec_from_file_location("settings_probe", Path(__file__).resolve().parent.parent / "config" / "settings.py")
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {**clean, **env}, clear=True):
            spec.loader.exec_module(module)
        return module.DATABASES["default"]

    PG = "postgres://u:p@db.example.com:5432/claims"

    def test_production_postgres_requires_ssl(self):
        self.assertEqual(self.database(DEBUG="0", DATABASE_URL=self.PG)["OPTIONS"]["sslmode"], "require")

    def test_can_be_switched_off_for_a_trusted_local_database(self):
        self.assertNotIn("sslmode", self.database(DEBUG="0", DATABASE_URL=self.PG, DB_SSL_REQUIRE="0").get("OPTIONS", {}))

    def test_development_and_sqlite_are_unaffected(self):
        self.assertNotIn("sslmode", self.database(DEBUG="1", DATABASE_URL=self.PG).get("OPTIONS", {}))
        sqlite = self.database(DEBUG="0")
        self.assertIn("sqlite3", sqlite["ENGINE"])
        self.assertNotIn("sslmode", sqlite.get("OPTIONS", {}))
