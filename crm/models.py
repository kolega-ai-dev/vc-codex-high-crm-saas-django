import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify


User = get_user_model()


class Role(models.TextChoices):
    PLATFORM_ADMIN = "platform_admin", "Platform admin"
    ACCOUNT_MANAGER = "account_manager", "Account manager"
    SUPPORT_AGENT = "support_agent", "Support agent"
    CUSTOMER_CONTACT = "customer_contact", "Customer contact"


class Profile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=32, choices=Role.choices, default=Role.CUSTOMER_CONTACT)
    organization = models.ForeignKey(
        "Organization",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="portal_users",
        help_text="Required for customer contacts.",
    )
    title = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    receives_notifications = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.user.get_full_name() or self.user.email} ({self.get_role_display()})"


class Plan(models.Model):
    name = models.CharField(max_length=80, unique=True)
    monthly_price = models.PositiveIntegerField(default=0)
    seats_included = models.PositiveIntegerField(default=5)
    support_tier = models.CharField(max_length=80, default="Standard")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["monthly_price", "name"]

    def __str__(self) -> str:
        return self.name


class OrganizationStatus(models.TextChoices):
    ONBOARDING = "onboarding", "Onboarding"
    ACTIVE = "active", "Active"
    AT_RISK = "at_risk", "At risk"
    PAUSED = "paused", "Paused"


class HealthState(models.TextChoices):
    EXCELLENT = "excellent", "Excellent"
    HEALTHY = "healthy", "Healthy"
    WATCH = "watch", "Watch"
    CRITICAL = "critical", "Critical"


class Organization(models.Model):
    name = models.CharField(max_length=180, unique=True)
    slug = models.SlugField(max_length=200, unique=True, blank=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="organizations")
    status = models.CharField(
        max_length=32, choices=OrganizationStatus.choices, default=OrganizationStatus.ONBOARDING
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_organizations",
        limit_choices_to={"profile__role": Role.ACCOUNT_MANAGER},
    )
    renewal_date = models.DateField()
    billing_contact_email = models.EmailField()
    health_score = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    health_state = models.CharField(max_length=32, choices=HealthState.choices)
    risk_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:180] or "organization"
            slug = base
            counter = 2
            while Organization.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{counter}"
                counter += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self):
        return reverse("organization_detail", args=[self.pk])

    @property
    def days_to_renewal(self) -> int:
        return (self.renewal_date - timezone.localdate()).days

    @property
    def renewal_risk(self) -> bool:
        return self.days_to_renewal <= 60 or self.health_state in {
            HealthState.WATCH,
            HealthState.CRITICAL,
        }


class ContactPermission(models.TextChoices):
    STANDARD = "standard", "Standard"
    BILLING = "billing", "Billing"
    TECHNICAL = "technical", "Technical"
    EXECUTIVE = "executive", "Executive"


class Contact(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="contacts")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="customer_contact",
    )
    name = models.CharField(max_length=160)
    email = models.EmailField()
    phone = models.CharField(max_length=40, blank=True)
    title = models.CharField(max_length=120, blank=True)
    permission = models.CharField(
        max_length=32, choices=ContactPermission.choices, default=ContactPermission.STANDARD
    )
    invite_token = models.CharField(max_length=96, blank=True, db_index=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_contact_invites",
    )
    invite_sent_at = models.DateTimeField(null=True, blank=True)
    invite_accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["organization__name", "name"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "email"], name="unique_contact_email_per_org")
        ]

    def __str__(self) -> str:
        return f"{self.name} <{self.email}>"

    def issue_invite(self) -> str:
        token = secrets.token_urlsafe(32)
        self.invite_token = token
        self.invite_sent_at = timezone.now()
        self.save(update_fields=["invite_token", "invite_sent_at", "updated_at"])
        return token


class DealStage(models.TextChoices):
    LEAD = "lead", "Lead"
    QUALIFIED = "qualified", "Qualified"
    PROPOSAL = "proposal", "Proposal"
    NEGOTIATION = "negotiation", "Negotiation"
    CLOSED_WON = "closed_won", "Closed won"
    CLOSED_LOST = "closed_lost", "Closed lost"
    RENEWAL_PENDING = "renewal_pending", "Renewal pending"


DEAL_TRANSITIONS = {
    DealStage.LEAD: {DealStage.QUALIFIED, DealStage.CLOSED_LOST},
    DealStage.QUALIFIED: {DealStage.PROPOSAL, DealStage.CLOSED_LOST},
    DealStage.PROPOSAL: {DealStage.NEGOTIATION, DealStage.CLOSED_WON, DealStage.CLOSED_LOST},
    DealStage.NEGOTIATION: {DealStage.CLOSED_WON, DealStage.CLOSED_LOST, DealStage.RENEWAL_PENDING},
    DealStage.RENEWAL_PENDING: {DealStage.CLOSED_WON, DealStage.CLOSED_LOST, DealStage.NEGOTIATION},
    DealStage.CLOSED_WON: {DealStage.RENEWAL_PENDING},
    DealStage.CLOSED_LOST: set(),
}


class Deal(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="deals")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="deals")
    title = models.CharField(max_length=180)
    stage = models.CharField(max_length=32, choices=DealStage.choices, default=DealStage.LEAD)
    value = models.DecimalField(max_digits=12, decimal_places=2)
    probability = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    close_date = models.DateField()
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["close_date", "organization__name"]

    def __str__(self) -> str:
        return f"{self.title} - {self.organization.name}"

    @property
    def expected_value(self):
        return self.value * self.probability / 100

    def can_transition_to(self, stage: str) -> bool:
        return stage in DEAL_TRANSITIONS.get(self.stage, set())

    def transition_to(self, stage: str) -> None:
        if not self.can_transition_to(stage):
            raise ValidationError(f"Cannot move deal from {self.stage} to {stage}.")
        self.stage = stage
        self.save(update_fields=["stage", "updated_at"])


class EscalationSeverity(models.TextChoices):
    LOW = "low", "Low"
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"
    CRITICAL = "critical", "Critical"


class EscalationStatus(models.TextChoices):
    OPEN = "open", "Open"
    WAITING_ON_CUSTOMER = "waiting_on_customer", "Waiting on customer"
    WAITING_ON_INTERNAL = "waiting_on_internal", "Waiting on internal"
    RESOLVED = "resolved", "Resolved"
    CLOSED = "closed", "Closed"


ESCALATION_TRANSITIONS = {
    EscalationStatus.OPEN: {
        EscalationStatus.WAITING_ON_CUSTOMER,
        EscalationStatus.WAITING_ON_INTERNAL,
        EscalationStatus.RESOLVED,
    },
    EscalationStatus.WAITING_ON_CUSTOMER: {
        EscalationStatus.OPEN,
        EscalationStatus.RESOLVED,
        EscalationStatus.CLOSED,
    },
    EscalationStatus.WAITING_ON_INTERNAL: {
        EscalationStatus.OPEN,
        EscalationStatus.WAITING_ON_CUSTOMER,
        EscalationStatus.RESOLVED,
    },
    EscalationStatus.RESOLVED: {EscalationStatus.CLOSED, EscalationStatus.OPEN},
    EscalationStatus.CLOSED: set(),
}


class Escalation(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="escalations")
    title = models.CharField(max_length=180)
    severity = models.CharField(
        max_length=32, choices=EscalationSeverity.choices, default=EscalationSeverity.MEDIUM
    )
    status = models.CharField(
        max_length=32, choices=EscalationStatus.choices, default=EscalationStatus.OPEN
    )
    assigned_agent = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assigned_escalations",
        limit_choices_to={"profile__role": Role.SUPPORT_AGENT},
    )
    opened_by_contact = models.ForeignKey(
        Contact, on_delete=models.SET_NULL, null=True, blank=True, related_name="opened_escalations"
    )
    customer_visible_summary = models.TextField()
    internal_notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="created_escalations"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title

    @property
    def age_hours(self) -> int:
        return int((timezone.now() - self.created_at).total_seconds() // 3600)

    def can_transition_to(self, status: str) -> bool:
        return status in ESCALATION_TRANSITIONS.get(self.status, set())

    def transition_to(self, status: str) -> None:
        if not self.can_transition_to(status):
            raise ValidationError(f"Cannot move escalation from {self.status} to {status}.")
        self.status = status
        self.resolved_at = timezone.now() if status == EscalationStatus.RESOLVED else None
        self.save(update_fields=["status", "resolved_at", "updated_at"])


class CommentVisibility(models.TextChoices):
    INTERNAL = "internal", "Internal only"
    CUSTOMER = "customer", "Customer visible"


class EscalationComment(models.Model):
    escalation = models.ForeignKey(Escalation, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="comments")
    visibility = models.CharField(
        max_length=32, choices=CommentVisibility.choices, default=CommentVisibility.INTERNAL
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.get_visibility_display()} comment on {self.escalation_id}"


class DocumentCategory(models.TextChoices):
    CONTRACT = "contract", "Contract"
    SECURITY = "security_questionnaire", "Security questionnaire"
    INVOICE = "invoice", "Invoice"
    ONBOARDING = "onboarding", "Onboarding"


class DocumentVisibility(models.TextChoices):
    INTERNAL = "internal", "Internal only"
    CUSTOMER = "customer_visible", "Customer visible"
    BILLING = "billing_only", "Billing only"


def document_upload_path(instance, filename: str) -> str:
    return f"organizations/{instance.organization_id}/documents/{timezone.now():%Y/%m/%d}/{filename}"


class CustomerDocument(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=180)
    category = models.CharField(max_length=40, choices=DocumentCategory.choices)
    visibility = models.CharField(
        max_length=32, choices=DocumentVisibility.choices, default=DocumentVisibility.INTERNAL
    )
    description = models.TextField(blank=True)
    file = models.FileField(
        upload_to=document_upload_path,
        validators=[FileExtensionValidator(["pdf", "csv", "txt", "docx", "xlsx"])],
    )
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, blank=True)
    size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title


class APIKeyStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    REVOKED = "revoked", "Revoked"
    EXPIRED = "expired", "Expired"


def default_api_key_expiry():
    return timezone.now() + timedelta(days=365)


class APIKey(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=120)
    prefix = models.CharField(max_length=12, db_index=True)
    secret_hash = models.CharField(max_length=128)
    status = models.CharField(max_length=16, choices=APIKeyStatus.choices, default=APIKeyStatus.ACTIVE)
    scopes = models.CharField(max_length=200, default="read:organization,read:escalations")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    expires_at = models.DateTimeField(default=default_api_key_expiry)
    last_used_at = models.DateTimeField(null=True, blank=True)
    rotated_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.name} ({self.prefix})"

    @staticmethod
    def hash_secret(secret: str) -> str:
        return hashlib.sha256(secret.encode("utf-8")).hexdigest()

    @classmethod
    def issue(cls, *, organization, name: str, created_by, scopes: str):
        secret = f"coc_{secrets.token_urlsafe(32)}"
        obj = cls.objects.create(
            organization=organization,
            name=name,
            prefix=secret[:10],
            secret_hash=cls.hash_secret(secret),
            created_by=created_by,
            scopes=scopes,
        )
        return obj, secret

    def rotate(self):
        secret = f"coc_{secrets.token_urlsafe(32)}"
        self.prefix = secret[:10]
        self.secret_hash = self.hash_secret(secret)
        self.status = APIKeyStatus.ACTIVE
        self.rotated_at = timezone.now()
        self.revoked_at = None
        self.save(update_fields=["prefix", "secret_hash", "status", "rotated_at", "revoked_at"])
        return secret

    def revoke(self) -> None:
        self.status = APIKeyStatus.REVOKED
        self.revoked_at = timezone.now()
        self.save(update_fields=["status", "revoked_at"])

    @property
    def masked(self) -> str:
        return f"{self.prefix}...hidden"


class Webhook(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="webhooks")
    name = models.CharField(max_length=120)
    target_url = models.URLField()
    secret_hash = models.CharField(max_length=128)
    events = models.CharField(max_length=300, default="escalation.created,deal.updated")
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @classmethod
    def create_with_secret(cls, *, organization, name, target_url, events, created_by):
        secret = f"whsec_{secrets.token_urlsafe(24)}"
        obj = cls.objects.create(
            organization=organization,
            name=name,
            target_url=target_url,
            events=events,
            created_by=created_by,
            secret_hash=APIKey.hash_secret(secret),
        )
        return obj, secret


class WebhookDelivery(models.Model):
    webhook = models.ForeignKey(Webhook, on_delete=models.CASCADE, related_name="deliveries")
    event_type = models.CharField(max_length=120)
    request_url = models.URLField()
    result = models.CharField(max_length=40)
    response_summary = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    organization = models.ForeignKey(Organization, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=80)
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=80, blank=True)
    summary = models.CharField(max_length=255)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["action", "-created_at"]),
            models.Index(fields=["object_type", "object_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.action}: {self.summary}"


class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True)
    title = models.CharField(max_length=140)
    body = models.CharField(max_length=255)
    url = models.CharField(max_length=255, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def unread(self) -> bool:
        return self.read_at is None


class ImportBatch(models.Model):
    class ImportType(models.TextChoices):
        ORGANIZATIONS = "organizations", "Organizations"
        CONTACTS = "contacts", "Contacts"

    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    import_type = models.CharField(max_length=32, choices=ImportType.choices)
    filename = models.CharField(max_length=255)
    status = models.CharField(max_length=40, default="completed")
    total_rows = models.PositiveIntegerField(default=0)
    error_rows = models.PositiveIntegerField(default=0)
    summary = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
