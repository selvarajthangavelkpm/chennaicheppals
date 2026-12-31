import json
import re
from pathlib import Path
from urllib.parse import urlencode

from django.urls import reverse

from .models import AuditEvent, Page, Product

SEED = json.loads((Path(__file__).parent / "seed_content.json").read_text(encoding="utf-8"))
STANDARD_FIELDS = {"title": 120, "body": 20000, "seo_title": 120, "seo_description": 160}
BRAND_CARD_COLOURS = {
    "brand1": "text-red-600",
    "brand2": "text-orange-500",
    "brand3": "text-rose-600",
    "brand4": "text-emerald-600",
    "brand5": "text-indigo-700",
    "brand6": "text-slate-900",
}
HERO_SLIDE_SLOTS = {f"slide_{number}": f"Slide {number}" for number in range(1, 5)}
PAGE_MEDIA = ("front", "interior", "card", *BRAND_CARD_COLOURS, *HERO_SLIDE_SLOTS)
SLIDESHOW_LABELS = {
    "en": {"label": "Homepage photos", "previous": "Previous photo", "next": "Next photo",
           "pause": "Pause", "play": "Play"},
    "ta": {"label": "முகப்புப் படங்கள்", "previous": "முந்தைய படம்", "next": "அடுத்த படம்",
           "pause": "இடைநிறுத்து", "play": "தொடங்கு"},
}
CALENDAR_COLORS = ["FFC107/003380", "0047AB/FFFFFF", "FF4500/FFFFFF", "1E3A8A/FFC107", "991B1B/FFFFFF", "0047AB/FFC107"]
PLACEHOLDERS = {
    "front": ("https://placehold.co/600x450/0047AB/FFFFFF?text=Shop+Front+View", "photo_front"),
    "interior": ("https://placehold.co/600x450/FF4500/FFFFFF?text=Inside+Collections", "photo_inside"),
    "card": ("https://placehold.co/900x500/FFC107/0047AB?text=Chennai+Cheppals+Visiting+Card", "visiting_card_title"),
}


def localized(content, lang):
    return {**content.get("en", {}), **{key: value for key, value in content.get(lang, {}).items() if value}}


def media_image(media, lang, preview=False):
    return {
        "url": reverse("private-media" if preview else "public-media", args=[media.pk]),
        "alt": (media.alt_ta if lang == "ta" else media.alt_en) or media.alt_en or media.alt_ta,
    }


def homepage_slides(photos, lang, preview):
    selected = [photos[slot] for slot in HERO_SLIDE_SLOTS if slot in photos]
    if not selected:
        selected = [photos[slot] for slot in ("front", "interior") if slot in photos]
        selected.extend(product.image for product in Product.published()[:len(HERO_SLIDE_SLOTS)])
    unique = {image.pk: image for image in selected}
    return [media_image(image, lang, preview) for image in list(unique.values())[:len(HERO_SLIDE_SLOTS)]]


def public_context(request, revision, settings, preview=False):
    lang = "ta" if request.GET.get("lang") == "ta" else "en"
    site = {**localized(settings.values, lang)}
    for key in ("phone", "whatsapp", "branch_phone", "map_url"):
        site[key] = settings.values[key]
    home = Page.objects.filter(slug="home").select_related("published_revision").first()
    home_revision = revision if revision.page.template == "home" else home.published_revision
    copy = localized(home_revision.content, lang)
    content = localized(revision.content, lang)
    photos = {asset.slot: asset.media for asset in home_revision.assets.select_related("media")}
    brands = [
        {
            "name": copy[f"{slot}_name"],
            "caption": copy[f"{slot}_caption"],
            "colour": colour,
            "image": media_image(photos[slot], lang, preview) if slot in photos else None,
            "show_plus": slot == "brand6",
        }
        for slot, colour in BRAND_CARD_COLOURS.items()
    ]
    images = {
        slot: media_image(photos[slot], lang, preview) if slot in photos
        else {"url": url, "alt": copy[label]}
        for slot, (url, label) in PLACEHOLDERS.items()
    }
    calendars = []
    for index, year in enumerate(home_revision.content.get("calendar_years", [])):
        slot = f"calendar_{year}"
        image = media_image(photos[slot], lang, preview) if slot in photos else {
            "url": f"https://placehold.co/300x400/{CALENDAR_COLORS[index % len(CALENDAR_COLORS)]}?text=Calendar+{year}",
            "alt": f"{year} " + ("காலண்டர்" if lang == "ta" else "Calendar"),
        }
        calendars.append({**image, "year": year})
    if calendars:
        first, last = calendars[0]["year"], calendars[-1]["year"]
        dates = str(first) if first == last else f"{first}–{last}"
        heading = re.sub(r" \([0-9]{4}(?:–[0-9]{4})?\)$", "", copy["cal_title"])
        copy["cal_title"] = f"{heading} ({dates})"
    elif "cal_title" in copy:
        copy["cal_title"] = ""
    nav_pages = [
        {"slug": page.slug, "title": localized(page.published_revision.content, lang).get("title", page.slug)}
        for page in Page.objects.filter(template="standard", archived_at__isnull=True, published_revision__isnull=False)
        .select_related("published_revision").order_by("slug")
    ]
    social = media_image(settings.social_image, lang)["url"] if settings.social_image_id else ""
    return {
        "lang": lang, "site": site, "copy": copy, "content": content, "calendars": calendars,
        "language_url": f"?lang={'en' if lang == 'ta' else 'ta'}", "switch_label": "English" if lang == "ta" else "தமிழ்",
        "title": content.get("seo_title") or content.get("title") or site["seo_title"],
        "description": content.get("seo_description") or site["seo_description"],
        "social_image": request.build_absolute_uri(social) if social else "https://placehold.co/1200x630/0047AB/FFFFFF?text=Chennai+Cheppals+Vanavasi",
        "logo": media_image(settings.logo, lang) if settings.logo_id else None,
        "hero": next((media_image(asset.media, lang, preview) for asset in revision.assets.select_related("media")
                      if asset.slot == "hero"), None),
        "images": images, "brands": brands, "nav_pages": nav_pages, "preview": preview,
        "hero_slides": homepage_slides(photos, lang, preview) if revision.page.template == "home" else [],
        "slideshow_labels": SLIDESHOW_LABELS[lang],
        "wa": {
            name: f'https://wa.me/{site["whatsapp"].lstrip("+")}?{urlencode({"text": copy[f"{name}_message"]})}'
            for name in ("header", "hero", "cat1", "cat2", "cat3", "cat4")
        },
    }


def audit(actor, action, item, **details):
    AuditEvent.objects.create(
        actor=actor, action=action, entity_type=item._meta.model_name, entity_id=item.pk, details=details
    )
