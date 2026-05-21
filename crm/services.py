from django.urls import reverse
from django.utils import timezone

from .models import AuditLog, Notification


def client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def log_audit(
    *,
    request=None,
    actor=None,
    organization=None,
    action: str,
    obj=None,
    summary: str,
    metadata: dict | None = None,
):
    actor = actor or getattr(request, "user", None)
    object_type = obj.__class__.__name__ if obj is not None else ""
    object_id = str(getattr(obj, "pk", "")) if obj is not None else ""
    return AuditLog.objects.create(
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        organization=organization,
        action=action,
        object_type=object_type,
        object_id=object_id,
        summary=summary[:255],
        ip_address=client_ip(request) if request is not None else None,
        metadata=metadata or {},
    )


def notify_user(user, title: str, body: str, organization=None, url: str = ""):
    if not getattr(getattr(user, "profile", None), "receives_notifications", True):
        return None
    return Notification.objects.create(
        user=user,
        title=title[:140],
        body=body[:255],
        organization=organization,
        url=url,
    )


def notify_escalation_watchers(escalation, title: str, body: str):
    recipients = {escalation.assigned_agent}
    if escalation.organization.owner_id:
        recipients.add(escalation.organization.owner)
    for contact in escalation.organization.contacts.select_related("user"):
        if contact.user_id:
            recipients.add(contact.user)
    url = reverse("escalation_detail", args=[escalation.pk])
    for user in recipients:
        notify_user(user, title, body, organization=escalation.organization, url=url)


def mark_notification_read(notification):
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
