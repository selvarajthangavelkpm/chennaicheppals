import shutil
import sqlite3
from datetime import datetime, timezone

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections


class Command(BaseCommand):
    help = "Snapshot the database and private uploads. Stop the site before running."

    def handle(self, *args, **options):
        source = settings.DATABASES["default"]["NAME"]
        if not source.is_file():
            raise CommandError("SQLite database does not exist.")
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        target = settings.DATA_DIR / "backups" / timestamp
        target.mkdir(parents=True, exist_ok=False)
        connections.close_all()
        try:
            with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as original:
                with sqlite3.connect(target / "site.sqlite3") as snapshot:
                    original.backup(snapshot)
                    if snapshot.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                        raise CommandError("The backup failed the SQLite integrity check.")
            if settings.UPLOAD_DIR.exists():
                shutil.copytree(settings.UPLOAD_DIR, target / "uploads")
        except (sqlite3.Error, OSError) as error:
            raise CommandError(f"Backup failed. Incomplete files are in {target}.") from error
        self.stdout.write(str(target))
