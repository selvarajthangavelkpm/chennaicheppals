import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.template.loader import render_to_string
from django.test import RequestFactory

from cms.content import public_context
from cms.models import Media, Page, SiteSettings


class Command(BaseCommand):
    help = "Export a read-only copy of the published site. Pause admin edits during export."

    def handle(self, *args, **options):
        pages = list(Page.objects.filter(archived_at__isnull=True, published_revision__isnull=False)
                     .select_related("published_revision").order_by("slug"))
        site = SiteSettings.objects.select_related("logo", "social_image").get(pk=1)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        target = settings.DATA_DIR / "fallbacks" / stamp
        target.mkdir(parents=True, exist_ok=False)

        assets = target / "static" / "cms"
        assets.mkdir(parents=True)
        for name in ("site.js", "site.css", "tailwind.css"):
            shutil.copy2(settings.BASE_DIR / "cms" / "static" / "cms" / name, assets / name)

        exported = {}

        def copy_image(match):
            key = int(match[1])
            if key not in exported:
                media = Media.objects.get(pk=key, deleted_at__isnull=True)
                if not re.fullmatch(r"[a-f0-9]{32}\.(?:jpg|png|webp)", media.storage_key):
                    raise ValueError("Invalid stored image key.")
                name = str(key) + Path(media.storage_key).suffix
                folder = target / "media"
                folder.mkdir(exist_ok=True)
                shutil.copy2(settings.UPLOAD_DIR / media.storage_key, folder / name)
                exported[key] = "/media/" + name
            return exported[key]

        for lang in ("en", "ta"):
            for page in pages:
                route = "/" if page.template == "home" else f"/pages/{page.slug}/"
                request = RequestFactory().get(route, {"lang": lang}, HTTP_HOST="localhost")
                context = public_context(request, page.published_revision, site)
                context["fallback"] = True
                template = "home.html" if page.template == "home" else "page.html"
                document = render_to_string(template, context)
                document = document.replace('href="?lang=', f'href="{route}?lang=')
                document = re.sub(r'((?:/pages/[a-z0-9-]+)?/)\?lang=(en|ta)', self.language_path, document)
                document = re.sub(r'(?:http://localhost)?/media/([0-9]+)/', copy_image, document)
                prefix = target if lang == "en" else target / "ta"
                directory = prefix / route.strip("/")
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "index.html").write_text(document, encoding="utf-8")
        self.stdout.write(str(target))

    @staticmethod
    def language_path(match):
        route, lang = match.groups()
        return ("/ta" if lang == "ta" else "") + route
