import uuid

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


def generate_claim_number():
    return "CLM-" + uuid.uuid4().hex[:8].upper()


def document_upload_path(instance, filename):
    # Random name avoids collisions / guessing; original name kept in the DB.
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    return f"claims/{instance.claim.claim_number}/{uuid.uuid4().hex}.{ext}"


class Claim(models.Model):
    class Status(models.TextChoices):
        RECEIVED = "received", "Received"
        UNDER_REVIEW = "under_review", "Under Review"
        APPROVED = "approved", "Approved"
        DENIED = "denied", "Denied"

    class ClaimType(models.TextChoices):
        AUTO = "auto", "Auto"
        HEALTH = "health", "Health"
        HOME = "home", "Home / Property"
        TRAVEL = "travel", "Travel"
        LIFE = "life", "Life"

    claim_number = models.CharField(
        max_length=20, unique=True, default=generate_claim_number, editable=False
    )
    claimant = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="claims"
    )
    assigned_agent = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_claims",
        limit_choices_to={"role": "agent"},
    )
    policy_number = models.CharField(max_length=30)
    claim_type = models.CharField(max_length=10, choices=ClaimType.choices)
    incident_date = models.DateField()
    amount_claimed = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(1)]
    )
    description = models.TextField()
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.RECEIVED, db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["claimant", "status"])]

    def __str__(self):
        return f"{self.claim_number} ({self.get_status_display()})"

    def change_status(self, new_status, changed_by, note=""):
        """Update status, record history. Returns the history row (or None if unchanged)."""
        if new_status not in self.Status.values:
            raise ValueError(f"Invalid status: {new_status}")
        if new_status == self.status:
            return None
        old = self.status
        self.status = new_status
        self.save(update_fields=["status", "updated_at"])
        return StatusHistory.objects.create(
            claim=self,
            old_status=old,
            new_status=new_status,
            changed_by=changed_by,
            note=note,
        )


class ClaimDocument(models.Model):
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="documents")
    file = models.FileField(upload_to=document_upload_path)
    original_name = models.CharField(max_length=255)
    uploaded_at = models.DateTimeField(default=timezone.now)
    # Filled in by the AI pipeline (claims/ai/ingestion.py)
    ocr_text = models.TextField(blank=True)
    ocr_confidence = models.FloatField(null=True, blank=True)  # 0-1; null = text read directly
    ocr_method = models.CharField(max_length=20, blank=True)
    ocr_done = models.BooleanField(default=False)
    ocr_error = models.TextField(blank=True)

    def __str__(self):
        return self.original_name


class StatusHistory(models.Model):
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="history")
    old_status = models.CharField(max_length=15, choices=Claim.Status.choices)
    new_status = models.CharField(max_length=15, choices=Claim.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True
    )
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name_plural = "status history"


class ClaimMessage(models.Model):
    """Communication thread between staff and claimant on a claim."""

    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class ExtractedClaim(models.Model):
    """AI-extracted data for a claim, waiting for (or past) human review."""

    class Status(models.TextChoices):
        PROCESSING = "processing", "Processing"
        NEEDS_REVIEW = "needs_review", "Needs review"
        AUTO_VERIFIED = "auto_verified", "Passed automatic checks"  # no flags; no person looked at it
        VERIFIED = "verified", "Approved by reviewer"
        REJECTED = "rejected", "Rejected by reviewer"
        FAILED = "failed", "Failed"

    class Priority(models.TextChoices):
        HIGH = "high", "High"
        NORMAL = "normal", "Normal"

    claim = models.OneToOneField(
        Claim, on_delete=models.CASCADE, related_name="extraction"
    )
    data = models.JSONField(default=dict, blank=True)  # the validated JSON
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.PROCESSING, db_index=True
    )
    priority = models.CharField(max_length=6, choices=Priority.choices, default=Priority.NORMAL, db_index=True)
    review_reasons = models.JSONField(default=list, blank=True)  # why a human must look
    original_data = models.JSONField(default=dict, blank=True)  # the AI's version, kept when a reviewer edits
    review_note = models.TextField(blank=True)
    analysis = models.JSONField(default=dict, blank=True)  # photo checks, severity reasons, confidence parts
    error_message = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_extractions",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Extraction for {self.claim.claim_number} ({self.get_status_display()})"

    def current_record(self):
        """The stored verified record, but only while this extraction is still verified."""
        if self.status not in (self.Status.VERIFIED, self.Status.AUTO_VERIFIED):
            return None
        return self.claim.verified_records.order_by("-version").first()


class _AppendOnlyQuerySet(models.QuerySet):
    """Rows of these tables are written once. Updating or deleting them in bulk is refused too."""

    def update(self, **kwargs):
        raise PermissionError("This table is append-only: rows cannot be changed.")

    def delete(self):
        raise PermissionError("This table is append-only: rows cannot be deleted.")


class _AppendOnlyModel(models.Model):
    objects = _AppendOnlyQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError(f"{type(self).__name__} rows cannot be changed once written.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError(f"{type(self).__name__} rows cannot be deleted.")


class VerifiedClaimData(_AppendOnlyModel):
    """The validated, verified claim information, in proper columns so it can be searched.

    One row per approval: a changed approval adds a new version instead of editing the old one.
    `signature` is an HMAC over the data, so a change made directly in the database is detected
    by `verify_integrity()` (python manage.py verify_records).
    """

    class Source(models.TextChoices):
        REVIEWER = "reviewer", "Approved by a reviewer"
        AUTOMATIC = "automatic", "Passed automatic checks"

    # PROTECT: a claim with verified data cannot be deleted by accident (records must be kept).
    claim = models.ForeignKey(Claim, on_delete=models.PROTECT, related_name="verified_records")
    version = models.PositiveIntegerField()
    source = models.CharField(max_length=10, choices=Source.choices)
    customer_name = models.CharField(max_length=120)
    policy_number = models.CharField(max_length=30, db_index=True)
    accident_description = models.TextField(blank=True)
    vehicle_make = models.CharField(max_length=60, blank=True)
    vehicle_model = models.CharField(max_length=60, blank=True)
    vehicle_year = models.PositiveSmallIntegerField(null=True, blank=True)
    damage_description = models.TextField(blank=True)
    damage_severity = models.CharField(max_length=10, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    data = models.JSONField()  # the full validated JSON, exactly as signed
    signature = models.CharField(max_length=64)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    verified_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["claim_id", "-version"]
        constraints = [models.UniqueConstraint(fields=["claim", "version"], name="one_row_per_claim_version")]

    def __str__(self):
        return f"{self.claim.claim_number} v{self.version} ({self.get_source_display()})"

    def verify_integrity(self):
        """Returns a list of problems; an empty list means the row is exactly as it was written."""
        from .ai.storage import columns_from_data, sign

        problems = []
        if not hmac_equal(self.signature, sign(self.claim.claim_number, self.version, self.source, self.data)):
            problems.append("signature does not match the data (the row was changed after it was stored)")
        for name, value in columns_from_data(self.data).items():
            if getattr(self, name) != value:
                problems.append(f"column '{name}' differs from the signed JSON")
        return problems


def hmac_equal(a, b):
    import hmac

    return hmac.compare_digest(str(a), str(b))


class AuditLog(_AppendOnlyModel):
    """Who did what to which claim, and when. Written once, never edited. Holds no personal data values."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    action = models.CharField(max_length=40, db_index=True)
    claim = models.ForeignKey(Claim, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_entries")
    claim_number = models.CharField(max_length=20, blank=True, db_index=True)  # stays readable if the claim is removed
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.claim_number}"
