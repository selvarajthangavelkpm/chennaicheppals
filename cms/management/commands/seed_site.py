from django.core.management.base import BaseCommand
from django.db import transaction

from cms.content import SEED
from cms.models import Page, SiteSettings


class Command(BaseCommand):
    help = "Seed the original Chennai Cheppals homepage and settings once."

    @transaction.atomic
    def handle(self, *args, **options):
        SiteSettings.objects.get_or_create(pk=1, defaults={"values": SEED["settings"]})
        page, created = Page.objects.get_or_create(slug="home", defaults={"template": "home"})
        if created:
            page.published_revision = page.revisions.create(number=1, content=SEED["home"])
            page.save(update_fields=["published_revision"])
            self.stdout.write("Seeded the English and Tamil site content.")
