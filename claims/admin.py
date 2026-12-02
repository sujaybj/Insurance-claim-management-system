from django.contrib import admin

from .models import AuditLog, Claim, ClaimDocument, ClaimMessage, ExtractedClaim, StatusHistory, VerifiedClaimData


class DocumentInline(admin.TabularInline):
    model = ClaimDocument
    extra = 0


@admin.register(Claim)
class ClaimAdmin(admin.ModelAdmin):
    list_display = ("claim_number", "claimant", "claim_type", "status", "amount_claimed", "created_at")
    list_filter = ("status", "claim_type")
    search_fields = ("claim_number", "policy_number", "claimant__username")
    inlines = [DocumentInline]


admin.site.register(StatusHistory)
admin.site.register(ClaimMessage)


@admin.register(ExtractedClaim)
class ExtractedClaimAdmin(admin.ModelAdmin):
    list_display = ("claim", "status", "priority", "reviewed_by", "created_at")
    list_filter = ("status", "priority")
    search_fields = ("claim__claim_number", "claim__policy_number")
    readonly_fields = ("created_at", "updated_at")


class ReadOnlyAdmin(admin.ModelAdmin):
    """Append-only tables: staff can look, nobody can add, edit or delete from the admin site."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(VerifiedClaimData)
class VerifiedClaimDataAdmin(ReadOnlyAdmin):
    list_display = ("claim", "version", "source", "customer_name", "policy_number", "damage_severity", "verified_by", "verified_at")
    list_filter = ("source", "damage_severity")
    search_fields = ("claim__claim_number", "policy_number", "customer_name")


@admin.register(AuditLog)
class AuditLogAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "action", "claim_number", "actor")
    list_filter = ("action",)
    search_fields = ("claim_number",)
