"""Create four demo claims that show every outcome of the AI check. For local testing / UAT only."""
from datetime import date, timedelta

from django.conf import settings
from django.core.files.base import File
from django.core.management.base import BaseCommand, CommandError

from accounts.models import User
from claims.ai.pipeline import process_claim
from claims.models import Claim, ClaimDocument

MARK = "[AI demo] "
SCENARIOS = [
    {
        "name": "Clean claim",
        "policy": "POL-123456", "amount": 12000,
        "description": MARK + "Maruti Swift 2019 was hit from behind at a signal. Rear bumper cracked.",
        "files": ["sample_claim_form.png", "sample_photo_sharp.jpg"],
        "expect": ("auto_verified", "normal"),
    },
    {
        "name": "Details do not match",
        "policy": "POL-123456", "amount": 727,
        "description": MARK + "My Maruti Swift 2019 was hit from behind. Bumper cracked.",
        "files": ["sample_claim_form_mismatch.png", "sample_photo_sharp.jpg"],
        "expect": ("needs_review", "high"),
    },
    {
        "name": "Bad photo",
        "policy": "POL-123456", "amount": 12000,
        "description": MARK + "Maruti Swift 2019 was hit from behind at a signal. Rear bumper cracked (blurry photo).",
        "files": ["sample_claim_form.png", "sample_photo_blurry.jpg"],
        "expect": ("needs_review", "normal"),
    },
    {
        "name": "Severe damage",
        "policy": "POL-445566", "amount": 450000,
        "description": MARK + "Tata Nexon 2021 rolled over after a tyre burst. Roof crushed, windshield shattered.",
        "files": ["sample_claim_form_severe.png", "sample_photo_sharp.jpg"],
        "expect": ("needs_review", "high"),
    },
]


class Command(BaseCommand):
    help = "Create 4 demo claims (clean, mismatch, bad photo, severe) for claimant_demo and run the AI check. Run seed_demo first."

    def handle(self, *args, **options):
        try:
            claimant = User.objects.get(username="claimant_demo")
        except User.DoesNotExist:
            raise CommandError("Run 'python manage.py seed_demo' first (it creates claimant_demo).")
        samples = settings.BASE_DIR / "samples"
        for s in SCENARIOS:
            if Claim.objects.filter(claimant=claimant, description=s["description"]).exists():
                self.stdout.write(f"{s['name']}: already created, skipped.")
                continue
            claim = Claim.objects.create(
                claimant=claimant, policy_number=s["policy"], claim_type=Claim.ClaimType.AUTO,
                incident_date=date.today() - timedelta(days=5), amount_claimed=s["amount"],
                description=s["description"],
            )
            for name in s["files"]:
                with open(samples / name, "rb") as handle:
                    doc = ClaimDocument(claim=claim, original_name=name)
                    doc.file.save(name, File(handle), save=True)
            ex = process_claim(claim)
            got = (ex.status, ex.priority)
            verdict = "as expected" if got == s["expect"] else f"UNEXPECTED (expected {s['expect'][0]}/{s['expect'][1]})"
            self.stdout.write(f"{s['name']}: {claim.claim_number} -> {ex.get_status_display()}, {ex.priority} priority, {verdict}")
        self.stdout.write(self.style.SUCCESS("Done. Log in as admin_demo and open 'AI review'."))
