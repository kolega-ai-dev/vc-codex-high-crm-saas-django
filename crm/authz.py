from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404

from .models import (
    APIKey,
    CustomerDocument,
    DocumentVisibility,
    Escalation,
    Organization,
    Role,
    Webhook,
)


def role_for(user) -> str | None:
    if not user.is_authenticated:
        return None
    return getattr(getattr(user, "profile", None), "role", None)


def is_platform_admin(user) -> bool:
    return role_for(user) == Role.PLATFORM_ADMIN


def is_account_manager(user) -> bool:
    return role_for(user) == Role.ACCOUNT_MANAGER


def is_support_agent(user) -> bool:
    return role_for(user) == Role.SUPPORT_AGENT


def is_customer_contact(user) -> bool:
    return role_for(user) == Role.CUSTOMER_CONTACT


def require_role(user, *roles) -> None:
    if role_for(user) not in roles:
        raise PermissionDenied("You do not have permission to access this workspace.")


def visible_organizations(user):
    qs = Organization.objects.select_related("plan", "owner")
    if is_platform_admin(user):
        return qs
    if is_account_manager(user):
        return qs.filter(owner=user)
    if is_support_agent(user):
        return qs.filter(escalations__assigned_agent=user).distinct()
    if is_customer_contact(user):
        organization = getattr(user.profile, "organization", None)
        return qs.filter(pk=getattr(organization, "pk", None))
    return qs.none()


def can_access_org(user, organization: Organization) -> bool:
    if not user.is_authenticated:
        return False
    if is_platform_admin(user):
        return True
    if is_account_manager(user):
        return organization.owner_id == user.id
    if is_support_agent(user):
        return organization.escalations.filter(assigned_agent=user).exists()
    if is_customer_contact(user):
        return getattr(user.profile, "organization_id", None) == organization.id
    return False


def can_manage_org(user, organization: Organization) -> bool:
    return is_platform_admin(user) or (is_account_manager(user) and organization.owner_id == user.id)


def can_manage_billing(user) -> bool:
    return is_platform_admin(user)


def can_view_deals(user, organization: Organization) -> bool:
    return is_platform_admin(user) or (is_account_manager(user) and organization.owner_id == user.id)


def can_manage_deals(user, organization: Organization) -> bool:
    return can_view_deals(user, organization)


def can_view_escalation(user, escalation: Escalation) -> bool:
    if is_platform_admin(user):
        return True
    if is_account_manager(user):
        return escalation.organization.owner_id == user.id
    if is_support_agent(user):
        return escalation.assigned_agent_id == user.id
    if is_customer_contact(user):
        return getattr(user.profile, "organization_id", None) == escalation.organization_id
    return False


def can_manage_escalation(user, escalation: Escalation) -> bool:
    return is_platform_admin(user) or (
        is_support_agent(user) and escalation.assigned_agent_id == user.id
    )


def visible_escalations(user):
    qs = Escalation.objects.select_related("organization", "assigned_agent", "opened_by_contact")
    if is_platform_admin(user):
        return qs
    if is_account_manager(user):
        return qs.filter(organization__owner=user)
    if is_support_agent(user):
        return qs.filter(assigned_agent=user)
    if is_customer_contact(user):
        return qs.filter(organization_id=getattr(user.profile, "organization_id", None))
    return qs.none()


def can_upload_document(user, organization: Organization) -> bool:
    return can_manage_org(user, organization) or (
        is_support_agent(user) and can_access_org(user, organization)
    )


def can_view_document(user, document: CustomerDocument) -> bool:
    if is_platform_admin(user):
        return True
    if is_account_manager(user):
        return document.organization.owner_id == user.id
    if is_support_agent(user):
        return can_access_org(user, document.organization)
    if is_customer_contact(user):
        return (
            getattr(user.profile, "organization_id", None) == document.organization_id
            and document.visibility == DocumentVisibility.CUSTOMER
        )
    return False


def visible_documents(user):
    qs = CustomerDocument.objects.select_related("organization", "uploaded_by")
    if is_platform_admin(user):
        return qs
    if is_account_manager(user):
        return qs.filter(organization__owner=user)
    if is_support_agent(user):
        return qs.filter(organization__escalations__assigned_agent=user).distinct()
    if is_customer_contact(user):
        return qs.filter(
            organization_id=getattr(user.profile, "organization_id", None),
            visibility=DocumentVisibility.CUSTOMER,
        )
    return qs.none()


def can_manage_integrations(user, organization: Organization) -> bool:
    return is_platform_admin(user) or (is_account_manager(user) and organization.owner_id == user.id)


def get_visible_org_or_404(user, pk) -> Organization:
    return get_object_or_404(visible_organizations(user), pk=pk)


def get_visible_escalation_or_404(user, pk) -> Escalation:
    return get_object_or_404(visible_escalations(user), pk=pk)


def get_visible_document_or_404(user, pk) -> CustomerDocument:
    doc = get_object_or_404(CustomerDocument.objects.select_related("organization", "uploaded_by"), pk=pk)
    if not can_view_document(user, doc):
        raise PermissionDenied("You do not have permission to access this document.")
    return doc


def get_managed_api_key_or_404(user, pk) -> APIKey:
    key = get_object_or_404(APIKey.objects.select_related("organization"), pk=pk)
    if not can_manage_integrations(user, key.organization):
        raise PermissionDenied("You do not have permission to manage this API key.")
    return key


def get_managed_webhook_or_404(user, pk) -> Webhook:
    webhook = get_object_or_404(Webhook.objects.select_related("organization"), pk=pk)
    if not can_manage_integrations(user, webhook.organization):
        raise PermissionDenied("You do not have permission to manage this webhook.")
    return webhook


def staff_user_filter():
    return Q(profile__role=Role.PLATFORM_ADMIN) | Q(profile__role=Role.ACCOUNT_MANAGER) | Q(
        profile__role=Role.SUPPORT_AGENT
    )
