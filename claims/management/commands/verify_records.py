from django.core.management.base import BaseCommand, CommandError

from claims import audit
from claims.models import VerifiedClaimData


class Command(BaseCommand):
    help = "Check every stored verified record against its signature. Exits with an error if any was changed."

    def handle(self, *args, **options):
        total, bad = 0, []
        for record in VerifiedClaimData.objects.select_related("claim").iterator():
            total += 1
            problems = record.verify_integrity()
            if problems:
                bad.append((record, problems))
                audit.log("integrity_failed", record.claim, version=record.version)
        for record, problems in bad:
            self.stdout.write(self.style.ERROR(f"{record}: " + "; ".join(problems)))
        if bad:
            raise CommandError(f"{len(bad)} of {total} record(s) failed the integrity check.")
        self.stdout.write(self.style.SUCCESS(f"All {total} verified record(s) are unchanged."))
