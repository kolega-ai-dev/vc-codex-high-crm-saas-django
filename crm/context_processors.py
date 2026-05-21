from .authz import role_for
from .models import Notification


def app_context(request):
    if not request.user.is_authenticated:
        return {"current_role": None, "unread_notifications": []}
    unread = Notification.objects.filter(user=request.user, read_at__isnull=True)[:6]
    return {
        "current_role": role_for(request.user),
        "unread_notifications": unread,
    }
