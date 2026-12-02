"""Audit trail: one row per important action. Never put personal data values in `detail`."""
from .models import AuditLog


def log(action: str, claim=None, actor=None, **detail) -> AuditLog:
    return AuditLog.objects.create(
        action=action,
        claim=claim,
        claim_number=claim.claim_number if claim else "",
        actor=actor if getattr(actor, "pk", None) else None,
        detail=detail,
    )
