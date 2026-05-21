from django.contrib import admin

from .models import (
    APIKey,
    AuditLog,
    Contact,
    CustomerDocument,
    Deal,
    Escalation,
    EscalationComment,
    ImportBatch,
    Notification,
    Organization,
    Plan,
    Profile,
    Webhook,
    WebhookDelivery,
)


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "organization", "updated_at")
    list_filter = ("role",)
    search_fields = ("user__email", "user__first_name", "user__last_name", "organization__name")


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "plan", "status", "owner", "renewal_date", "health_state", "health_score")
    list_filter = ("plan", "status", "health_state")
    search_fields = ("name", "billing_contact_email")


admin.site.register(Plan)
admin.site.register(Contact)
admin.site.register(Deal)
admin.site.register(Escalation)
admin.site.register(EscalationComment)
admin.site.register(CustomerDocument)
admin.site.register(APIKey)
admin.site.register(Webhook)
admin.site.register(WebhookDelivery)
admin.site.register(AuditLog)
admin.site.register(Notification)
admin.site.register(ImportBatch)
