from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import (
    APIKey,
    AuditLog,
    CustomerDocument,
    DocumentVisibility,
    Escalation,
    EscalationStatus,
    Organization,
    Role,
)


PASSWORD = "DemoPass123!"


class AuthorizationWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", "--reset", verbosity=0)

    def login(self, email):
        self.assertTrue(self.client.login(username=email, password=PASSWORD))

    def test_customer_cannot_download_non_customer_visible_document(self):
        self.login("customer@acme.test")
        acme = Organization.objects.get(name="Acme Analytics")
        restricted = CustomerDocument.objects.filter(organization=acme).exclude(
            visibility=DocumentVisibility.CUSTOMER
        ).first()
        self.assertIsNotNone(restricted)
        response = self.client.get(reverse("document_download", args=[restricted.pk]))
        self.assertEqual(response.status_code, 403)

    def test_customer_escalation_detail_hides_internal_notes_and_comments(self):
        self.login("customer@acme.test")
        escalation = Escalation.objects.filter(organization__name="Acme Analytics").first()
        response = self.client.get(reverse("escalation_detail", args=[escalation.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("Internal triage note", body)
        self.assertNotIn("validate tenant logs", body)

    def test_account_manager_cannot_view_unassigned_organization(self):
        self.login("manager@customerops.test")
        other_org = Organization.objects.get(name="CedarWorks AI")
        response = self.client.get(reverse("organization_detail", args=[other_org.pk]))
        self.assertEqual(response.status_code, 404)

    def test_support_agent_cannot_export_renewal_risk(self):
        self.login("support@customerops.test")
        response = self.client.get(reverse("report_export", args=["renewals"]))
        self.assertEqual(response.status_code, 403)

    def test_api_key_rotation_changes_hash_and_writes_audit(self):
        self.login("admin@customerops.test")
        key = APIKey.objects.filter(organization__name="Acme Analytics").first()
        old_hash = key.secret_hash
        response = self.client.post(reverse("api_key_rotate", args=[key.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        key.refresh_from_db()
        self.assertNotEqual(key.secret_hash, old_hash)
        self.assertTrue(AuditLog.objects.filter(action="api_key.rotated", object_id=str(key.pk)).exists())

    def test_api_key_json_endpoint_is_scoped_to_owning_organization(self):
        admin = Organization.objects.get(name="Acme Analytics").owner
        acme = Organization.objects.get(name="Acme Analytics")
        other = Organization.objects.exclude(pk=acme.pk).first()
        _key, secret = APIKey.issue(
            organization=acme,
            name="Test scoped key",
            created_by=admin,
            scopes="read:organization",
        )
        allowed = self.client.get(
            reverse("organization_summary_api", args=[acme.pk]),
            HTTP_AUTHORIZATION=f"Bearer {secret}",
        )
        denied = self.client.get(
            reverse("organization_summary_api", args=[other.pk]),
            HTTP_AUTHORIZATION=f"Bearer {secret}",
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["name"], "Acme Analytics")
        self.assertEqual(denied.status_code, 403)

    def test_support_agent_can_transition_assigned_escalation(self):
        self.login("support@customerops.test")
        escalation = Escalation.objects.filter(
            assigned_agent__email="support@customerops.test", status=EscalationStatus.OPEN
        ).first()
        response = self.client.post(
            reverse("escalation_transition", args=[escalation.pk]),
            {"status": EscalationStatus.WAITING_ON_CUSTOMER},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        escalation.refresh_from_db()
        self.assertEqual(escalation.status, EscalationStatus.WAITING_ON_CUSTOMER)
        self.assertTrue(
            AuditLog.objects.filter(action="escalation.status_changed", object_id=str(escalation.pk)).exists()
        )
