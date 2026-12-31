import re
from contextlib import ExitStack

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST, require_safe

from .auth import private
from .content import audit, media_image, public_context
from .forms import ProductForm, VersionForm
from .media import persist_image, read_image
from .models import Media, Page, Product, ProductPhoto, SiteSettings

LABELS = {
    "en": {
        "title": "Products", "browse": "Browse all products", "back": "All products",
        "empty": "No products have been published yet. Check back soon.",
        "previous": "Previous", "next": "Next", "pagination": "Product pages",
        "mrp": "MRP", "shop_price": "Shop price", "size_options": "Sizes",
        "available": "Available", "unavailable": "Unavailable",
        "stock_available": "In stock", "stock_unavailable": "Out of stock",
        "colour": "Colour", "audience": "For", "size_guide": "Size guide",
        "audience_men": "Men", "audience_women": "Women", "audience_kids": "Kids", "audience_unisex": "Unisex",
    },
    "ta": {
        "title": "பொருட்கள்", "browse": "அனைத்துப் பொருட்களையும் பார்க்க", "back": "அனைத்துப் பொருட்கள்",
        "empty": "இதுவரை எந்தப் பொருட்களும் வெளியிடப்படவில்லை. மீண்டும் வருக.",
        "previous": "முந்தையது", "next": "அடுத்தது", "pagination": "பொருட்களின் பக்கங்கள்",
        "mrp": "அதிகபட்ச சில்லறை விலை", "shop_price": "கடை விலை", "size_options": "அளவுகள்",
        "available": "கிடைக்கும்", "unavailable": "கிடைக்கவில்லை",
        "stock_available": "இருப்பில் உள்ளது", "stock_unavailable": "இருப்பில் இல்லை",
        "colour": "நிறம்", "audience": "யாருக்கு", "size_guide": "அளவு வழிகாட்டி",
        "audience_men": "ஆண்கள்", "audience_women": "பெண்கள்", "audience_kids": "குழந்தைகள்", "audience_unisex": "அனைவருக்கும்",
    },
}


def product_card(product, lang):
    tamil = lang == "ta"
    name = (product.name_ta if tamil else "") or product.name_en
    brand = product.brand.strip()
    display_name = name
    if brand:
        without_brand = re.sub(rf"^{re.escape(brand)}[\s:–—-]+", "", name, flags=re.IGNORECASE)
        display_name = without_brand or name
    return {
        "id": product.pk,
        "name": name,
        "display_name": display_name,
        "brand": brand,
        "description": (product.description_ta if tamil else "") or product.description_en,
        "image": media_image(product.image, lang),
        "mrp": product.mrp,
        "shop_price": product.shop_price,
        "stock_label": LABELS[lang].get(f"stock_{product.stock}", ""),
        "out_of_stock": product.stock == Product.Stock.UNAVAILABLE,
    }


def catalog_context(request):
    home = get_object_or_404(
        Page.objects.select_related("published_revision"),
        slug="home", archived_at__isnull=True, published_revision__isnull=False,
    )
    site = SiteSettings.objects.select_related("logo", "social_image").get(pk=1)
    context = public_context(request, home.published_revision, site)
    context["catalog_labels"] = LABELS[context["lang"]]
    return context


@require_safe
def catalog(request):
    context = catalog_context(request)
    page = Paginator(Product.published(), 24).get_page(request.GET.get("page"))
    context.update(
        title=f'{context["catalog_labels"]["title"]} | {context["site"]["brand_name"]}',
        products=[product_card(product, context["lang"]) for product in page],
        catalog_page=page,
    )
    return render(request, "products/catalog.html", context)


@require_safe
def product_detail(request, pk):
    product = get_object_or_404(Product.published(), pk=pk)
    context = catalog_context(request)
    lang = context["lang"]
    card = product_card(product, lang)
    card["photos"] = [
        media_image(photo.media, lang)
        for photo in product.extra_photos.exclude(media_id=product.image_id).select_related("media")
    ]
    card["colours"], card["audiences"] = product_options(product, lang)
    card["colour"] = product.colour
    card["audience"] = LABELS[lang].get(f"audience_{product.audience}", "")
    card["size_details"] = product.size_details
    card["sizes"] = [
        {"label": size["label"], "available": size["available"] and not card["out_of_stock"]}
        for size in product.sizes
    ]
    context.update(
        title=f'{card["name"]} | {context["site"]["brand_name"]}',
        description=card["description"][:160] or context["description"],
        social_image=request.build_absolute_uri(card["image"]["url"]),
        product=card,
    )
    return render(request, "products/detail.html", context)


def product_options(product, lang):
    variants = [product]
    if product.variant_group:
        variants += list(Product.published().filter(variant_group=product.variant_group).exclude(pk=product.pk))

    colours = {}
    audiences = {}
    current_colour = product.colour.casefold()
    # The current item wins for its own options. Other audiences prefer a matching colour.
    for variant in variants:
        colour = variant.colour.casefold()
        if colour and variant.audience == product.audience:
            colours.setdefault(colour, {
                "id": variant.pk, "label": variant.colour, "image": media_image(variant.image, lang),
                "selected": colour == current_colour,
            })
    for variant in sorted(variants, key=lambda item: item.colour.casefold() != current_colour):
        label = LABELS[lang].get(f"audience_{variant.audience}")
        if label:
            audiences.setdefault(variant.audience, {
                "id": variant.pk, "label": label, "selected": variant.audience == product.audience,
            })
    return colours.values(), audiences.values()


@private
@require_GET
def admin_products(request):
    items = Product.objects.select_related("image").order_by("-updated_at", "-pk")
    page = Paginator(items, 30).get_page(request.GET.get("page"))
    return render(request, "cms/products.html", {"items": page, "catalog_page": page})


class ProductConflict(Exception):
    pass


@private
@require_http_methods(["GET", "POST"])
def product_edit(request, pk=None):
    product = get_object_or_404(Product.objects.select_related("image"), pk=pk) if pk else None
    is_post = request.method == "POST"
    form = ProductForm(request.POST, request.FILES, instance=product) if is_post else ProductForm(instance=product)
    status = 400 if is_post else 200
    if is_post and form.is_valid():
        data = form.cleaned_data
        try:
            cover = read_image(data["upload"]) if data["upload"] else None
        except ValidationError as error:
            form.add_error("upload", error)
        try:
            gallery = [read_image(upload) for upload in data["gallery_uploads"]]
        except ValidationError as error:
            form.add_error("gallery_uploads", error)
        if not form.errors:
            try:
                result = save_product(pk, data, cover, gallery, request.user)
            except ProductConflict as error:
                if product:
                    product.refresh_from_db()
                form.add_error(None, str(error))
                status = 409
            else:
                return redirect("product-edit", pk=result.pk)
    return render(request, "cms/product_edit.html", {"product": product, "form": form}, status=status)


def save_product(pk, data, cover, gallery, actor):
    with ExitStack() as files, transaction.atomic():
        product = get_object_or_404(Product, pk=pk) if pk else Product()
        if data["version"] != (product.version if pk else 0):
            raise ProductConflict("This product changed. Reload the page before saving again.")
        if cover:
            image = store_product_image(files, cover, data, actor)
        else:
            image = Media.objects.filter(pk=data["selected_image"].pk, deleted_at__isnull=True).first()
            if image is None:
                raise ProductConflict("The selected photo was removed. Choose another photo.")
        previous_status = product.status if pk else ""
        for field in (*ProductForm.Meta.fields, "sizes"):
            setattr(product, field, data[field])
        product.image = image
        product.updated_by = actor
        product.version += 1
        if data["intent"] == "publish" and product.status != Product.Status.PUBLISHED:
            product.status = Product.Status.PUBLISHED
            product.published_at = timezone.now()
        product.save()
        removed = data.get("remove_photos", ())
        if removed:
            product.extra_photos.filter(media__in=removed).delete()
        for prepared in gallery:
            extra_image = store_product_image(files, prepared, data, actor)
            ProductPhoto.objects.create(product=product, media=extra_image)
        action = "edit" if pk else "create"
        if product.status == Product.Status.PUBLISHED and previous_status != product.status:
            action = "publish"
        audit(actor, action, product, before_status=previous_status, status=product.status, image=image.pk)
    return product


def store_product_image(files, prepared, data, actor):
    image = Media.objects.create(
        **files.enter_context(persist_image(prepared)),
        alt_en=data["name_en"], alt_ta=data["name_ta"] or data["name_en"],
        created_by=actor, updated_by=actor,
    )
    audit(actor, "upload", image)
    return image


@private
@require_POST
def product_hide(request, pk):
    version = VersionForm(request.POST)
    with transaction.atomic():
        product = get_object_or_404(Product.objects.select_related("image"), pk=pk)
        if not version.is_valid() or product.version != version.cleaned_data["version"]:
            return render(request, "cms/product_edit.html", {
                "product": product, "form": ProductForm(instance=product),
                "error": "This product changed. Review the current version before hiding it.",
            }, status=409)
        if product.status == Product.Status.PUBLISHED:
            product.status = Product.Status.HIDDEN
            product.version += 1
            product.updated_by = request.user
            product.save(update_fields=["status", "version", "updated_by", "updated_at"])
            audit(request.user, "hide", product, status=product.status)
    return redirect("product-edit", pk=pk)
