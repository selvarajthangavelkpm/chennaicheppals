import logging
import time
from contextlib import ExitStack

from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST, require_safe

from .auth import is_admin, private, reserve_login
from .content import BRAND_CARD_COLOURS, HERO_SLIDE_SLOTS, audit, public_context
from .forms import CreatePageForm, LoginForm, MediaForm, PageForm, SettingsForm, UploadForm, VersionForm
from .media import image_response, persist_image, read_image
from .models import Media, Page, PageRevision, Product, ProductPhoto, RevisionMedia, SiteSettings
from .products import LABELS, product_card

logger = logging.getLogger(__name__)


def show_revision(request, revision, preview=False):
    settings = SiteSettings.objects.select_related("logo", "social_image").get(pk=1)
    template = "home.html" if revision.page.template == "home" else "page.html"
    context = public_context(request, revision, settings, preview)
    if revision.page.template == "home":
        lang = context["lang"]
        context["catalog_labels"] = LABELS[lang]
        context["products"] = [product_card(product, lang) for product in Product.published()[:4]]
    return render(request, template, context)


@require_safe
def public_page(request, slug="home"):
    page = get_object_or_404(
        Page.objects.select_related("published_revision"), slug=slug,
        archived_at__isnull=True, published_revision__isnull=False,
    )
    return show_revision(request, page.published_revision)


@require_safe
def legacy_home(request):
    target = reverse("home")
    if request.GET.get("lang") == "ta":
        target += "?lang=ta"
    # A redirect with no fragment lets the browser retain the original anchor.
    return redirect(target)


@require_safe
def public_media(request, pk):
    attached = RevisionMedia.objects.filter(
        revision_id__in=Page.objects.filter(archived_at__isnull=True).values("published_revision_id")
    ).values("media_id")
    settings = SiteSettings.objects.get(pk=1)
    media = get_object_or_404(
        Media.objects.filter(
            Q(pk__in=attached)
            | Q(pk__in=[settings.logo_id, settings.social_image_id])
            | Q(pk__in=Product.objects.filter(status=Product.Status.PUBLISHED).values("image_id"))
            | Q(pk__in=ProductPhoto.objects.filter(product__status=Product.Status.PUBLISHED).values("media_id"))
        ),
        pk=pk, deleted_at__isnull=True,
    )
    return image_response(media)


@never_cache
@require_http_methods(["GET", "POST"])
def admin_login(request):
    form = LoginForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        username = form.cleaned_data["username"].lower()
        retry = reserve_login(username, request.META.get("REMOTE_ADDR", "unknown")[:150])
        if retry:
            response = render(request, "cms/login.html", {"form": form, "limited": True}, status=429)
            response["Retry-After"] = str(retry)
            return response
        user = authenticate(request, username=username, password=form.cleaned_data["password"])
        if user is not None and is_admin(user):
            request.session.flush()
            login(request, user)
            request.session.set_expiry(0)
            request.session["admin_started"] = request.session["admin_seen"] = int(time.time())
            return redirect("dashboard")
        logger.warning("CMS login rejected")
        form.add_error(None, "The username or password is incorrect.")
    return render(request, "cms/login.html", {"form": form})


@private
@require_POST
def admin_logout(request):
    logout(request)
    return redirect("login")


@private
@require_GET
def dashboard(request):
    home = Page.objects.filter(slug="home", template="home").only("pk").first()
    return render(request, "cms/dashboard.html", {"home": home})


@private
@require_http_methods(["GET", "POST"])
def pages(request):
    form = CreatePageForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            with transaction.atomic():
                page = Page.objects.create(slug=form.cleaned_data["slug"], template="standard", updated_by=request.user)
                audit(request.user, "create", page)
        except IntegrityError:
            form.add_error("slug", "This page address is already in use.")
        else:
            return redirect("page-edit", pk=page.pk)
    return render(request, "cms/pages.html", {"form": form, "pages": Page.objects.order_by("slug")})


def page_editor(request, page, form=None, error="", status=200):
    revisions = page.revisions.order_by("-number")
    latest = revisions.first()
    if form is None:
        form = PageForm(page=page, revision=latest)
    return render(request, "cms/page_editor.html", {
        "page": page, "form": form, "revisions": revisions, "latest": latest,
        "version": latest.number if latest else 0, "error": error,
    }, status=status)


@private
@require_http_methods(["GET", "POST"])
def page_edit(request, pk):
    page = get_object_or_404(Page, pk=pk)
    if request.method == "GET":
        return page_editor(request, page)
    latest = page.revisions.order_by("-number").first()
    form = PageForm(request.POST, request.FILES, page=page, revision=latest)
    if not form.is_valid():
        return page_editor(request, page, form, status=400)
    if form.cleaned_data["version"] != (latest.number if latest else 0):
        return page_editor(request, page, error="This page changed. Reloaded the current draft.", status=409)
    uploads = {}
    for slot in form.upload_slots:
        field = f"upload_{slot}"
        if upload := form.cleaned_data[field]:
            try:
                uploads[slot] = read_image(upload, for_slideshow=slot in HERO_SLIDE_SLOTS)
            except ValidationError as error:
                form.add_error(field, error)
    if form.errors:
        return page_editor(request, page, form, status=400)
    saved = save_revision(pk, form.cleaned_data["version"], form.content(), form.assets(), uploads, request.user)
    if not saved:
        page.refresh_from_db()
        return page_editor(request, page, error="The page or its images changed. Review the current draft.", status=409)
    if uploads:
        return redirect(reverse("page-edit", args=[pk]) + "#revisions")
    return redirect("page-edit", pk=pk)


def save_revision(pk, version, content, assets, uploads, actor):
    with ExitStack() as stored_files, transaction.atomic():
        page = Page.objects.get(pk=pk)
        latest = page.revisions.order_by("-number").first()
        if page.archived_at or (latest.number if latest else 0) != version:
            return False
        ids = {asset.pk for asset in assets.values()}
        ready = Media.objects.filter(pk__in=ids, deleted_at__isnull=True).exclude(alt_en="").exclude(alt_ta="")
        if ready.count() != len(ids):
            return False
        captions = {
            "front": "photo_front", "interior": "photo_inside",
            **{slot: f"{slot}_name" for slot in BRAND_CARD_COLOURS},
        }
        for slot, prepared in uploads.items():
            if slot in captions:
                alt_en = content["en"][captions[slot]]
                alt_ta = content["ta"].get(captions[slot]) or alt_en
            elif slot in HERO_SLIDE_SLOTS:
                alt_en, alt_ta = HERO_SLIDE_SLOTS[slot], f"முகப்புப் படம் {slot.rsplit('_', 1)[1]}"
            else:
                year = slot.split("_", 1)[1]
                alt_en, alt_ta = f"{year} Calendar", f"{year} காலண்டர்"
            image = Media.objects.create(
                **stored_files.enter_context(persist_image(prepared)),
                alt_en=alt_en, alt_ta=alt_ta,
                created_by=actor, updated_by=actor,
            )
            audit(actor, "upload", image)
            assets[slot] = image
        revision = page.revisions.create(number=version + 1, content=content, created_by=actor)
        RevisionMedia.objects.bulk_create(
            RevisionMedia(revision=revision, slot=slot, media=image) for slot, image in assets.items()
        )
        page.updated_by = actor
        page.save(update_fields=["updated_by", "updated_at"])
        audit(actor, "save_draft", page, revision=revision.pk)
    return True


@private
@require_GET
def page_preview(request, pk, revision):
    return show_revision(request, get_object_or_404(PageRevision, page_id=pk, pk=revision), preview=True)


@private
@require_POST
def page_action(request, pk, action):
    version = VersionForm(request.POST)
    if not version.is_valid():
        return HttpResponseBadRequest("Invalid page version.")
    error, status = change_page(pk, action, version.cleaned_data["version"], request.POST, request.user)
    if error:
        return page_editor(request, get_object_or_404(Page, pk=pk), error=error, status=status)
    return redirect("page-edit", pk=pk)


@transaction.atomic
def change_page(pk, action, version, data, actor):
    page = get_object_or_404(Page, pk=pk)
    latest = page.revisions.order_by("-number").first()
    if version != (latest.number if latest else 0) or str(page.published_revision_id or 0) != data.get("published"):
        return "This page changed. Review its current publication status.", 409
    before = page.published_revision_id
    if action == "publish" and not page.archived_at:
        revision_id = data.get("revision", "")
        if not revision_id.isascii() or not revision_id.isdecimal() or len(revision_id) > 18:
            return "Choose a saved revision.", 400
        revision = get_object_or_404(page.revisions, pk=int(revision_id))
        if page.template == "standard" and any(
            not revision.content.get(lang, {}).get(key) for lang in ("en", "ta") for key in ("title", "body")
        ):
            return "Publishing requires a title and body in English and Tamil.", 400
        page.published_revision = revision
    elif action == "archive" and page.template != "home" and not page.archived_at:
        page.published_revision = None
        page.archived_at = timezone.now()
    elif action == "unpublish" and page.template != "home" and not page.archived_at:
        page.published_revision = None
    elif action == "restore" and page.archived_at:
        page.archived_at = None
    else:
        return "This action is unavailable for the current page state.", 400
    page.updated_by = actor
    page.save(update_fields=["published_revision", "archived_at", "updated_by", "updated_at"])
    audit(actor, action, page, before=before, after=page.published_revision_id)
    return "", 200


@private
@require_http_methods(["GET", "POST"])
def media_library(request):
    form = UploadForm(request.POST, request.FILES) if request.method == "POST" else UploadForm()
    if form.is_valid():
        try:
            prepared = read_image(form.cleaned_data["file"])
        except ValidationError as error:
            form.add_error("file", error)
        else:
            with persist_image(prepared) as fields, transaction.atomic():
                media = Media.objects.create(
                    **fields, alt_en=form.cleaned_data["alt_en"], alt_ta=form.cleaned_data["alt_ta"],
                    created_by=request.user, updated_by=request.user,
                )
                audit(request.user, "upload", media)
            return redirect("media-library")
    return render(request, "cms/media_library.html", {
        "items": Media.objects.filter(deleted_at__isnull=True).order_by("-pk"), "form": form,
    })


@private
@require_GET
def private_media(request, pk):
    return image_response(get_object_or_404(Media, pk=pk, deleted_at__isnull=True))


@private
@require_http_methods(["GET", "POST"])
def media_edit(request, pk):
    media = get_object_or_404(Media, pk=pk, deleted_at__isnull=True)
    form = MediaForm(request.POST if request.method == "POST" else None, instance=media)
    if form.is_valid():
        with transaction.atomic():
            current = get_object_or_404(Media, pk=pk, deleted_at__isnull=True)
            if is_attached(current) and not all(form.cleaned_data.values()):
                form.add_error(None, "Attached media requires English and Tamil alt text.")
            else:
                before = {"alt_en": current.alt_en, "alt_ta": current.alt_ta}
                current.alt_en = form.cleaned_data["alt_en"]
                current.alt_ta = form.cleaned_data["alt_ta"]
                current.updated_by = request.user
                current.save(update_fields=["alt_en", "alt_ta", "updated_at", "updated_by"])
                audit(request.user, "edit_media", current, before=before, after=form.cleaned_data)
                return redirect("media-library")
    return render(request, "cms/media_edit.html", {"media": media, "form": form})


def is_attached(media):
    return (
        media.products.exists() or media.product_photos.exists()
        or RevisionMedia.objects.filter(media=media).exists()
        or SiteSettings.objects.filter(Q(logo=media) | Q(social_image=media)).exists()
    )


@private
@require_POST
def media_delete(request, pk):
    with transaction.atomic():
        media = get_object_or_404(Media, pk=pk, deleted_at__isnull=True)
        if is_attached(media):
            return render(request, "cms/media_edit.html", {
                "media": media, "form": MediaForm(instance=media),
                "error": "This image is used by a product, page revision, or site setting.",
            }, status=409)
        media.deleted_at = timezone.now()
        media.updated_by = request.user
        media.save(update_fields=["deleted_at", "updated_by", "updated_at"])
        audit(request.user, "delete_media", media)
    return redirect("media-library")


@private
@require_http_methods(["GET", "POST"])
def site_settings(request):
    site = SiteSettings.objects.get(pk=1)
    form = SettingsForm(request.POST if request.method == "POST" else None, site=site)
    if form.is_valid():
        if save_settings(form, request.user):
            return redirect("site-settings")
        return render(request, "cms/settings.html", {
            "form": SettingsForm(site=SiteSettings.objects.get(pk=1)),
            "error": "Settings or images changed since you opened this page. Review the latest settings and reapply any edits.",
        }, status=409)
    return render(request, "cms/settings.html", {"form": form})


@transaction.atomic
def save_settings(form, actor):
    site = SiteSettings.objects.get(pk=1)
    if site.version != form.cleaned_data["version"]:
        return False
    assets = {slot: form.cleaned_data[f"media_{slot}"] for slot in ("logo", "social_image")}
    ids = {asset.pk for asset in assets.values() if asset}
    if Media.objects.filter(pk__in=ids, deleted_at__isnull=True).count() != len(ids):
        return False
    if assets["logo"] and not Media.objects.filter(pk=assets["logo"].pk).exclude(alt_en="").exclude(alt_ta="").exists():
        return False
    before = {"values": site.values, "logo": site.logo_id, "social_image": site.social_image_id}
    site.values = form.values()
    site.logo = assets["logo"]
    site.social_image = assets["social_image"]
    site.version += 1
    site.updated_by = actor
    site.save()
    audit(actor, "settings", site, before=before, after={
        "values": site.values, "logo": site.logo_id, "social_image": site.social_image_id,
    })
    return True
