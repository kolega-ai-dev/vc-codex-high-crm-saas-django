from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from crm.models import AuditLog, HealthState, Organization
from crm.services import notify_user


class Command(BaseCommand):
    help = "Local scheduled-style job that creates renewal reminder notifications."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=45, help="Renewal window in days.")

    def handle(self, *args, **options):
        cutoff = timezone.localdate() + timedelta(days=options["days"])
        orgs = Organization.objects.filter(renewal_date__lte=cutoff).select_related("owner", "plan")
        count = 0
        for org in orgs:
            body = f"{org.name} renews on {org.renewal_date} with {org.health_score} health score."
            if org.health_state in {HealthState.WATCH, HealthState.CRITICAL}:
                body += " Health state requires attention before renewal."
            notify_user(
                org.owner,
                title=f"Renewal reminder: {org.name}",
                body=body,
                organization=org,
                url=org.get_absolute_url(),
            )
            AuditLog.objects.create(
                actor=None,
                organization=org,
                action="job.renewal_reminder",
                object_type="Organization",
                object_id=str(org.id),
                summary=f"Created renewal reminder for {org.name}",
                metadata={"days": options["days"]},
            )
            count += 1
        self.stdout.write(self.style.SUCCESS(f"Created {count} renewal reminders."))
