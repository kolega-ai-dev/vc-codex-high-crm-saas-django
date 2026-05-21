import csv
from io import TextIOWrapper

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.db.models import Q

from .authz import is_account_manager, is_platform_admin, is_support_agent, visible_organizations
from .models import (
    APIKey,
    CommentVisibility,
    Contact,
    CustomerDocument,
    Deal,
    Escalation,
    EscalationComment,
    Organization,
    Plan,
    Profile,
    Role,
    Webhook,
)


User = get_user_model()


class StyledFormMixin:
    checkbox_types = {"checkbox"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            widget = field.widget
            input_type = getattr(widget, "input_type", "")
            if input_type in self.checkbox_types:
                widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(widget, forms.Select):
                widget.attrs.setdefault("class", "form-select")
            else:
                widget.attrs.setdefault("class", "form-control")
            if field.required:
                widget.attrs.setdefault("aria-required", "true")


class ProfileForm(StyledFormMixin, forms.ModelForm):
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)

    class Meta:
        model = Profile
        fields = ["title", "phone", "receives_notifications"]

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user")
        super().__init__(*args, **kwargs)
        self.fields["first_name"].initial = self.user.first_name
        self.fields["last_name"].initial = self.user.last_name

    def save(self, commit=True):
        profile = super().save(commit=False)
        self.user.first_name = self.cleaned_data["first_name"]
        self.user.last_name = self.cleaned_data["last_name"]
        if commit:
            self.user.save(update_fields=["first_name", "last_name"])
            profile.save()
        return profile


class OrganizationForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Organization
        fields = [
            "name",
            "plan",
            "status",
            "owner",
            "renewal_date",
            "billing_contact_email",
            "health_score",
            "health_state",
            "risk_notes",
        ]
        widgets = {
            "renewal_date": forms.DateInput(attrs={"type": "date"}),
            "risk_notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user")
        super().__init__(*args, **kwargs)
        self.fields["owner"].queryset = User.objects.filter(profile__role=Role.ACCOUNT_MANAGER)
        if is_account_manager(user):
            self.fields["owner"].initial = user
            self.fields["owner"].disabled = True


class ContactInviteForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Contact
        fields = ["name", "email", "phone", "title", "permission"]


class ContactForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Contact
        fields = ["name", "email", "phone", "title", "permission"]


class DealForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Deal
        fields = ["organization", "owner", "title", "stage", "value", "probability", "close_date", "notes"]
        widgets = {
            "close_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user")
        organization = kwargs.pop("organization", None)
        super().__init__(*args, **kwargs)
        self.fields["organization"].queryset = visible_organizations(user)
        self.fields["owner"].queryset = User.objects.filter(
            Q(profile__role=Role.ACCOUNT_MANAGER) | Q(profile__role=Role.PLATFORM_ADMIN)
        )
        if organization is not None:
            self.fields["organization"].initial = organization
            self.fields["organization"].disabled = True
        if is_account_manager(user):
            self.fields["owner"].initial = user
            self.fields["owner"].disabled = True

    def clean_probability(self):
        probability = self.cleaned_data["probability"]
        stage = self.cleaned_data.get("stage")
        if stage == "closed_won" and probability != 100:
            raise ValidationError("Closed-won deals must have 100% probability.")
        if stage == "closed_lost" and probability != 0:
            raise ValidationError("Closed-lost deals must have 0% probability.")
        return probability


class EscalationForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Escalation
        fields = [
            "organization",
            "title",
            "severity",
            "status",
            "assigned_agent",
            "customer_visible_summary",
            "internal_notes",
        ]
        widgets = {
            "customer_visible_summary": forms.Textarea(attrs={"rows": 4}),
            "internal_notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user")
        organization = kwargs.pop("organization", None)
        super().__init__(*args, **kwargs)
        self.fields["organization"].queryset = visible_organizations(user)
        self.fields["assigned_agent"].queryset = User.objects.filter(profile__role=Role.SUPPORT_AGENT)
        if organization is not None:
            self.fields["organization"].initial = organization
            self.fields["organization"].disabled = True
        if is_support_agent(user):
            self.fields["assigned_agent"].initial = user


class CustomerEscalationForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Escalation
        fields = ["title", "severity", "customer_visible_summary"]
        widgets = {"customer_visible_summary": forms.Textarea(attrs={"rows": 4})}


class EscalationCommentForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = EscalationComment
        fields = ["visibility", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user")
        super().__init__(*args, **kwargs)
        if getattr(user.profile, "role", None) == Role.CUSTOMER_CONTACT:
            self.fields["visibility"].initial = CommentVisibility.CUSTOMER
            self.fields["visibility"].disabled = True


class DocumentForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = CustomerDocument
        fields = ["organization", "title", "category", "visibility", "description", "file"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user")
        organization = kwargs.pop("organization", None)
        super().__init__(*args, **kwargs)
        self.fields["organization"].queryset = visible_organizations(user)
        if organization is not None:
            self.fields["organization"].initial = organization
            self.fields["organization"].disabled = True

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        if uploaded.size > 5 * 1024 * 1024:
            raise ValidationError("Documents must be 5 MB or smaller for local demo storage.")
        return uploaded


class APIKeyForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = APIKey
        fields = ["name", "scopes", "expires_at"]
        widgets = {"expires_at": forms.DateTimeInput(attrs={"type": "datetime-local"})}


class WebhookForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Webhook
        fields = ["name", "target_url", "events", "active"]
        help_texts = {"events": "Comma-separated event names, for example escalation.created,deal.updated."}

    def clean_target_url(self):
        url = self.cleaned_data["target_url"]
        if not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
            raise ValidationError("Use HTTPS for webhooks, except localhost URLs in local development.")
        return url


class UserAdminForm(StyledFormMixin, forms.Form):
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField()
    role = forms.ChoiceField(choices=Role.choices)
    organization = forms.ModelChoiceField(
        queryset=Organization.objects.all(), required=False, help_text="Required for customer contacts."
    )
    is_active = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        self.instance = kwargs.pop("instance")
        self.actor = kwargs.pop("actor")
        super().__init__(*args, **kwargs)
        if self.instance:
            self.fields["first_name"].initial = self.instance.first_name
            self.fields["last_name"].initial = self.instance.last_name
            self.fields["email"].initial = self.instance.email
            self.fields["role"].initial = self.instance.profile.role
            self.fields["organization"].initial = self.instance.profile.organization
            self.fields["is_active"].initial = self.instance.is_active
        if not is_platform_admin(self.actor):
            self.fields["role"].choices = [
                choice for choice in Role.choices if choice[0] != Role.PLATFORM_ADMIN
            ]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("role") == Role.CUSTOMER_CONTACT and not cleaned.get("organization"):
            raise ValidationError("Customer contacts must be assigned to an organization.")
        if self.instance == self.actor and cleaned.get("is_active") is False:
            raise ValidationError("You cannot disable your own account.")
        if (
            self.instance == self.actor
            and self.instance.profile.role == Role.PLATFORM_ADMIN
            and cleaned.get("role") != Role.PLATFORM_ADMIN
        ):
            raise ValidationError("You cannot remove your own platform admin role.")
        return cleaned

    def save(self):
        user = self.instance
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.email = self.cleaned_data["email"]
        user.username = self.cleaned_data["email"]
        user.is_active = self.cleaned_data["is_active"]
        user.save(update_fields=["first_name", "last_name", "email", "username", "is_active"])
        user.profile.role = self.cleaned_data["role"]
        user.profile.organization = self.cleaned_data["organization"]
        user.profile.save(update_fields=["role", "organization", "updated_at"])
        return user


class PlanForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Plan
        fields = ["name", "monthly_price", "seats_included", "support_tier", "is_active"]


class ImportUploadForm(StyledFormMixin, forms.Form):
    import_type = forms.ChoiceField(choices=(("organizations", "Organizations"), ("contacts", "Contacts")))
    csv_file = forms.FileField(help_text="Upload a UTF-8 CSV file with headers.")

    def clean_csv_file(self):
        uploaded = self.cleaned_data["csv_file"]
        if not uploaded.name.lower().endswith(".csv"):
            raise ValidationError("Import files must be CSV.")
        if uploaded.size > 1024 * 1024:
            raise ValidationError("Import files must be 1 MB or smaller.")
        return uploaded

    def rows(self):
        uploaded = self.cleaned_data["csv_file"]
        uploaded.seek(0)
        wrapper = TextIOWrapper(uploaded.file, encoding="utf-8-sig", newline="")
        return list(csv.DictReader(wrapper))


class InviteAcceptForm(StyledFormMixin, UserCreationForm):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("first_name", "last_name", "password1", "password2")
