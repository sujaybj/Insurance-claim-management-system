from django.core.management.base import BaseCommand, CommandError

from claims import audit
from claims.ai.storage import check_all_records


class Command(BaseCommand):
    help = "Check every stored verified record against its signature. Exits with an error if any was changed."

    def handle(self, *args, **options):
        total, bad = check_all_records()
        for record, problems in bad:
            audit.log("integrity_failed", record.claim, version=record.version)
            self.stdout.write(self.style.ERROR(f"{record}: " + "; ".join(problems)))
        if bad:
            raise CommandError(f"{len(bad)} of {total} record(s) failed the integrity check.")
        self.stdout.write(self.style.SUCCESS(f"All {total} verified record(s) are unchanged."))
