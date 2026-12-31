import tempfile
import time
from io import BytesIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils.html import escape
from PIL import Image

from .auth import ADMIN_GROUP
from .content import SEED
from .forms import PageForm, SettingsForm
from .models import AuditEvent, Media, Page, Product, RevisionMedia, SiteSettings


@override_settings(SECURE_SSL_REDIRECT=False, PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class SiteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_site", verbosity=0)
        cls.admin = get_user_model().objects.create_user("owner", password="a test password only")
        cls.admin.groups.add(Group.objects.create(name=ADMIN_GROUP))

    def sign_in(self):
        self.client.force_login(self.admin)
        session = self.client.session
        session["admin_started"] = session["admin_seen"] = int(time.time())
        session.save()

    def test_seeded_home_and_legacy_route(self):
        for lang in ("en", "ta"):
            response = self.client.get("/", {"lang": lang})
            self.assertContains(response, escape(SEED["home"][lang]["hero_title"]))
            self.assertContains(response, f'lang="{lang}"')
            self.assertContains(response, "2027")
            self.assertNotContains(response, "localStorage")
        self.assertRedirects(self.client.get(reverse("legacy-home")), "/")

    def test_protected_views_and_csrf(self):
        page = Page.objects.get(slug="home")
        self.assertRedirects(self.client.post(reverse("page-action", args=[page.pk, "publish"])), reverse("login"))
        self.assertRedirects(self.client.get(reverse("page-preview", args=[page.pk, page.published_revision_id])), reverse("login"))
        csrf_client = Client(enforce_csrf_checks=True)
        self.assertEqual(csrf_client.post(reverse("login"), {"username": "owner", "password": "a test password only"}).status_code, 403)
        response = csrf_client.get(reverse("login"))
        token = response.context["csrf_token"]
        old = csrf_client.session.session_key
        response = csrf_client.post(reverse("login"), {
            "username": "owner", "password": "a test password only", "csrfmiddlewaretoken": token,
        })
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(old, csrf_client.session.session_key)
        self.assertEqual(csrf_client.get(reverse("logout")).status_code, 405)
        self.assertEqual(csrf_client.post(reverse("logout")).status_code, 403)

    def test_rate_limit_and_idle_timeout(self):
        for _ in range(5):
            self.assertContains(self.client.post(reverse("login"), {"username": "owner", "password": "wrong"}), "incorrect")
        self.assertEqual(self.client.post(reverse("login"), {"username": "owner", "password": "wrong"}).status_code, 429)
        self.sign_in()
        session = self.client.session
        session["admin_seen"] = int(time.time()) - 1801
        session.save()
        self.assertRedirects(self.client.get(reverse("dashboard")), reverse("login"))

    def test_page_draft_publish_rollback_archive_and_restore(self):
        self.sign_in()
        self.client.post(reverse("pages"), {"slug": "about-us"})
        page = Page.objects.get(slug="about-us")
        edit = reverse("page-edit", args=[page.pk])
        fields = {"en_title": "About us", "en_body": "First draft", "ta_title": "எங்களைப் பற்றி", "ta_body": "தமிழ் உரை"}
        self.assertEqual(self.client.post(edit, {"version": 0, **fields}).status_code, 302)
        draft = page.revisions.get(number=1)
        self.assertEqual(self.client.get("/pages/about-us/").status_code, 404)
        self.assertContains(self.client.get(reverse("page-preview", args=[page.pk, draft.pk])), "First draft")
        publish = reverse("page-action", args=[page.pk, "publish"])
        self.assertEqual(self.client.post(publish, {"version": 1, "published": 0, "revision": draft.pk}).status_code, 302)
        self.assertContains(self.client.get("/pages/about-us/"), "First draft")
        self.assertEqual(self.client.post(edit, {"version": 0, **fields}).status_code, 409)
        self.assertEqual(self.client.post(edit, {"version": 1, **fields, "en_body": "Second draft"}).status_code, 302)
        second = page.revisions.get(number=2)
        self.assertContains(self.client.get("/pages/about-us/"), "First draft")
        self.assertEqual(self.client.post(publish, {"version": 2, "published": draft.pk, "revision": second.pk}).status_code, 302)
        self.assertContains(self.client.get("/pages/about-us/"), "Second draft")
        self.assertEqual(self.client.post(publish, {"version": 2, "published": second.pk, "revision": draft.pk}).status_code, 302)
        self.assertContains(self.client.get("/pages/about-us/"), "First draft")
        archive = reverse("page-action", args=[page.pk, "archive"])
        self.assertEqual(self.client.post(archive, {"version": 2, "published": draft.pk}).status_code, 302)
        self.assertEqual(self.client.get("/pages/about-us/").status_code, 404)
        restore = reverse("page-action", args=[page.pk, "restore"])
        self.assertEqual(self.client.post(restore, {"version": 2, "published": 0}).status_code, 302)
        self.assertEqual(self.client.get("/pages/about-us/").status_code, 404)
        self.assertEqual(AuditEvent.objects.filter(entity_type="page", entity_id=page.pk).count(), 8)

    def test_media_visibility_and_delete_guard(self):
        self.sign_in()
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            encoded = BytesIO()
            Image.new("RGB", (16, 16)).save(encoded, format="PNG")
            upload = reverse("media-library")
            wrong = SimpleUploadedFile("photo.jpg", encoded.getvalue())
            self.assertContains(self.client.post(upload, {"file": wrong}), "matching extension")
            self.assertFalse(Media.objects.exists())
            picture = SimpleUploadedFile("photo.png", encoded.getvalue())
            self.assertEqual(self.client.post(upload, {"file": picture, "alt_en": "Shop", "alt_ta": "கடை"}).status_code, 302)
            media = Media.objects.get()
            public = reverse("public-media", args=[media.pk])
            private = reverse("private-media", args=[media.pk])
            self.assertEqual(self.client.get(public).status_code, 404)
            response = self.client.get(private)
            self.assertEqual(response.status_code, 200)
            response.close()
            page = Page.objects.get(slug="home")
            RevisionMedia.objects.create(revision=page.published_revision, slot="front", media=media)
            response = self.client.get(public)
            self.assertEqual(response["Content-Type"], "image/png")
            response.close()
            self.assertEqual(self.client.post(reverse("media-delete", args=[media.pk])).status_code, 409)

    def test_forms_render_and_seed_is_repeatable(self):
        self.sign_in()
        page = Page.objects.get(slug="home")
        for route, args in [("page-edit", [page.pk]), ("site-settings", []), ("media-library", [])]:
            self.assertEqual(self.client.get(reverse(route, args=args)).status_code, 200)
        site = SiteSettings.objects.get()
        existing = site.values["phone"]
        site.values["phone"] = "+919999999999"
        site.save()
        call_command("seed_site", verbosity=0)
        site.refresh_from_db()
        self.assertNotEqual(site.values["phone"], existing)
        self.assertEqual(page.revisions.count(), 1)

    def test_stale_settings_save_reloads_latest_values(self):
        self.sign_in()
        url = reverse("site-settings")
        site = SiteSettings.objects.get()
        initial = SettingsForm(site=site)
        old_data = {field.name: field.value() or "" for field in initial}
        fresh_data = {**old_data, "en_brand_name": "Current shop name"}
        self.assertRedirects(self.client.post(url, fresh_data), url)
        site.refresh_from_db()
        current_version = site.version

        stale_data = {**old_data, "en_brand_name": "Outdated shop name"}
        response = self.client.post(url, stale_data)
        self.assertContains(response, "Review the latest settings", status_code=409)
        self.assertContains(response, 'value="Current shop name"', status_code=409)
        self.assertEqual(response.context["form"]["version"].value(), current_version)
        site.refresh_from_db()
        self.assertEqual(site.values["en"]["brand_name"], "Current shop name")
        self.assertEqual(site.version, current_version)

        refreshed_data = {**fresh_data, "version": current_version, "en_brand_name": "Updated shop name"}
        self.assertRedirects(self.client.post(url, refreshed_data), url)

    def test_settings_accepts_maps_link_without_scheme(self):
        self.sign_in()
        url = reverse("site-settings")
        site = SiteSettings.objects.get()
        page = self.client.get(url)
        self.assertContains(page, 'type="text" name="map_url"')
        self.assertContains(page, 'inputmode="url"')
        initial = SettingsForm(site=site)
        data = {field.name: field.value() or "" for field in initial}
        wrong_host = self.client.post(url, {**data, "map_url": "example.com/maps/place/Shop"})
        self.assertContains(wrong_host, "Enter an HTTPS Google Maps link.")
        link = "google.com/maps/place/Chennai+Chappals/data=" + "x" * 500
        self.assertRedirects(self.client.post(url, {**data, "map_url": link}), url)
        site.refresh_from_db()
        self.assertEqual(site.values["map_url"], f"https://{link}")

    def test_calendar_upload_stays_private_until_revision_is_published(self):
        self.sign_in()
        page = Page.objects.get(slug="home")
        edit = reverse("page-edit", args=[page.pk])
        self.assertContains(self.client.get(reverse("dashboard")), edit + "#calendar-images")
        self.assertContains(self.client.get(edit), 'name="upload_calendar_2022"')
        form = PageForm(page=page, revision=page.published_revision)
        data = {
            field.name: field.value() if field.value() is not None else ""
            for field in form if not field.name.startswith("upload_")
        }
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            invalid = self.client.post(edit, {**data, "upload_calendar_2022": self.product_upload("bad.jpg")})
            self.assertContains(invalid, "matching extension", status_code=400)
            self.assertFalse(Media.objects.exists())
            saved = self.client.post(edit, {**data, "upload_calendar_2022": self.product_upload("calendar.png")})
            self.assertEqual(saved.url, edit + "#revisions")
            image = Media.objects.get()
            revision = page.revisions.get(number=2)
            self.assertEqual(revision.assets.get(slot="calendar_2022").media_id, image.pk)
            image_url = reverse("public-media", args=[image.pk])
            self.assertEqual(self.client.get(image_url).status_code, 404)
            published = self.client.post(reverse("page-action", args=[page.pk, "publish"]), {
                "version": revision.number, "published": page.published_revision_id, "revision": revision.pk,
            })
            self.assertRedirects(published, edit)
            self.assertContains(self.client.get(reverse("home")), f'src="{image_url}"')
            response = self.client.get(image_url)
            self.assertEqual(response.status_code, 200)
            response.close()

    def test_homepage_slideshow_uses_public_photos_until_custom_slides_are_published(self):
        self.sign_in()
        page = Page.objects.get(slug="home")
        edit = reverse("page-edit", args=[page.pk])
        first_revision = page.published_revision
        image_data = {
            "mime_type": "image/png", "byte_size": 100, "width": 32, "height": 24,
            "alt_en": "Photo", "alt_ta": "படம்", "created_by": self.admin, "updated_by": self.admin,
        }
        front = Media.objects.create(storage_key="front.png", original_name="front.png", **image_data)
        cover = Media.objects.create(storage_key="cover.png", original_name="cover.png", **image_data)
        draft_cover = Media.objects.create(storage_key="draft.png", original_name="draft.png", **image_data)
        RevisionMedia.objects.create(revision=first_revision, slot="front", media=front)
        Product.objects.create(name_en="Published sandal", image=cover, status=Product.Status.PUBLISHED, updated_by=self.admin)
        Product.objects.create(name_en="Draft sandal", image=draft_cover, updated_by=self.admin)
        home = self.client.get(reverse("home"))
        self.assertEqual(
            [slide["url"] for slide in home.context["hero_slides"]],
            [reverse("public-media", args=[front.pk]), reverse("public-media", args=[cover.pk])],
        )
        self.assertContains(home, "data-slideshow-controls")
        self.assertContains(self.client.get(reverse("dashboard")), edit + "#homepage-slideshow")
        self.assertContains(self.client.get(edit), 'name="upload_slide_1"')
        form = PageForm(page=page, revision=first_revision)
        data = {
            field.name: field.value() if field.value() is not None else ""
            for field in form if not field.name.startswith("upload_")
        }
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            banner = BytesIO()
            Image.new("RGB", (2200, 1600), "#16458f").save(banner, format="PNG", compress_level=0)
            large_upload = SimpleUploadedFile("banner.png", banner.getvalue())
            self.assertGreater(large_upload.size, 8 * 1024 * 1024)
            saved = self.client.post(edit, {**data, "upload_slide_1": large_upload})
            self.assertEqual(saved.url, edit + "#revisions")
            revision = page.revisions.get(number=2)
            custom = revision.assets.get(slot="slide_1").media
            self.assertEqual(custom.mime_type, "image/webp")
            self.assertEqual(max(custom.width, custom.height), 1920)
            self.assertLess(custom.byte_size, 8 * 1024 * 1024)
            custom_url = reverse("public-media", args=[custom.pk])
            self.assertEqual(self.client.get(custom_url).status_code, 404)
            self.assertRedirects(self.client.post(reverse("page-action", args=[page.pk, "publish"]), {
                "version": revision.number, "published": first_revision.pk, "revision": revision.pk,
            }), edit)
            home = self.client.get(reverse("home"))
            self.assertEqual([slide["url"] for slide in home.context["hero_slides"]], [custom_url])
            self.assertNotContains(home, "data-slideshow-controls")
            response = self.client.get(custom_url)
            self.assertEqual(response.status_code, 200)
            response.close()

    def test_brand_photo_upload_appears_in_its_card_after_publish(self):
        self.sign_in()
        page = Page.objects.get(slug="home")
        edit = reverse("page-edit", args=[page.pk])
        self.assertContains(self.client.get(reverse("dashboard")), edit + "#brand-photos")
        self.assertContains(self.client.get(edit), 'name="upload_brand2"')
        form = PageForm(page=page, revision=page.published_revision)
        data = {
            field.name: field.value() if field.value() is not None else ""
            for field in form if not field.name.startswith("upload_")
        }
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            saved = self.client.post(edit, {**data, "upload_brand2": self.product_upload("walkaroo.png")})
            self.assertEqual(saved.url, edit + "#revisions")
            revision = page.revisions.get(number=2)
            image = revision.assets.get(slot="brand2").media
            image_url = reverse("public-media", args=[image.pk])
            self.assertNotContains(self.client.get(reverse("home")), image_url)
            self.assertEqual(self.client.get(image_url).status_code, 404)
            self.assertRedirects(self.client.post(reverse("page-action", args=[page.pk, "publish"]), {
                "version": revision.number, "published": page.published_revision_id, "revision": revision.pk,
            }), edit)
            home = self.client.get(reverse("home"))
            self.assertContains(home, f'class="home-brand-photo" src="{image_url}" alt="Walkaroo"')
            self.assertIsNone(home.context["brands"][0]["image"])
            self.assertEqual(home.context["brands"][1]["image"]["url"], image_url)

    def test_direct_shop_photo_upload_publishes_both_slots(self):
        self.sign_in()
        page = Page.objects.get(slug="home")
        edit = reverse("page-edit", args=[page.pk])
        self.assertContains(self.client.get(reverse("dashboard")), edit + "#shop-photos")
        editor = self.client.get(edit)
        self.assertContains(editor, 'name="upload_front"')
        self.assertContains(editor, 'name="upload_interior"')
        form = PageForm(page=page, revision=page.published_revision)
        data = {
            field.name: field.value() if field.value() is not None else ""
            for field in form if not field.name.startswith("upload_")
        }
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            saved = self.client.post(edit, {
                **data, "upload_front": self.product_upload("front.png"),
                "upload_interior": self.product_upload("interior.png"),
            })
            self.assertEqual(saved.url, edit + "#revisions")
            revision = page.revisions.get(number=2)
            self.assertSetEqual(set(revision.assets.values_list("slot", flat=True)), {"front", "interior"})
            publish = reverse("page-action", args=[page.pk, "publish"])
            self.assertRedirects(self.client.post(publish, {
                "version": revision.number, "published": page.published_revision_id, "revision": revision.pk,
            }), edit)
            home = self.client.get(reverse("home"))
            for image_id in revision.assets.values_list("media_id", flat=True):
                self.assertContains(home, reverse("public-media", args=[image_id]))

    def test_product_prices_stock_sizes_and_extra_photos(self):
        self.sign_in()
        create = reverse("product-create")
        form_data = {
            "name_en": "Walking shoes", "mrp": "1500", "shop_price": "1250",
            "stock": "available", "size_options": "UK 6, UK 7, UK 8",
            "unavailable_sizes": "uk 7", "size_details": "Fits true to size",
        }
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            invalid = self.client.post(create, {
                **form_data, "shop_price": "1600", "unavailable_sizes": "UK 9",
                "intent": "publish", "version": 0, "upload": self.product_upload("cover.png"),
            })
            self.assertContains(invalid, "Shop price must be at or below MRP.", status_code=400)
            self.assertContains(invalid, "Unavailable sizes must also appear in Size options.", status_code=400)
            self.assertFalse(Product.objects.exists())
            failed = self.client.post(create, {
                **form_data, "intent": "publish", "version": 0, "upload": self.product_upload("cover.png"),
                "gallery_uploads": [self.product_upload("side.png"), self.product_upload("wrong.jpg")],
            })
            self.assertContains(failed, "matching extension", status_code=400)
            self.assertFalse(Media.objects.exists())
            saved = self.client.post(create, {
                **form_data, "intent": "publish", "version": 0, "upload": self.product_upload("cover.png"),
                "gallery_uploads": [self.product_upload("side.png"), self.product_upload("sole.png")],
            })
            product = Product.objects.get()
            edit = reverse("product-edit", args=[product.pk])
            self.assertRedirects(saved, edit)
            self.assertEqual(product.extra_photos.count(), 2)
            detail = reverse("product-detail", args=[product.pk])
            public = self.client.get(detail)
            for expected in ("₹1500.00", "₹1250.00", "In stock", "Fits true to size", "UK 7"):
                self.assertContains(public, expected)
            sizes = public.context["product"]["sizes"]
            self.assertEqual([size["available"] for size in sizes], [True, False, True])
            self.assertContains(self.client.get(reverse("catalog")), "₹1250.00")
            extra_id, other_id = [photo.media_id for photo in product.extra_photos.all()]
            for image_id in (extra_id, other_id):
                image_url = reverse("public-media", args=[image_id])
                self.assertContains(public, image_url)
                image_response = self.client.get(image_url)
                self.assertEqual(image_response.status_code, 200)
                image_response.close()
            self.assertEqual(self.client.post(reverse("media-delete", args=[extra_id])).status_code, 409)
            updated = self.client.post(edit, {
                **form_data, "stock": "unavailable", "intent": "save", "version": product.version,
                "selected_image": product.image_id, "remove_photos": [extra_id],
            })
            self.assertRedirects(updated, edit)
            display = self.client.get(detail)
            self.assertContains(display, "Out of stock")
            self.assertFalse(any(size["available"] for size in display.context["product"]["sizes"]))
            self.assertEqual(self.client.get(reverse("public-media", args=[extra_id])).status_code, 404)
            product.refresh_from_db()
            self.assertEqual(self.client.post(reverse("product-hide", args=[product.pk]), {"version": product.version}).status_code, 302)
            self.assertEqual(self.client.get(reverse("public-media", args=[other_id])).status_code, 404)

    def test_product_detail_links_only_published_variants(self):
        self.sign_in()
        image = Media.objects.create(
            storage_key="sample.png", original_name="sample.png", mime_type="image/png",
            byte_size=100, width=16, height=16, created_by=self.admin, updated_by=self.admin,
        )
        common = {
            "intent": "publish", "version": 0, "selected_image": image.pk,
            "brand": "Example Brand", "variant_group": "Summer-101",
            "size_options": "6, 7", "unavailable_sizes": "7", "size_details": "Size 6 fits 24 cm.",
        }
        create = reverse("product-create")
        blue = self.client.post(create, {**common, "name_en": "Example Brand–Blue sandals", "colour": "Blue", "audience": "men"})
        self.assertEqual(blue.status_code, 302)
        black = self.client.post(create, {**common, "name_en": "Black sandals", "colour": "Black", "audience": "men"})
        self.assertEqual(black.status_code, 302)
        kids = self.client.post(create, {**common, "name_en": "Kids sandals", "colour": "Black", "audience": "kids"})
        self.assertEqual(kids.status_code, 302)
        draft = self.client.post(create, {**common, "intent": "save", "name_en": "Pink sandals", "colour": "Pink", "audience": "men"})
        self.assertEqual(draft.status_code, 302)
        blue_product = Product.objects.get(name_en="Example Brand–Blue sandals")
        self.assertEqual(blue_product.variant_group, "summer-101")
        catalog = self.client.get(reverse("catalog"))
        self.assertContains(catalog, '<p class="product-brand">Example Brand</p>')
        self.assertContains(catalog, '<h3 class="product-card-title">Blue sandals</h3>')
        page = self.client.get(reverse("product-detail", args=[blue_product.pk]), {"lang": "ta"})
        self.assertContains(page, "Example Brand")
        self.assertContains(page, "<h1>Blue sandals</h1>")
        self.assertContains(page, "Black")
        self.assertContains(page, "குழந்தைகள்")
        self.assertNotContains(page, "Pink")
        self.assertContains(page, 'name="view-size" value="7" disabled')
        self.assertContains(page, "Size 6 fits 24 cm.")
        for name in ("Black sandals", "Kids sandals"):
            variant = Product.objects.get(name_en=name)
            url = reverse("product-detail", args=[variant.pk])
            self.assertContains(page, f'href="{url}?lang=ta"')

    def test_product_lifecycle_and_photo_access(self):
        self.sign_in()
        create = reverse("product-create")
        fields = {"name_en": "Walking sandals", "name_ta": "நடை செருப்புகள்", "description_en": "Soft footbed."}
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            self.assertContains(self.client.get(create), "Save draft")
            draft = self.client.post(create, {
                **fields, "intent": "save", "version": 0, "upload": self.product_upload(),
            })
            product = Product.objects.get()
            edit = reverse("product-edit", args=[product.pk])
            detail = reverse("product-detail", args=[product.pk])
            photo = reverse("public-media", args=[product.image_id])
            self.assertRedirects(draft, edit)
            self.assertEqual(product.status, Product.Status.DRAFT)
            self.assertNotContains(self.client.get(reverse("catalog")), fields["name_en"])
            self.assertNotContains(self.client.get(reverse("home")), fields["name_en"])
            self.assertEqual(self.client.get(detail).status_code, 404)
            self.assertEqual(self.client.get(photo).status_code, 404)

            response = self.client.post(edit, {
                **fields, "intent": "publish", "version": product.version, "selected_image": product.image_id,
            })
            self.assertRedirects(response, edit)
            product.refresh_from_db()
            self.assertContains(self.client.get(reverse("catalog")), fields["name_en"])
            self.assertContains(self.client.get(reverse("home")), fields["name_en"])
            self.assertContains(self.client.get(detail, {"lang": "ta"}), fields["name_ta"])
            self.assertContains(self.client.get(detail, {"lang": "ta"}), fields["description_en"])
            response = self.client.get(photo)
            self.assertEqual(response.status_code, 200)
            response.close()

            saved = self.client.post(edit, {
                **fields, "name_en": "Updated sandals", "intent": "save",
                "version": product.version, "selected_image": product.image_id,
            })
            self.assertRedirects(saved, edit)
            self.assertContains(self.client.get(detail), "Updated sandals")
            hide = reverse("product-hide", args=[product.pk])
            self.assertEqual(self.client.post(hide, {"version": product.version}).status_code, 409)
            self.assertEqual(self.client.post(hide, {"version": product.version + 1}).status_code, 302)
            self.assertEqual(self.client.get(detail).status_code, 404)
            self.assertEqual(self.client.get(photo).status_code, 404)
            self.assertEqual(self.client.post(reverse("media-delete", args=[product.image_id])).status_code, 409)

            product.refresh_from_db()
            self.assertRedirects(self.client.post(edit, {
                **fields, "intent": "publish", "version": product.version, "selected_image": product.image_id,
            }), edit)
            self.assertContains(self.client.get(detail), fields["name_en"])
            self.assertEqual(AuditEvent.objects.filter(entity_type="product", entity_id=product.pk).count(), 5)

    def test_product_upload_validation_and_admin_guard(self):
        create = reverse("product-create")
        self.assertRedirects(self.client.get(reverse("admin-products")), reverse("login"))
        self.assertRedirects(self.client.post(create, {"name_en": "Unauthorized"}), reverse("login"))
        self.sign_in()
        with tempfile.TemporaryDirectory() as temporary, override_settings(UPLOAD_DIR=Path(temporary)):
            bad = self.client.post(create, {
                "name_en": "Test product", "version": 0, "intent": "publish", "upload": self.product_upload("photo.jpg"),
            })
            self.assertContains(bad, "matching extension", status_code=400)
            self.assertFalse(Product.objects.exists())
            self.assertFalse(Media.objects.exists())
            self.assertEqual(list(Path(temporary).iterdir()), [])

            good = self.client.post(create, {
                "name_en": "A fresh product", "version": 0, "intent": "publish", "upload": self.product_upload(),
            })
            product = Product.objects.get()
            edit = reverse("product-edit", args=[product.pk])
            self.assertRedirects(good, edit)
            files = list(Path(temporary).iterdir())
            stale = self.client.post(edit, {
                "name_en": "Stale edit", "version": 0, "intent": "save", "upload": self.product_upload(),
            })
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(list(Path(temporary).iterdir()), files)
            self.assertEqual(Media.objects.count(), 1)
            product.refresh_from_db()
            self.assertEqual(product.name_en, "A fresh product")

    @staticmethod
    def product_upload(name="photo.png"):
        image = BytesIO()
        Image.new("RGB", (24, 24)).save(image, format="PNG")
        return SimpleUploadedFile(name, image.getvalue())
