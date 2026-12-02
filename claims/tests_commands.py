import io
import shutil
import tempfile
from io import StringIO
from unittest import mock

import pytesseract
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from pdf2image.exceptions import PDFInfoNotInstalledError
from PIL import Image
from pypdf import PdfWriter

from accounts.models import User

from .ai.ingestion import ingest_claim
from .ai.ocr import OCRError, OCRResult, extract_text
from .ai.pipeline import process_claim
from .models import Claim, ClaimDocument, ExtractedClaim
from .tests import make_claim, make_user
from .tests_damage import jpeg, scene
from .tests_ingestion import image_bytes, needs_tesseract

PNG = image_bytes(Image.new("RGB", (1300, 300), "white"))
FORM = "Customer Name: Devi Nair\nPolicy Number: POL-123456\nVehicle: Maruti Swift 2019\nDamage: Rear bumper cracked"


def pdf_of(pages, encrypt=None):
    buffer = io.BytesIO()
    if encrypt:
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=200, height=200)
        writer.encrypt(encrypt)
        writer.write(buffer)
    else:
        image = Image.new("RGB", (300, 300), "white")
        image.save(buffer, "PDF", save_all=True, append_images=[image] * (pages - 1))
    return buffer.getvalue()


class OcrErrorMessageTests(SimpleTestCase):
    """The messages a first-time Windows user will see when Tesseract or Poppler is missing."""

    def test_unknown_backend(self):
        with override_settings(OCR_BACKEND="magic"), self.assertRaisesMessage(OCRError, "Unknown OCR_BACKEND"):
            extract_text(b"x", "a.txt")

    def test_tesseract_not_installed(self):
        with mock.patch.object(pytesseract, "image_to_string", side_effect=pytesseract.TesseractNotFoundError()):
            with self.assertRaisesMessage(OCRError, "Tesseract is not installed or not on PATH"):
                extract_text(PNG, "scan.png")

    def test_tesseract_language_problem(self):
        with mock.patch.object(pytesseract, "image_to_string", side_effect=pytesseract.TesseractError(1, "no lang")):
            with override_settings(OCR_LANGUAGES="hin"), self.assertRaisesMessage(OCRError, "language 'hin'"):
                extract_text(PNG, "scan.png")

    def test_poppler_not_installed(self):
        with mock.patch("pdf2image.convert_from_bytes", side_effect=PDFInfoNotInstalledError()):
            with self.assertRaisesMessage(OCRError, "Poppler is not installed"):
                extract_text(pdf_of(1), "scan.pdf")

    def test_pdf_over_the_page_limit(self):
        with override_settings(OCR_MAX_PDF_PAGES=1), self.assertRaisesMessage(OCRError, "over the 1-page limit"):
            extract_text(pdf_of(2), "long.pdf")

    def test_password_protected_pdf(self):
        with self.assertRaisesMessage(OCRError, "password-protected"):
            extract_text(pdf_of(1, encrypt="secret"), "locked.pdf")

    def test_tesseract_path_setting_is_used(self):
        with mock.patch.object(pytesseract.pytesseract, "tesseract_cmd", "tesseract"), \
                mock.patch.object(pytesseract, "image_to_string", return_value=""), \
                mock.patch.object(pytesseract, "image_to_data", return_value={"conf": [], "text": []}):
            with override_settings(TESSERACT_CMD=r"C:\Program Files\Tesseract-OCR\tesseract.exe"):
                extract_text(PNG, "scan.png")
            self.assertEqual(pytesseract.pytesseract.tesseract_cmd, r"C:\Program Files\Tesseract-OCR\tesseract.exe")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class FailureHandlingTests(TestCase):
    def setUp(self):
        self.user = make_user("devi", first_name="Devi", last_name="Nair")
        self.claim = make_claim(self.user, claim_type=Claim.ClaimType.HEALTH, description="Rear-ended at a signal. Bumper cracked.")

    def tearDown(self):
        from django.conf import settings

        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def add(self, name, content):
        return ClaimDocument.objects.create(claim=self.claim, file=SimpleUploadedFile(name, content), original_name=name)

    def test_a_file_missing_from_storage_is_reported_not_fatal(self):
        doc = self.add("form.txt", FORM.encode())
        doc.file.storage.delete(doc.file.name)
        result = ingest_claim(self.claim)
        self.assertEqual(result.documents, [])
        self.assertIn("missing from storage", result.errors[0])
        self.assertIn("missing from storage", ClaimDocument.objects.get().ocr_error)

    def photo_claim(self):
        self.claim.claim_type = Claim.ClaimType.AUTO
        self.claim.save()
        self.add("form.txt", FORM.encode())
        self.add("front.jpg", jpeg(scene(2)))

    def test_unreadable_photo_becomes_a_flag_not_a_crash(self):
        self.photo_claim()
        with mock.patch("claims.ai.ingestion.extract_text", side_effect=lambda data, name: OCRResult(FORM if name.endswith("txt") else "", None if name.endswith("txt") else 0.0, "plain_text")):
            with mock.patch("claims.ai.pipeline.check_photo_quality", side_effect=ValueError("bad image")):
                ex = process_claim(self.claim)
        self.assertTrue(any("could not be opened for quality checks" in r for r in ex.review_reasons))
        self.assertEqual(ex.status, ExtractedClaim.Status.NEEDS_REVIEW)

    def test_photo_missing_from_storage_becomes_a_flag(self):
        self.photo_claim()
        with mock.patch("claims.ai.ingestion.extract_text", side_effect=lambda data, name: OCRResult(FORM if name.endswith("txt") else "", None if name.endswith("txt") else 0.0, "plain_text")):
            with mock.patch("claims.ai.pipeline.check_photo_quality", side_effect=OSError("gone")):
                ex = process_claim(self.claim)
        self.assertTrue(any("photo file is missing from storage" in r for r in ex.review_reasons))

    def test_a_crash_in_the_run_button_shows_a_message_and_is_logged(self):
        admin = make_user("boss", role=User.Role.ADMIN)
        self.client.force_login(admin)
        with mock.patch("claims.views.process_claim", side_effect=RuntimeError("boom")), self.assertLogs("claims.views", "ERROR"):
            r = self.client.post(reverse("claims:review_run", args=[self.claim.pk]), follow=True)
        self.assertContains(r, "could not run")
        with mock.patch("claims.views.process_claim", side_effect=RuntimeError("boom")), self.assertLogs("claims.views", "ERROR"):
            r = self.client.post(reverse("claims:review_run_pending"), follow=True)
        self.assertContains(r, "finished for 0 claim(s)")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class CommandTests(TestCase):
    def setUp(self):
        self.claim = make_claim(make_user("devi", first_name="Devi", last_name="Nair"), claim_type=Claim.ClaimType.HEALTH,
                                description="Rear-ended at a signal. Bumper cracked.")
        ClaimDocument.objects.create(claim=self.claim, file=SimpleUploadedFile("form.txt", FORM.encode()), original_name="form.txt")

    def tearDown(self):
        from django.conf import settings

        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def run_command(self, *args):
        out = StringIO()
        call_command(*args, stdout=out)
        return out.getvalue()

    def test_process_claim_prints_the_text_it_read(self):
        out = self.run_command("process_claim", self.claim.claim_number)
        self.assertIn("=== DOCUMENT: form.txt ===", out)
        self.assertIn("Customer Name: Devi Nair", out)
        self.assertIn("Done: 1 document(s) read, 0 error(s).", out)
        self.assertIn("1 document(s)", self.run_command("process_claim", self.claim.claim_number, "--force"))

    def test_extract_claim_prints_valid_json_status_and_checks(self):
        import json

        out = self.run_command("extract_claim", self.claim.claim_number)
        data = json.loads(out[: out.index("\n}") + 2])
        self.assertEqual((data["customer_name"], data["policy_number"]), ("Devi Nair", "POL-123456"))
        self.assertIn("Status: Passed automatic checks", out)
        self.assertIn("Confidence parts:", out)
        self.assertIn("Severity because:", out)

    def test_extract_claim_lists_notes_and_warnings(self):
        ClaimDocument.objects.all().delete()
        ClaimDocument.objects.create(claim=self.claim, file=SimpleUploadedFile("form.txt", b"Customer Name: Devi Nair\nPolicy Number: POL-999999"), original_name="form.txt")
        out = self.run_command("extract_claim", self.claim.claim_number)
        self.assertIn("WARNING: Policy number mismatch", out)
        self.assertIn("Note: 'vehicle_details.make' is missing and stored as null.", out)

    def test_unknown_claim_number(self):
        for name in ("process_claim", "extract_claim"):
            with self.assertRaisesMessage(CommandError, "No claim with number CLM-NOPE"):
                call_command(name, "CLM-NOPE")

    def test_process_pending_only_analyses_claims_without_a_result(self):
        other = make_claim(self.claim.claimant, claim_type=Claim.ClaimType.HEALTH, description="Hit by a truck. Door dented.")
        process_claim(self.claim)
        out = self.run_command("process_pending")
        self.assertIn(other.claim_number, out)
        self.assertNotIn(self.claim.claim_number, out)
        self.assertIn("Analysed 1 claim(s).", out)
        self.assertIn("Analysed 0 claim(s).", self.run_command("process_pending"))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class SeedAiDemoTests(TestCase):
    def tearDown(self):
        from django.conf import settings

        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)

    def test_needs_seed_demo_first(self):
        with self.assertRaisesMessage(CommandError, "Run 'python manage.py seed_demo' first"):
            call_command("seed_ai_demo", stdout=StringIO())

    @needs_tesseract
    def test_each_scenario_gives_its_documented_outcome_and_a_rerun_adds_nothing(self):
        call_command("seed_demo", stdout=StringIO())
        out = StringIO()
        call_command("seed_ai_demo", stdout=out)
        text = out.getvalue()
        self.assertEqual(text.count("as expected"), 4, text)
        self.assertNotIn("UNEXPECTED", text)
        before = Claim.objects.count()
        again = StringIO()
        call_command("seed_ai_demo", stdout=again)
        self.assertEqual(again.getvalue().count("already created"), 4)
        self.assertEqual(Claim.objects.count(), before)
