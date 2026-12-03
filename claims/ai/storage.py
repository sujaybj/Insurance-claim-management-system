"""Step 7: store verified claim data securely.

  * only data that passes validation is stored (nothing half-valid reaches this table),
  * stored in real columns for searching, plus the exact signed JSON,
  * rows are append-only; a changed approval becomes a new version,
  * every row carries an HMAC signature so edits made directly in the database are detected.
"""
import hmac
import json
from hashlib import sha256

from django.conf import settings
from django.db import transaction

from claims.models import VerifiedClaimData

from .schema import ExtractedClaimData
from .validation import validate_extraction


class StorageError(Exception):
    """The data cannot be stored; the message says why."""


def columns_from_data(data: dict) -> dict:
    """The searchable columns that are copied out of the JSON (blank text instead of null)."""
    vehicle = data.get("vehicle_details") or {}
    return {
        "customer_name": data.get("customer_name") or "",
        "policy_number": data.get("policy_number") or "",
        "accident_description": data.get("accident_description") or "",
        "vehicle_make": vehicle.get("make") or "",
        "vehicle_model": vehicle.get("model") or "",
        "vehicle_year": vehicle.get("year"),
        "damage_description": data.get("damage_description") or "",
        "damage_severity": data.get("damage_severity") or "",
        "confidence": data.get("confidence"),
    }


def sign(claim_number: str, version: int, source: str, data: dict) -> str:
    message = json.dumps(
        {"claim": claim_number, "version": version, "source": source, "data": data},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()
    return hmac.new(str(settings.RECORD_SIGNING_KEY).encode(), message, sha256).hexdigest()


def store_verified(extraction, source: str, user=None):
    """Write the extraction's data as the next verified version. Returns the row.

    If the latest version already holds this exact data from this source, nothing new is written.
    """
    claim = extraction.claim
    report = validate_extraction(claim, extraction.data, claim.description)
    if not report.is_valid:
        raise StorageError("Not stored: " + " ".join(i.message for i in report.errors))
    data = ExtractedClaimData.model_validate(extraction.data).to_json_dict()

    with transaction.atomic():
        latest = claim.verified_records.order_by("-version").first()
        if latest and latest.data == data and latest.source == source:
            return latest
        version = (latest.version + 1) if latest else 1
        return VerifiedClaimData.objects.create(
            claim=claim, version=version, source=source, data=data,
            signature=sign(claim.claim_number, version, source, data),
            verified_by=user if getattr(user, "pk", None) else None,
            **columns_from_data(data),
        )


def check_all_records():
    """Verify every stored record. Returns (total, [(record, problems), ...]) for the ones that fail."""
    from claims.models import VerifiedClaimData

    total, bad = 0, []
    for record in VerifiedClaimData.objects.select_related("claim").iterator():
        total += 1
        problems = record.verify_integrity()
        if problems:
            bad.append((record, problems))
    return total, bad
