"""v1.1: who may decide, admin overrides, own-claim rule, audit-log page, integrity page."""
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from accounts.models import User

from .ai.review import ReviewError, apply_review
from .models import AuditLog, ExtractedClaim, VerifiedClaimData
from .tests import make_claim, make_user

DATA = {
    "customer_name": "Devi Nair", "policy_number": "POL-123456", "accident_description": "Rear-ended at a signal.",
    "vehicle_details": {"make": "Maruti", "model": "Swift", "year": 2019},
    "damage_description": "Rear bumper cracked", "damage_severity": "minor", "images": [],
    "confidence": 0.9,
}


def make_extraction(claim, status=ExtractedClaim.Status.NEEDS_REVIEW):
    return ExtractedClaim.objects.create(claim=claim, status=status, data=dict(DATA), review_reasons=[], analysis={})


class GovernanceBase(TestCase):
    def setUp(self):
        self.claimant = make_user("devi", first_name="Devi", last_name="Nair")
        self.agent = make_user("asha", role=User.Role.AGENT)
        self.admin = make_user("boss", role=User.Role.ADMIN)
        self.claim = make_claim(self.claimant, description="Rear-ended at a signal. Rear bumper cracked.")
        self.ex = make_extraction(self.claim)


class DecisionRuleTests(GovernanceBase):
    def test_agent_approval_is_not_an_override_and_needs_no_note(self):
        apply_review(self.ex, self.agent, "approve")
        entry = AuditLog.objects.get(action="review_approved")
        self.assertIs(entry.detail["override"], False)
        self.assertEqual(self.ex.status, ExtractedClaim.Status.VERIFIED)

    def test_admin_approval_needs_a_reason(self):
        with self.assertRaisesMessage(ReviewError, "overriding the agents' review"):
            apply_review(self.ex, self.admin, "approve")
        self.ex.refresh_from_db()
        self.assertEqual(self.ex.status, ExtractedClaim.Status.NEEDS_REVIEW)
        self.assertFalse(VerifiedClaimData.objects.exists())

    def test_admin_approval_with_reason_is_marked_as_override(self):
        apply_review(self.ex, self.admin, "approve", note="Checked the paper form myself.")
        self.assertIs(AuditLog.objects.get(action="review_approved").detail["override"], True)

    def test_admin_reject_is_marked_as_override_and_agent_reject_is_not(self):
        apply_review(self.ex, self.admin, "reject", note="Policy lapsed.")
        self.assertIs(AuditLog.objects.get(action="review_rejected").detail["override"], True)
        other = make_extraction(make_claim(self.claimant))
        apply_review(other, self.agent, "reject", note="Blurry.")
        self.assertIs(AuditLog.objects.filter(action="review_rejected").latest("id").detail["override"], False)

    def test_admin_reopen_needs_a_reason_and_keeps_it(self):
        apply_review(self.ex, self.agent, "approve")
        with self.assertRaisesMessage(ReviewError, "overriding"):
            apply_review(self.ex, self.admin, "reopen")
        apply_review(self.ex, self.admin, "reopen", note="Wrong vehicle year.")
        self.ex.refresh_from_db()
        self.assertEqual((self.ex.status, self.ex.review_note), (ExtractedClaim.Status.NEEDS_REVIEW, "Wrong vehicle year."))
        self.assertIs(AuditLog.objects.get(action="review_reopened").detail["override"], True)

    def test_agent_reopen_needs_no_reason(self):
        apply_review(self.ex, self.agent, "approve")
        apply_review(self.ex, self.agent, "reopen")
        self.assertIs(AuditLog.objects.get(action="review_reopened").detail["override"], False)

    def test_nobody_may_decide_on_their_own_claim(self):
        for person in (self.agent, self.admin):
            own = make_extraction(make_claim(person))
            for action in ("approve", "reject", "reopen"):
                with self.assertRaisesMessage(ReviewError, "cannot review your own claim"):
                    apply_review(own, person, action, note="x")
            own.refresh_from_db()
            self.assertEqual(own.status, ExtractedClaim.Status.NEEDS_REVIEW)


class ReviewPageTests(GovernanceBase):
    def url(self):
        return reverse("claims:review_detail", args=[self.claim.pk])

    def test_admin_page_explains_the_override(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url()), "overrides the agents")

    def test_agent_page_has_no_override_notice(self):
        self.client.force_login(self.agent)
        self.assertNotContains(self.client.get(self.url()), "overrides the agents")

    def test_admin_without_note_sees_the_error_and_nothing_changes(self):
        self.client.force_login(self.admin)
        r = self.client.post(self.url(), {"action": "approve", **{"customer_name": "Devi Nair", "policy_number": "POL-123456"}}, follow=True)
        self.assertContains(r, "overriding the agents")
        self.ex.refresh_from_db()
        self.assertEqual(self.ex.status, ExtractedClaim.Status.NEEDS_REVIEW)

    def test_own_claim_shows_a_notice_instead_of_the_form(self):
        own = make_claim(self.agent)
        make_extraction(own)
        self.client.force_login(self.agent)
        r = self.client.get(reverse("claims:review_detail", args=[own.pk]))
        self.assertContains(r, "you cannot review it")
        self.assertNotContains(r, 'value="approve"')

    def test_own_claim_post_is_refused(self):
        own = make_claim(self.agent)
        ex = make_extraction(own)
        self.client.force_login(self.agent)
        r = self.client.post(reverse("claims:review_detail", args=[own.pk]), {"action": "reject", "note": "x"}, follow=True)
        self.assertContains(r, "cannot review your own claim")
        ex.refresh_from_db()
        self.assertEqual(ex.status, ExtractedClaim.Status.NEEDS_REVIEW)

    def test_reopen_form_asks_admins_for_a_reason(self):
        apply_review(self.ex, self.agent, "approve")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url()), "Reason (required for admins)")
        self.client.force_login(self.agent)
        self.assertNotContains(self.client.get(self.url()), "Reason (required for admins)")


class AuditPageTests(GovernanceBase):
    url = reverse("claims:panel_audit")

    def test_only_admins_may_open_it(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        for person in (self.claimant, self.agent):
            self.client.force_login(person)
            self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_lists_entries_with_override_marker_and_filters(self):
        apply_review(self.ex, self.admin, "approve", note="Checked.")
        other = make_extraction(make_claim(self.claimant))
        apply_review(other, self.agent, "reject", note="Blurry.")
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertContains(r, "<td>review_approved")
        self.assertContains(r, "override</span>")
        only = self.client.get(self.url, {"action": "review_rejected"})
        self.assertContains(only, "<td>review_rejected</td>")
        self.assertNotContains(only, "<td>review_approved")
        by_number = self.client.get(self.url, {"claim": self.claim.claim_number})
        self.assertContains(by_number, self.claim.claim_number)
        self.assertNotContains(by_number, other.claim.claim_number)
        self.assertContains(self.client.get(self.url, {"claim": "CLM-NOPE"}), "No entries match.")

    def test_long_logs_are_paged(self):
        for i in range(60):
            AuditLog.objects.create(action="ping", claim_number=f"CLM-{i}")
        self.client.force_login(self.admin)
        first = self.client.get(self.url, {"action": "ping"})
        self.assertContains(first, "Page 1 of 2")
        self.assertContains(first, "action=ping")
        second = self.client.get(self.url, {"action": "ping", "page": 2})
        self.assertContains(second, "Newer")

    def test_log_cannot_be_changed_from_the_page_or_the_orm(self):
        apply_review(self.ex, self.agent, "approve")
        entry = AuditLog.objects.first()
        entry.action = "something_else"
        with self.assertRaises(Exception):
            entry.save()
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.url, {"delete": "1"}).status_code, 200)  # POST is simply ignored
        self.assertTrue(AuditLog.objects.exists())


class IntegrityPageTests(GovernanceBase):
    url = reverse("claims:panel_integrity")

    def test_only_admins_may_open_it(self):
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url).status_code, 403)

    def test_page_does_nothing_until_the_button_is_pressed(self):
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertContains(r, "Check all records now")
        self.assertFalse(AuditLog.objects.filter(action="integrity_checked").exists())

    def test_clean_records_pass(self):
        apply_review(self.ex, self.agent, "approve")
        self.client.force_login(self.admin)
        r = self.client.post(self.url)
        self.assertContains(r, "All 1 verified record(s) are unchanged.")
        entry = AuditLog.objects.get(action="integrity_checked")
        self.assertEqual((entry.detail["total"], entry.detail["failed"], entry.actor), (1, 0, self.admin))

    def test_a_record_changed_in_the_database_is_reported_and_logged(self):
        apply_review(self.ex, self.agent, "approve")
        record = VerifiedClaimData.objects.get()
        table = VerifiedClaimData._meta.db_table
        with connection.cursor() as cursor:
            cursor.execute(f"UPDATE {table} SET policy_number = %s WHERE id = %s", ["POL-000000", record.pk])
        self.client.force_login(self.admin)
        r = self.client.post(self.url)
        self.assertContains(r, "1 of 1 record(s) failed the check.")
        self.assertTrue(AuditLog.objects.filter(action="integrity_failed", actor=self.admin).exists())
        self.assertEqual(AuditLog.objects.get(action="integrity_checked").detail["failed"], 1)

    def test_panel_home_links_to_both_pages(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("claims:panel_home"))
        self.assertContains(r, self.url)
        self.assertContains(r, reverse("claims:panel_audit"))
