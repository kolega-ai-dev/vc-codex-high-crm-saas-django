from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.utils import timezone

from crm.models import (
    APIKey,
    AuditLog,
    CommentVisibility,
    Contact,
    ContactPermission,
    CustomerDocument,
    Deal,
    DealStage,
    DocumentCategory,
    DocumentVisibility,
    Escalation,
    EscalationComment,
    EscalationSeverity,
    EscalationStatus,
    HealthState,
    ImportBatch,
    Notification,
    Organization,
    OrganizationStatus,
    Plan,
    Profile,
    Role,
    Webhook,
    WebhookDelivery,
)


User = get_user_model()
DEMO_PASSWORD = "DemoPass123!"


class Command(BaseCommand):
    help = "Seed the Customer Operations CRM with realistic demo data."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete existing demo data before seeding.")

    def handle(self, *args, **options):
        if options["reset"]:
            self.stdout.write("Resetting CRM demo data...")
            for model in [
                WebhookDelivery,
                Webhook,
                APIKey,
                CustomerDocument,
                EscalationComment,
                Escalation,
                Deal,
                Contact,
                ImportBatch,
                AuditLog,
                Notification,
                Organization,
                Plan,
            ]:
                model.objects.all().delete()
            User.objects.filter(email__contains=".test").delete()

        users = self._users()
        plans = self._plans()
        orgs = self._organizations(plans, users)
        self._contacts(orgs, users)
        self._deals(orgs, users)
        self._escalations(orgs, users)
        self._documents(orgs, users)
        self._integrations(orgs, users)
        self._activity(orgs, users)

        self.stdout.write(self.style.SUCCESS("Seed data ready."))
        self.stdout.write("Demo password for all accounts: DemoPass123!")
        for email in [
            "admin@customerops.test",
            "manager@customerops.test",
            "support@customerops.test",
            "customer@acme.test",
        ]:
            self.stdout.write(f" - {email}")

    def _user(self, email, role, first, last, organization=None, is_staff=False, is_superuser=False):
        user, created = User.objects.get_or_create(
            username=email,
            defaults={
                "email": email,
                "first_name": first,
                "last_name": last,
                "is_staff": is_staff,
                "is_superuser": is_superuser,
            },
        )
        if created:
            user.set_password(DEMO_PASSWORD)
        user.email = email
        user.first_name = first
        user.last_name = last
        user.is_active = True
        user.is_staff = is_staff
        user.is_superuser = is_superuser
        user.save()
        Profile.objects.get_or_create(user=user)
        user.profile.role = role
        user.profile.organization = organization
        user.profile.title = {
            Role.PLATFORM_ADMIN: "Platform operations lead",
            Role.ACCOUNT_MANAGER: "Strategic account manager",
            Role.SUPPORT_AGENT: "Senior support agent",
            Role.CUSTOMER_CONTACT: "Customer administrator",
        }[role]
        user.profile.save()
        return user

    def _users(self):
        return {
            "admin": self._user(
                "admin@customerops.test",
                Role.PLATFORM_ADMIN,
                "Priya",
                "Shah",
                is_staff=True,
                is_superuser=True,
            ),
            "manager": self._user(
                "manager@customerops.test", Role.ACCOUNT_MANAGER, "Morgan", "Lee"
            ),
            "manager2": self._user(
                "manager2@customerops.test", Role.ACCOUNT_MANAGER, "Elena", "Rivera"
            ),
            "support": self._user(
                "support@customerops.test", Role.SUPPORT_AGENT, "Sam", "Taylor"
            ),
            "support2": self._user(
                "support2@customerops.test", Role.SUPPORT_AGENT, "Nadia", "Okafor"
            ),
        }

    def _plans(self):
        data = [
            ("Starter", 799, 10, "Business hours"),
            ("Growth", 2499, 50, "Priority"),
            ("Enterprise", 7500, 250, "Dedicated success"),
        ]
        plans = {}
        for name, price, seats, support in data:
            plans[name], _ = Plan.objects.update_or_create(
                name=name,
                defaults={
                    "monthly_price": price,
                    "seats_included": seats,
                    "support_tier": support,
                    "is_active": True,
                },
            )
        return plans

    def _organizations(self, plans, users):
        today = timezone.localdate()
        rows = [
            ("Acme Analytics", "Enterprise", OrganizationStatus.ACTIVE, users["manager"], 34, 91, HealthState.EXCELLENT),
            ("Northwind Robotics", "Growth", OrganizationStatus.AT_RISK, users["manager"], 21, 48, HealthState.WATCH),
            ("Summit BioCloud", "Enterprise", OrganizationStatus.ACTIVE, users["manager"], 78, 72, HealthState.HEALTHY),
            ("Harbor Ledger", "Starter", OrganizationStatus.ONBOARDING, users["manager"], 110, 66, HealthState.HEALTHY),
            ("CedarWorks AI", "Growth", OrganizationStatus.ACTIVE, users["manager2"], 45, 57, HealthState.WATCH),
            ("BluePeak Logistics", "Enterprise", OrganizationStatus.AT_RISK, users["manager2"], 12, 32, HealthState.CRITICAL),
            ("Aster Schools", "Starter", OrganizationStatus.PAUSED, users["manager2"], 160, 39, HealthState.CRITICAL),
            ("Finch Retail Group", "Growth", OrganizationStatus.ACTIVE, users["manager"], 64, 84, HealthState.EXCELLENT),
        ]
        orgs = []
        for name, plan, status, owner, days, score, health in rows:
            org, _ = Organization.objects.update_or_create(
                name=name,
                defaults={
                    "plan": plans[plan],
                    "status": status,
                    "owner": owner,
                    "renewal_date": today + timedelta(days=days),
                    "billing_contact_email": f"billing@{name.lower().split()[0]}.example.test",
                    "health_score": score,
                    "health_state": health,
                    "risk_notes": (
                        "Mock internal renewal risk assessment: validate executive sponsor, confirm procurement path, "
                        "and review expansion blockers before the next QBR."
                    ),
                },
            )
            orgs.append(org)
        return orgs

    def _contacts(self, orgs, users):
        names = [
            ("Jordan Kim", "VP Operations", ContactPermission.EXECUTIVE),
            ("Casey Brown", "Billing manager", ContactPermission.BILLING),
            ("Taylor Singh", "Platform engineer", ContactPermission.TECHNICAL),
        ]
        for org in orgs:
            prefix = org.name.lower().split()[0]
            for i, (name, title, permission) in enumerate(names):
                email = f"{name.split()[0].lower()}.{prefix}@example.test"
                Contact.objects.update_or_create(
                    organization=org,
                    email=email,
                    defaults={
                        "name": name,
                        "phone": f"+1-555-01{org.id:02d}{i}",
                        "title": title,
                        "permission": permission,
                        "invited_by": users["manager"],
                    },
                )

        acme = Organization.objects.get(name="Acme Analytics")
        customer = self._user(
            "customer@acme.test",
            Role.CUSTOMER_CONTACT,
            "Alex",
            "Chen",
            organization=acme,
        )
        contact, _ = Contact.objects.update_or_create(
            organization=acme,
            email=customer.email,
            defaults={
                "name": "Alex Chen",
                "phone": "+1-555-0100",
                "title": "Revenue systems lead",
                "permission": ContactPermission.TECHNICAL,
                "user": customer,
                "invite_accepted_at": timezone.now(),
            },
        )
        customer.profile.organization = acme
        customer.profile.save(update_fields=["organization", "updated_at"])
        contact.user = customer
        contact.save(update_fields=["user"])

    def _deals(self, orgs, users):
        stages = [
            DealStage.LEAD,
            DealStage.QUALIFIED,
            DealStage.PROPOSAL,
            DealStage.NEGOTIATION,
            DealStage.CLOSED_WON,
            DealStage.RENEWAL_PENDING,
        ]
        for i in range(12):
            org = orgs[i % len(orgs)]
            stage = stages[i % len(stages)]
            probability = {
                DealStage.LEAD: 15,
                DealStage.QUALIFIED: 35,
                DealStage.PROPOSAL: 55,
                DealStage.NEGOTIATION: 75,
                DealStage.CLOSED_WON: 100,
                DealStage.RENEWAL_PENDING: 80,
            }[stage]
            Deal.objects.update_or_create(
                organization=org,
                title=f"{org.name} renewal and expansion {i + 1}",
                defaults={
                    "owner": org.owner,
                    "stage": stage,
                    "value": Decimal(18000 + i * 7200),
                    "probability": probability,
                    "close_date": timezone.localdate() + timedelta(days=20 + i * 9),
                    "notes": "Internal deal note: procurement path, champion sentiment, security review, and expansion scope.",
                },
            )

    def _escalations(self, orgs, users):
        severities = [
            EscalationSeverity.LOW,
            EscalationSeverity.MEDIUM,
            EscalationSeverity.HIGH,
            EscalationSeverity.CRITICAL,
        ]
        statuses = [
            EscalationStatus.OPEN,
            EscalationStatus.WAITING_ON_CUSTOMER,
            EscalationStatus.WAITING_ON_INTERNAL,
            EscalationStatus.RESOLVED,
        ]
        for i in range(15):
            org = orgs[i % len(orgs)]
            agent = users["support"] if i % 2 == 0 else users["support2"]
            escalation, _ = Escalation.objects.update_or_create(
                organization=org,
                title=f"{org.name} support escalation {i + 1}",
                defaults={
                    "severity": severities[i % len(severities)],
                    "status": statuses[i % len(statuses)],
                    "assigned_agent": agent,
                    "customer_visible_summary": "Customer-visible update: the team is investigating a workflow-impacting issue and will post the next update here.",
                    "internal_notes": "Internal note: validate tenant logs, confirm impact window, and coordinate with engineering before sharing RCA.",
                    "created_by": agent,
                },
            )
            EscalationComment.objects.get_or_create(
                escalation=escalation,
                author=agent,
                visibility=CommentVisibility.INTERNAL,
                body="Internal triage note with mock diagnostic context and next owner.",
            )
            EscalationComment.objects.get_or_create(
                escalation=escalation,
                author=agent,
                visibility=CommentVisibility.CUSTOMER,
                body="We have reproduced the issue and are preparing the next customer-safe update.",
            )

    def _documents(self, orgs, users):
        categories = [
            DocumentCategory.CONTRACT,
            DocumentCategory.SECURITY,
            DocumentCategory.INVOICE,
            DocumentCategory.ONBOARDING,
        ]
        visibilities = [
            DocumentVisibility.CUSTOMER,
            DocumentVisibility.INTERNAL,
            DocumentVisibility.BILLING,
        ]
        for i in range(12):
            org = orgs[i % len(orgs)]
            title = f"{org.name} {categories[i % len(categories)].label} Q{i + 1}"
            doc, created = CustomerDocument.objects.get_or_create(
                organization=org,
                title=title,
                defaults={
                    "category": categories[i % len(categories)],
                    "visibility": visibilities[i % len(visibilities)],
                    "description": "Mock customer document generated for local benchmark data.",
                    "original_filename": f"{org.slug or org.id}-document-{i + 1}.txt",
                    "content_type": "text/plain",
                    "size": 0,
                    "uploaded_by": org.owner,
                },
            )
            if created or not doc.file:
                content = (
                    f"Mock {doc.get_category_display()} for {org.name}\n"
                    "This file contains seeded demo data only.\n"
                    f"Visibility: {doc.get_visibility_display()}\n"
                ).encode("utf-8")
                doc.file.save(doc.original_filename, ContentFile(content), save=False)
                doc.size = len(content)
                doc.save(update_fields=["file", "size"])

    def _integrations(self, orgs, users):
        for i, org in enumerate(orgs[:4]):
            if not org.api_keys.exists():
                APIKey.issue(
                    organization=org,
                    name=f"{org.name} production integration",
                    created_by=users["admin"],
                    scopes="read:organization,read:escalations,write:webhooks",
                )
        for org in orgs[:3]:
            if not org.webhooks.exists():
                webhook, _secret = Webhook.create_with_secret(
                    organization=org,
                    name=f"{org.name} customer operations webhook",
                    target_url="https://webhooks.example.test/customer-ops",
                    events="escalation.created,escalation.updated,deal.updated",
                    created_by=users["admin"],
                )
                WebhookDelivery.objects.create(
                    webhook=webhook,
                    event_type="webhook.test",
                    request_url=webhook.target_url,
                    result="success",
                    response_summary="Mock delivery accepted with HTTP 202",
                )

    def _activity(self, orgs, users):
        for org in orgs:
            AuditLog.objects.get_or_create(
                organization=org,
                action="seed.organization_ready",
                object_type="Organization",
                object_id=str(org.id),
                defaults={
                    "actor": users["admin"],
                    "summary": f"Seeded {org.name} with contacts, deals, documents, and workflow data.",
                    "metadata": {"seed": True},
                },
            )
            Notification.objects.get_or_create(
                user=org.owner,
                organization=org,
                title=f"Renewal review: {org.name}",
                body=f"{org.name} renews on {org.renewal_date}. Review health and open escalations.",
                url=org.get_absolute_url(),
            )
