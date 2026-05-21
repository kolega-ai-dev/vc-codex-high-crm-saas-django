import csv
from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .authz import (
    can_access_org,
    can_manage_deals,
    can_manage_escalation,
    can_manage_integrations,
    can_manage_org,
    can_upload_document,
    can_view_deals,
    get_managed_api_key_or_404,
    get_managed_webhook_or_404,
    get_visible_document_or_404,
    get_visible_escalation_or_404,
    get_visible_org_or_404,
    is_account_manager,
    is_customer_contact,
    is_platform_admin,
    is_support_agent,
    require_role,
    role_for,
    visible_documents,
    visible_escalations,
    visible_organizations,
)
from .forms import (
    APIKeyForm,
    ContactForm,
    ContactInviteForm,
    CustomerEscalationForm,
    DealForm,
    DocumentForm,
    EscalationCommentForm,
    EscalationForm,
    ImportUploadForm,
    InviteAcceptForm,
    OrganizationForm,
    PlanForm,
    ProfileForm,
    UserAdminForm,
    WebhookForm,
)
from .models import (
    APIKey,
    APIKeyStatus,
    AuditLog,
    CommentVisibility,
    Contact,
    CustomerDocument,
    Deal,
    DealStage,
    DocumentVisibility,
    Escalation,
    EscalationComment,
    EscalationStatus,
    HealthState,
    ImportBatch,
    Notification,
    Organization,
    OrganizationStatus,
    Plan,
    Role,
    Webhook,
    WebhookDelivery,
)
from .services import log_audit, mark_notification_read, notify_escalation_watchers, notify_user


User = get_user_model()


def landing(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(request, "crm/landing.html")


@login_required
def dashboard(request):
    role = role_for(request.user)
    if role == Role.CUSTOMER_CONTACT:
        return redirect("customer_portal")

    orgs = visible_organizations(request.user)
    open_statuses = [
        EscalationStatus.OPEN,
        EscalationStatus.WAITING_ON_CUSTOMER,
        EscalationStatus.WAITING_ON_INTERNAL,
    ]
    escalations = visible_escalations(request.user).filter(status__in=open_statuses)

    context = {
        "organizations": orgs[:8],
        "open_escalations": escalations[:8],
        "recent_activity": AuditLog.objects.filter(
            Q(organization__in=orgs) | Q(actor=request.user)
        ).select_related("actor", "organization")[:8],
        "renewal_risk": orgs.filter(
            Q(renewal_date__lte=timezone.localdate() + timezone.timedelta(days=60))
            | Q(health_state__in=[HealthState.WATCH, HealthState.CRITICAL])
        )[:8],
        "role": role,
    }

    if is_platform_admin(request.user):
        context.update(
            {
                "organization_count": Organization.objects.count(),
                "user_count": User.objects.count(),
                "plan_count": Plan.objects.count(),
                "audit_count": AuditLog.objects.count(),
            }
        )
    elif is_account_manager(request.user):
        context.update(
            {
                "pipeline_value": Deal.objects.filter(organization__in=orgs)
                .exclude(stage__in=[DealStage.CLOSED_LOST])
                .aggregate(total=Sum("value"))["total"]
                or Decimal("0"),
                "owned_count": orgs.count(),
            }
        )
    elif is_support_agent(request.user):
        context.update(
            {
                "critical_count": escalations.filter(severity="critical").count(),
                "assigned_count": escalations.count(),
            }
        )

    return render(request, "crm/dashboard.html", context)


@login_required
def customer_portal(request):
    require_role(request.user, Role.CUSTOMER_CONTACT)
    organization = request.user.profile.organization
    if organization is None:
        raise PermissionDenied("Your account is not linked to an organization.")
    escalations = visible_escalations(request.user)
    docs = visible_documents(request.user)
    contacts = organization.contacts.all()
    return render(
        request,
        "crm/customer_portal.html",
        {
            "organization": organization,
            "escalations": escalations[:8],
            "documents": docs[:8],
            "contacts": contacts,
        },
    )


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user.profile, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile updated.")
        return redirect("profile")
    return render(request, "crm/profile.html", {"form": form})


@login_required
def notification_list(request):
    return render(
        request,
        "crm/notifications.html",
        {"notifications": Notification.objects.filter(user=request.user)[:50]},
    )


@login_required
@require_POST
def notification_read(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    mark_notification_read(notification)
    return redirect(notification.url or "notifications")


@login_required
def organization_list(request):
    qs = visible_organizations(request.user)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(billing_contact_email__icontains=q))
    if request.GET.get("status"):
        qs = qs.filter(status=request.GET["status"])
    if request.GET.get("plan"):
        qs = qs.filter(plan_id=request.GET["plan"])
    if request.GET.get("owner") and is_platform_admin(request.user):
        qs = qs.filter(owner_id=request.GET["owner"])
    return render(
        request,
        "crm/organization_list.html",
        {
            "organizations": qs.select_related("plan", "owner")[:100],
            "plans": Plan.objects.filter(is_active=True),
            "owners": User.objects.filter(profile__role=Role.ACCOUNT_MANAGER),
            "statuses": OrganizationStatus.choices,
            "filters": request.GET,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def organization_create(request):
    require_role(request.user, Role.PLATFORM_ADMIN, Role.ACCOUNT_MANAGER)
    form = OrganizationForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        org = form.save(commit=False)
        if is_account_manager(request.user):
            org.owner = request.user
        org.save()
        log_audit(
            request=request,
            organization=org,
            action="organization.created",
            obj=org,
            summary=f"Created organization {org.name}",
        )
        messages.success(request, "Organization created.")
        return redirect(org)
    return render(request, "crm/form_page.html", {"form": form, "title": "New organization"})


@login_required
def organization_detail(request, pk):
    organization = get_visible_org_or_404(request.user, pk)
    customer_mode = is_customer_contact(request.user)
    contacts = organization.contacts.select_related("user")
    deals = organization.deals.select_related("owner") if can_view_deals(request.user, organization) else []
    escalations = visible_escalations(request.user).filter(organization=organization)[:12]
    documents = visible_documents(request.user).filter(organization=organization)[:12]
    activity = (
        AuditLog.objects.filter(organization=organization).select_related("actor")
        if not customer_mode
        else AuditLog.objects.none()
    )
    return render(
        request,
        "crm/organization_detail.html",
        {
            "organization": organization,
            "contacts": contacts,
            "deals": deals,
            "escalations": escalations,
            "documents": documents,
            "activity": activity[:12],
            "api_keys": organization.api_keys.all() if can_manage_integrations(request.user, organization) else [],
            "webhooks": organization.webhooks.all() if can_manage_integrations(request.user, organization) else [],
            "customer_mode": customer_mode,
            "can_manage": can_manage_org(request.user, organization),
            "can_integrations": can_manage_integrations(request.user, organization),
            "can_upload": can_upload_document(request.user, organization),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def organization_edit(request, pk):
    organization = get_visible_org_or_404(request.user, pk)
    if not can_manage_org(request.user, organization):
        raise PermissionDenied("You cannot edit this organization.")
    form = OrganizationForm(request.POST or None, instance=organization, user=request.user)
    if request.method == "POST" and form.is_valid():
        org = form.save()
        log_audit(
            request=request,
            organization=org,
            action="organization.updated",
            obj=org,
            summary=f"Updated organization {org.name}",
        )
        messages.success(request, "Organization updated.")
        return redirect(org)
    return render(request, "crm/form_page.html", {"form": form, "title": f"Edit {organization.name}"})


@login_required
@require_POST
def organization_delete(request, pk):
    organization = get_visible_org_or_404(request.user, pk)
    if not is_platform_admin(request.user):
        raise PermissionDenied("Only platform admins can delete organizations.")
    name = organization.name
    organization.delete()
    log_audit(
        request=request,
        action="organization.deleted",
        obj=None,
        summary=f"Deleted organization {name}",
        metadata={"organization": name},
    )
    messages.success(request, f"{name} was deleted.")
    return redirect("organization_list")


@login_required
@require_http_methods(["GET", "POST"])
def contact_invite(request, org_pk):
    organization = get_visible_org_or_404(request.user, org_pk)
    if not can_manage_org(request.user, organization):
        raise PermissionDenied("You cannot invite contacts for this organization.")
    form = ContactInviteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        contact = form.save(commit=False)
        contact.organization = organization
        contact.invited_by = request.user
        contact.save()
        token = contact.issue_invite()
        invite_url = request.build_absolute_uri(reverse("accept_invite", args=[token]))
        log_audit(
            request=request,
            organization=organization,
            action="contact.invited",
            obj=contact,
            summary=f"Invited {contact.email}",
        )
        messages.success(request, f"Invite created. Local invite link: {invite_url}")
        return redirect(organization)
    return render(
        request,
        "crm/form_page.html",
        {"form": form, "title": f"Invite contact for {organization.name}", "back_url": organization.get_absolute_url()},
    )


@require_http_methods(["GET", "POST"])
def accept_invite(request, token):
    contact = get_object_or_404(Contact.objects.select_related("organization"), invite_token=token)
    if contact.invite_accepted_at:
        messages.info(request, "This invite has already been accepted.")
        return redirect("login")
    form = InviteAcceptForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if User.objects.filter(email__iexact=contact.email).exists():
            form.add_error(None, "A user with this email already exists. Use password reset instead.")
        else:
            user = form.save(commit=False)
            user.username = contact.email
            user.email = contact.email
            user.is_active = True
            user.save()
            user.profile.role = Role.CUSTOMER_CONTACT
            user.profile.organization = contact.organization
            user.profile.title = contact.title
            user.profile.phone = contact.phone
            user.profile.save()
            contact.user = user
            contact.invite_accepted_at = timezone.now()
            contact.invite_token = ""
            contact.save(update_fields=["user", "invite_accepted_at", "invite_token", "updated_at"])
            log_audit(
                actor=user,
                organization=contact.organization,
                action="contact.invite_accepted",
                obj=contact,
                summary=f"{contact.email} accepted invite",
            )
            login(request, user)
            messages.success(request, "Welcome. Your customer portal is ready.")
            return redirect("customer_portal")
    return render(request, "crm/accept_invite.html", {"form": form, "contact": contact})


@login_required
@require_http_methods(["GET", "POST"])
def contact_edit(request, pk):
    contact = get_object_or_404(Contact.objects.select_related("organization"), pk=pk)
    if not can_manage_org(request.user, contact.organization):
        raise PermissionDenied("You cannot edit this contact.")
    form = ContactForm(request.POST or None, instance=contact)
    if request.method == "POST" and form.is_valid():
        form.save()
        log_audit(
            request=request,
            organization=contact.organization,
            action="contact.updated",
            obj=contact,
            summary=f"Updated contact {contact.email}",
        )
        messages.success(request, "Contact updated.")
        return redirect(contact.organization)
    return render(request, "crm/form_page.html", {"form": form, "title": f"Edit {contact.name}"})


@login_required
@require_http_methods(["GET", "POST"])
def deal_create(request, org_pk=None):
    organization = get_visible_org_or_404(request.user, org_pk) if org_pk else None
    if organization is not None and not can_manage_deals(request.user, organization):
        raise PermissionDenied("You cannot create deals for this organization.")
    require_role(request.user, Role.PLATFORM_ADMIN, Role.ACCOUNT_MANAGER)
    form = DealForm(request.POST or None, user=request.user, organization=organization)
    if request.method == "POST" and form.is_valid():
        deal = form.save(commit=False)
        if organization is not None:
            deal.organization = organization
        if is_account_manager(request.user):
            deal.owner = request.user
        if not can_manage_deals(request.user, deal.organization):
            raise PermissionDenied("You cannot create deals for this organization.")
        deal.save()
        log_audit(
            request=request,
            organization=deal.organization,
            action="deal.created",
            obj=deal,
            summary=f"Created deal {deal.title}",
            metadata={"value": str(deal.value), "stage": deal.stage},
        )
        messages.success(request, "Deal created.")
        return redirect(deal.organization)
    return render(request, "crm/form_page.html", {"form": form, "title": "New deal"})


@login_required
@require_http_methods(["GET", "POST"])
def deal_edit(request, pk):
    deal = get_object_or_404(Deal.objects.select_related("organization", "owner"), pk=pk)
    if not can_manage_deals(request.user, deal.organization):
        raise PermissionDenied("You cannot edit this deal.")
    form = DealForm(request.POST or None, instance=deal, user=request.user, organization=deal.organization)
    if request.method == "POST" and form.is_valid():
        deal = form.save()
        log_audit(
            request=request,
            organization=deal.organization,
            action="deal.updated",
            obj=deal,
            summary=f"Updated deal {deal.title}",
            metadata={"value": str(deal.value), "stage": deal.stage},
        )
        messages.success(request, "Deal updated.")
        return redirect(deal.organization)
    return render(request, "crm/form_page.html", {"form": form, "title": f"Edit {deal.title}"})


@login_required
@require_POST
def deal_transition(request, pk):
    deal = get_object_or_404(Deal.objects.select_related("organization"), pk=pk)
    if not can_manage_deals(request.user, deal.organization):
        raise PermissionDenied("You cannot change this deal.")
    new_stage = request.POST.get("stage")
    old_stage = deal.stage
    try:
        deal.transition_to(new_stage)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        log_audit(
            request=request,
            organization=deal.organization,
            action="deal.stage_changed",
            obj=deal,
            summary=f"Moved {deal.title} from {old_stage} to {new_stage}",
        )
        messages.success(request, "Deal stage updated.")
    return redirect(deal.organization)


@login_required
def escalation_queue(request):
    qs = visible_escalations(request.user)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(customer_visible_summary__icontains=q))
    if request.GET.get("status"):
        qs = qs.filter(status=request.GET["status"])
    if request.GET.get("severity"):
        qs = qs.filter(severity=request.GET["severity"])
    if request.GET.get("organization"):
        qs = qs.filter(organization_id=request.GET["organization"])
    return render(
        request,
        "crm/escalation_queue.html",
        {
            "escalations": qs[:100],
            "statuses": EscalationStatus.choices,
            "severities": Escalation._meta.get_field("severity").choices,
            "organizations": visible_organizations(request.user),
            "filters": request.GET,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def escalation_create(request, org_pk=None):
    organization = get_visible_org_or_404(request.user, org_pk) if org_pk else None
    if is_customer_contact(request.user):
        organization = request.user.profile.organization
        if organization is None:
            raise PermissionDenied("Your account is not linked to an organization.")
        form = CustomerEscalationForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            assigned = (
                User.objects.filter(profile__role=Role.SUPPORT_AGENT, assigned_escalations__organization=organization)
                .annotate(open_count=Count("assigned_escalations"))
                .order_by("open_count", "id")
                .first()
                or User.objects.filter(profile__role=Role.SUPPORT_AGENT).first()
            )
            if assigned is None:
                form.add_error(None, "No support agent is available for this demo environment.")
            else:
                escalation = form.save(commit=False)
                escalation.organization = organization
                escalation.assigned_agent = assigned
                escalation.created_by = request.user
                escalation.opened_by_contact = Contact.objects.filter(
                    organization=organization, user=request.user
                ).first()
                escalation.save()
                EscalationComment.objects.create(
                    escalation=escalation,
                    author=request.user,
                    visibility=CommentVisibility.CUSTOMER,
                    body=escalation.customer_visible_summary,
                )
                log_audit(
                    request=request,
                    organization=organization,
                    action="escalation.created",
                    obj=escalation,
                    summary=f"Customer opened escalation {escalation.title}",
                )
                notify_escalation_watchers(escalation, "New customer request", escalation.title)
                messages.success(request, "Request opened.")
                return redirect("escalation_detail", escalation.pk)
        return render(request, "crm/form_page.html", {"form": form, "title": "Open support request"})

    require_role(request.user, Role.PLATFORM_ADMIN, Role.SUPPORT_AGENT, Role.ACCOUNT_MANAGER)
    form = EscalationForm(request.POST or None, user=request.user, organization=organization)
    if request.method == "POST" and form.is_valid():
        escalation = form.save(commit=False)
        if organization is not None:
            escalation.organization = organization
        if not can_access_org(request.user, escalation.organization):
            raise PermissionDenied("You cannot create escalations for this organization.")
        escalation.created_by = request.user
        escalation.save()
        log_audit(
            request=request,
            organization=escalation.organization,
            action="escalation.created",
            obj=escalation,
            summary=f"Opened escalation {escalation.title}",
        )
        notify_escalation_watchers(escalation, "Escalation opened", escalation.title)
        messages.success(request, "Escalation opened.")
        return redirect("escalation_detail", escalation.pk)
    return render(request, "crm/form_page.html", {"form": form, "title": "Open escalation"})


@login_required
@require_http_methods(["GET", "POST"])
def escalation_detail(request, pk):
    escalation = get_visible_escalation_or_404(request.user, pk)
    comment_form = EscalationCommentForm(request.POST or None, user=request.user)
    if request.method == "POST" and comment_form.is_valid():
        comment = comment_form.save(commit=False)
        comment.escalation = escalation
        comment.author = request.user
        if is_customer_contact(request.user):
            comment.visibility = CommentVisibility.CUSTOMER
            if escalation.status == EscalationStatus.WAITING_ON_CUSTOMER:
                escalation.status = EscalationStatus.OPEN
                escalation.save(update_fields=["status", "updated_at"])
        elif not can_manage_escalation(request.user, escalation) and not is_account_manager(request.user):
            raise PermissionDenied("You cannot comment on this escalation.")
        comment.save()
        log_audit(
            request=request,
            organization=escalation.organization,
            action="escalation.comment_added",
            obj=escalation,
            summary=f"Added {comment.visibility} comment to {escalation.title}",
        )
        notify_escalation_watchers(escalation, "Escalation updated", escalation.title)
        messages.success(request, "Comment added.")
        return redirect("escalation_detail", escalation.pk)

    comments = escalation.comments.select_related("author")
    if is_customer_contact(request.user):
        comments = comments.filter(visibility=CommentVisibility.CUSTOMER)
    return render(
        request,
        "crm/escalation_detail.html",
        {
            "escalation": escalation,
            "comments": comments,
            "comment_form": comment_form,
            "allowed_statuses": [
                choice for choice, _ in EscalationStatus.choices if escalation.can_transition_to(choice)
            ],
            "can_manage": can_manage_escalation(request.user, escalation),
            "customer_mode": is_customer_contact(request.user),
        },
    )


@login_required
@require_POST
def escalation_transition(request, pk):
    escalation = get_visible_escalation_or_404(request.user, pk)
    if not can_manage_escalation(request.user, escalation):
        raise PermissionDenied("You cannot transition this escalation.")
    status = request.POST.get("status")
    old_status = escalation.status
    try:
        escalation.transition_to(status)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        log_audit(
            request=request,
            organization=escalation.organization,
            action="escalation.status_changed",
            obj=escalation,
            summary=f"Moved {escalation.title} from {old_status} to {status}",
        )
        notify_escalation_watchers(escalation, "Escalation status changed", escalation.title)
        messages.success(request, "Escalation status updated.")
    return redirect("escalation_detail", escalation.pk)


@login_required
def document_list(request):
    qs = visible_documents(request.user)
    if request.GET.get("organization"):
        qs = qs.filter(organization_id=request.GET["organization"])
    if request.GET.get("category"):
        qs = qs.filter(category=request.GET["category"])
    if request.GET.get("visibility") and not is_customer_contact(request.user):
        qs = qs.filter(visibility=request.GET["visibility"])
    return render(
        request,
        "crm/document_list.html",
        {
            "documents": qs[:100],
            "organizations": visible_organizations(request.user),
            "categories": CustomerDocument._meta.get_field("category").choices,
            "visibilities": CustomerDocument._meta.get_field("visibility").choices,
            "filters": request.GET,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def document_upload(request, org_pk=None):
    organization = get_visible_org_or_404(request.user, org_pk) if org_pk else None
    if organization is not None and not can_upload_document(request.user, organization):
        raise PermissionDenied("You cannot upload documents for this organization.")
    form = DocumentForm(request.POST or None, request.FILES or None, user=request.user, organization=organization)
    if request.method == "POST" and form.is_valid():
        document = form.save(commit=False)
        if organization is not None:
            document.organization = organization
        if not can_upload_document(request.user, document.organization):
            raise PermissionDenied("You cannot upload documents for this organization.")
        uploaded = request.FILES["file"]
        document.uploaded_by = request.user
        document.original_filename = uploaded.name
        document.content_type = uploaded.content_type or "application/octet-stream"
        document.size = uploaded.size
        document.save()
        log_audit(
            request=request,
            organization=document.organization,
            action="document.uploaded",
            obj=document,
            summary=f"Uploaded {document.title}",
            metadata={"visibility": document.visibility, "category": document.category},
        )
        messages.success(request, "Document uploaded.")
        return redirect(document.organization)
    return render(request, "crm/form_page.html", {"form": form, "title": "Upload document"})


@login_required
def document_download(request, pk):
    document = get_visible_document_or_404(request.user, pk)
    log_audit(
        request=request,
        organization=document.organization,
        action="document.downloaded",
        obj=document,
        summary=f"Downloaded {document.title}",
    )
    try:
        return FileResponse(
            document.file.open("rb"),
            as_attachment=True,
            filename=document.original_filename,
            content_type=document.content_type or "application/octet-stream",
        )
    except FileNotFoundError as exc:
        raise Http404("Document file is missing from local storage.") from exc


@login_required
@require_http_methods(["GET", "POST"])
def api_key_create(request, org_pk):
    organization = get_visible_org_or_404(request.user, org_pk)
    if not can_manage_integrations(request.user, organization):
        raise PermissionDenied("You cannot manage integrations for this organization.")
    form = APIKeyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        key, secret = APIKey.issue(
            organization=organization,
            name=form.cleaned_data["name"],
            created_by=request.user,
            scopes=form.cleaned_data["scopes"],
        )
        key.expires_at = form.cleaned_data["expires_at"]
        key.save(update_fields=["expires_at"])
        log_audit(
            request=request,
            organization=organization,
            action="api_key.created",
            obj=key,
            summary=f"Created API key {key.name}",
        )
        messages.success(request, f"API key created. Copy once for demo use: {secret}")
        return redirect(organization)
    return render(request, "crm/form_page.html", {"form": form, "title": f"Create API key for {organization.name}"})


@login_required
@require_POST
def api_key_rotate(request, pk):
    key = get_managed_api_key_or_404(request.user, pk)
    secret = key.rotate()
    log_audit(
        request=request,
        organization=key.organization,
        action="api_key.rotated",
        obj=key,
        summary=f"Rotated API key {key.name}",
    )
    messages.success(request, f"API key rotated. Copy once for demo use: {secret}")
    return redirect(key.organization)


@login_required
@require_POST
def api_key_revoke(request, pk):
    key = get_managed_api_key_or_404(request.user, pk)
    key.revoke()
    log_audit(
        request=request,
        organization=key.organization,
        action="api_key.revoked",
        obj=key,
        summary=f"Revoked API key {key.name}",
    )
    messages.success(request, "API key revoked.")
    return redirect(key.organization)


@login_required
@require_http_methods(["GET", "POST"])
def webhook_create(request, org_pk):
    organization = get_visible_org_or_404(request.user, org_pk)
    if not can_manage_integrations(request.user, organization):
        raise PermissionDenied("You cannot manage webhooks for this organization.")
    form = WebhookForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        webhook, secret = Webhook.create_with_secret(
            organization=organization,
            name=form.cleaned_data["name"],
            target_url=form.cleaned_data["target_url"],
            events=form.cleaned_data["events"],
            created_by=request.user,
        )
        webhook.active = form.cleaned_data["active"]
        webhook.save(update_fields=["active"])
        log_audit(
            request=request,
            organization=organization,
            action="webhook.created",
            obj=webhook,
            summary=f"Created webhook {webhook.name}",
        )
        messages.success(request, f"Webhook created. Demo signing secret: {secret}")
        return redirect(organization)
    return render(request, "crm/form_page.html", {"form": form, "title": f"Create webhook for {organization.name}"})


@login_required
@require_POST
def webhook_test(request, pk):
    webhook = get_managed_webhook_or_404(request.user, pk)
    event_type = request.POST.get("event_type") or webhook.events.split(",")[0].strip()
    result = "success" if webhook.active else "skipped"
    response = "Mock delivery accepted with HTTP 202" if webhook.active else "Webhook is inactive"
    delivery = WebhookDelivery.objects.create(
        webhook=webhook,
        event_type=event_type,
        request_url=webhook.target_url,
        result=result,
        response_summary=response,
    )
    log_audit(
        request=request,
        organization=webhook.organization,
        action="webhook.tested",
        obj=delivery,
        summary=f"Tested webhook {webhook.name}",
        metadata={"event_type": event_type, "result": result},
    )
    messages.success(request, f"Webhook test recorded: {response}")
    return redirect(webhook.organization)


@login_required
def reports(request):
    require_role(request.user, Role.PLATFORM_ADMIN, Role.ACCOUNT_MANAGER, Role.SUPPORT_AGENT)
    orgs = visible_organizations(request.user)
    renewal_risk = orgs.filter(
        Q(renewal_date__lte=timezone.localdate() + timezone.timedelta(days=60))
        | Q(health_state__in=[HealthState.WATCH, HealthState.CRITICAL])
    )
    health = orgs.order_by("health_score")[:50]
    escalations = visible_escalations(request.user).exclude(status__in=[EscalationStatus.CLOSED])[:50]
    return render(
        request,
        "crm/reports.html",
        {
            "renewal_risk": renewal_risk[:50],
            "health": health,
            "escalations": escalations,
        },
    )


@login_required
def report_export(request, report_type):
    require_role(request.user, Role.PLATFORM_ADMIN, Role.ACCOUNT_MANAGER, Role.SUPPORT_AGENT)
    orgs = visible_organizations(request.user)
    output = StringIO()
    writer = csv.writer(output)
    filename = f"{report_type}-{timezone.localdate()}.csv"

    if report_type == "renewals":
        if is_support_agent(request.user):
            raise PermissionDenied("Support agents cannot export renewal risk.")
        writer.writerow(["organization", "plan", "owner", "renewal_date", "health_state", "health_score", "risk_notes"])
        for org in orgs.select_related("plan", "owner"):
            writer.writerow(
                [
                    org.name,
                    org.plan.name,
                    org.owner.email,
                    org.renewal_date,
                    org.health_state,
                    org.health_score,
                    org.risk_notes,
                ]
            )
    elif report_type == "health":
        writer.writerow(["organization", "plan", "status", "health_state", "health_score", "days_to_renewal"])
        for org in orgs.select_related("plan"):
            writer.writerow([org.name, org.plan.name, org.status, org.health_state, org.health_score, org.days_to_renewal])
    elif report_type == "escalations":
        writer.writerow(["organization", "title", "severity", "status", "assigned_agent", "created_at"])
        for esc in visible_escalations(request.user).select_related("organization", "assigned_agent"):
            writer.writerow([esc.organization.name, esc.title, esc.severity, esc.status, esc.assigned_agent.email, esc.created_at])
    else:
        raise Http404("Unknown report.")

    log_audit(
        request=request,
        action="report.exported",
        obj=None,
        summary=f"Exported {report_type} report",
        metadata={"report_type": report_type},
    )
    response = HttpResponse(output.getvalue(), content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_http_methods(["GET", "POST"])
def imports(request):
    require_role(request.user, Role.PLATFORM_ADMIN, Role.ACCOUNT_MANAGER)
    form = ImportUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        rows = form.rows()
        import_type = form.cleaned_data["import_type"]
        errors = []
        imported = 0
        if import_type == "contacts":
            for index, row in enumerate(rows, start=2):
                try:
                    org = get_object_or_404(visible_organizations(request.user), name=row.get("organization", "").strip())
                    Contact.objects.update_or_create(
                        organization=org,
                        email=row.get("email", "").strip().lower(),
                        defaults={
                            "name": row.get("name", "").strip(),
                            "phone": row.get("phone", "").strip(),
                            "title": row.get("title", "").strip(),
                            "permission": row.get("permission", "standard").strip() or "standard",
                            "invited_by": request.user,
                        },
                    )
                    imported += 1
                except Exception as exc:  # noqa: BLE001 - captured into user-facing import summary
                    errors.append(f"Row {index}: {exc}")
        else:
            for index, row in enumerate(rows, start=2):
                try:
                    plan = Plan.objects.get(name=row.get("plan", "").strip())
                    owner = request.user
                    if is_platform_admin(request.user) and row.get("owner_email"):
                        owner = User.objects.get(email__iexact=row["owner_email"].strip())
                    Organization.objects.update_or_create(
                        name=row.get("name", "").strip(),
                        defaults={
                            "plan": plan,
                            "status": row.get("status", OrganizationStatus.ACTIVE).strip() or OrganizationStatus.ACTIVE,
                            "owner": owner,
                            "renewal_date": date.fromisoformat(row.get("renewal_date", "")),
                            "billing_contact_email": row.get("billing_contact_email", "").strip(),
                            "health_score": int(row.get("health_score", "70")),
                            "health_state": row.get("health_state", HealthState.HEALTHY).strip() or HealthState.HEALTHY,
                            "risk_notes": row.get("risk_notes", "").strip(),
                        },
                    )
                    imported += 1
                except Exception as exc:  # noqa: BLE001 - captured into user-facing import summary
                    errors.append(f"Row {index}: {exc}")
        batch = ImportBatch.objects.create(
            uploaded_by=request.user,
            import_type=import_type,
            filename=form.cleaned_data["csv_file"].name,
            total_rows=len(rows),
            error_rows=len(errors),
            summary="\n".join(errors[:20]) or f"Imported {imported} rows.",
        )
        log_audit(
            request=request,
            action="import.completed",
            obj=batch,
            summary=f"Imported {imported} {import_type} rows with {len(errors)} errors",
        )
        if errors:
            messages.warning(request, f"Imported {imported} rows with {len(errors)} errors. See batch summary.")
        else:
            messages.success(request, f"Imported {imported} rows.")
        return redirect("imports")
    return render(
        request,
        "crm/imports.html",
        {"form": form, "batches": ImportBatch.objects.select_related("uploaded_by")[:20]},
    )


@login_required
def admin_users(request):
    require_role(request.user, Role.PLATFORM_ADMIN)
    users = User.objects.select_related("profile", "profile__organization").order_by("email")
    return render(request, "crm/admin_users.html", {"users": users})


@login_required
@require_http_methods(["GET", "POST"])
def admin_user_edit(request, pk):
    require_role(request.user, Role.PLATFORM_ADMIN)
    user = get_object_or_404(User.objects.select_related("profile"), pk=pk)
    form = UserAdminForm(request.POST or None, instance=user, actor=request.user)
    if request.method == "POST" and form.is_valid():
        before_role = user.profile.role
        saved = form.save()
        log_audit(
            request=request,
            organization=saved.profile.organization,
            action="user.updated",
            obj=saved,
            summary=f"Updated user {saved.email}",
            metadata={"before_role": before_role, "after_role": saved.profile.role, "active": saved.is_active},
        )
        messages.success(request, "User updated.")
        return redirect("admin_users")
    return render(request, "crm/form_page.html", {"form": form, "title": f"Edit {user.email}"})


@login_required
@require_http_methods(["GET", "POST"])
def admin_plans(request):
    require_role(request.user, Role.PLATFORM_ADMIN)
    form = PlanForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        plan = form.save()
        log_audit(
            request=request,
            action="plan.saved",
            obj=plan,
            summary=f"Saved plan {plan.name}",
        )
        messages.success(request, "Plan saved.")
        return redirect("admin_plans")
    return render(request, "crm/admin_plans.html", {"form": form, "plans": Plan.objects.all()})


@login_required
def audit_log(request):
    require_role(request.user, Role.PLATFORM_ADMIN)
    qs = AuditLog.objects.select_related("actor", "organization")
    if request.GET.get("action"):
        qs = qs.filter(action__icontains=request.GET["action"])
    if request.GET.get("organization"):
        qs = qs.filter(organization_id=request.GET["organization"])
    return render(
        request,
        "crm/audit_log.html",
        {"logs": qs[:200], "organizations": Organization.objects.all(), "filters": request.GET},
    )


def _api_key_from_request(request):
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    secret = header.removeprefix("Bearer ").strip()
    if len(secret) < 12:
        return None
    key = APIKey.objects.filter(prefix=secret[:10], status=APIKeyStatus.ACTIVE).select_related("organization").first()
    if key and APIKey.hash_secret(secret) == key.secret_hash and key.expires_at > timezone.now():
        key.last_used_at = timezone.now()
        key.save(update_fields=["last_used_at"])
        return key
    return None


def organization_summary_api(request, pk):
    key = _api_key_from_request(request)
    if key:
        if key.organization_id != pk:
            return JsonResponse({"detail": "API key is not scoped to this organization."}, status=403)
        organization = key.organization
    elif request.user.is_authenticated:
        organization = get_visible_org_or_404(request.user, pk)
    else:
        return JsonResponse({"detail": "Authentication required."}, status=401)
    open_escalations = organization.escalations.exclude(
        status__in=[EscalationStatus.RESOLVED, EscalationStatus.CLOSED]
    ).count()
    return JsonResponse(
        {
            "id": organization.id,
            "name": organization.name,
            "plan": organization.plan.name,
            "status": organization.status,
            "health_state": organization.health_state,
            "health_score": organization.health_score,
            "renewal_date": organization.renewal_date.isoformat(),
            "open_escalations": open_escalations,
        }
    )
