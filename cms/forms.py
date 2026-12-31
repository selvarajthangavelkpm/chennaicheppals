import re
from urllib.parse import urlsplit

from django import forms

from .content import BRAND_CARD_COLOURS, HERO_SLIDE_SLOTS, PAGE_MEDIA, SEED, STANDARD_FIELDS
from .models import Media, Page, Product

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
PHONE_PATTERN = r"^\+[1-9][0-9]{7,14}$"
RESERVED_SLUGS = {"home", "admin", "media", "static", "pages"}
SHOP_PHOTO_SLOTS = {"front": "Shop front", "interior": "Shop interior"}
MAX_GALLERY_PHOTOS = 7


class LoginForm(forms.Form):
    username = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "username"}))
    password = forms.CharField(max_length=128, strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "current-password"}
    ))


class CreatePageForm(forms.Form):
    slug = forms.RegexField(SLUG_PATTERN, max_length=80, help_text="Use lowercase words separated by hyphens.")

    def clean_slug(self):
        slug = self.cleaned_data["slug"]
        if slug in RESERVED_SLUGS or Page.objects.filter(slug=slug).exists():
            raise forms.ValidationError("This page address is already in use.")
        return slug


class VersionForm(forms.Form):
    version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


def add_copy_fields(form, fields, initial):
    for lang, label in (("en", "English"), ("ta", "Tamil")):
        for key, limit in fields.items():
            widget = forms.Textarea(attrs={"rows": 4}) if limit >= 1000 else forms.TextInput()
            form.fields[f"{lang}_{key}"] = forms.CharField(
                label=f"{key.replace('_', ' ').capitalize()} ({label})",
                required=lang == "en", max_length=limit, widget=widget,
                initial=initial.get(lang, {}).get(key, ""),
            )


def add_media_fields(form, slots, initial):
    for slot in slots:
        form.fields[f"media_{slot}"] = forms.ModelChoiceField(
            Media.objects.filter(deleted_at__isnull=True).order_by("original_name", "pk"),
            required=False, initial=initial.get(slot), label=slot.replace("_", " ").capitalize(),
        )


class PageForm(VersionForm):
    def __init__(self, *args, page, revision, **kwargs):
        super().__init__(*args, **kwargs)
        self.page = page
        content = revision.content if revision else {}
        self.initial["version"] = revision.number if revision else 0
        if page.template == "home":
            self.copy_fields = {key: 1200 if key.endswith(("_desc", "_subtitle", "_message")) else 160
                                for key in SEED["home"]["en"]}
            self.fields["calendar_years"] = forms.CharField(
                initial=", ".join(map(str, content.get("calendar_years", []))),
                max_length=140, required=False, help_text="Up to 20 years, separated by commas.",
            )
            raw_years = self.data.get("calendar_years", "") if self.is_bound else self.fields["calendar_years"].initial
            slot_years = dict.fromkeys(re.findall(r"(?<!\d)\d{4}(?!\d)", raw_years[:140]))
            self.slots = [*PAGE_MEDIA, *(f"calendar_{year}" for year in list(slot_years)[:20])]
        else:
            self.copy_fields = STANDARD_FIELDS
            self.slots = ["hero"]
        add_copy_fields(self, self.copy_fields, content)
        if page.template == "standard":
            for lang in ("en", "ta"):
                self.fields[f"{lang}_seo_title"].required = False
                self.fields[f"{lang}_seo_description"].required = False
                self.fields[f"{lang}_title"].required = False
                self.fields[f"{lang}_body"].required = False
        assets = dict(revision.assets.values_list("slot", "media_id")) if revision else {}
        add_media_fields(self, self.slots, assets)
        self.calendar_slots = [slot for slot in self.slots if slot.startswith("calendar_")]
        self.shop_photo_slots = SHOP_PHOTO_SLOTS if page.template == "home" else {}
        self.brand_photo_slots = {
            slot: content.get("en", {}).get(f"{slot}_name") or SEED["home"]["en"][f"{slot}_name"]
            for slot in self.slots if slot in BRAND_CARD_COLOURS
        }
        self.slideshow_slots = HERO_SLIDE_SLOTS if page.template == "home" else {}
        photo_names = {**self.shop_photo_slots, **self.brand_photo_slots, **self.slideshow_slots}
        self.upload_slots = [*photo_names, *self.calendar_slots]
        for slot in self.upload_slots:
            name = photo_names.get(slot) or f"{slot.split('_', 1)[1]} calendar"
            self.fields[f"media_{slot}"].label = "Choose from the media library"
            self.fields[f"upload_{slot}"] = forms.FileField(
                label=f"Upload {name} image",
                required=False,
                widget=forms.FileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
            )

    def shop_photo_fields(self):
        return [
            (label, self[f"media_{slot}"], self[f"upload_{slot}"])
            for slot, label in self.shop_photo_slots.items()
        ]

    def brand_photo_fields(self):
        return [
            (label, self[f"media_{slot}"], self[f"upload_{slot}"])
            for slot, label in self.brand_photo_slots.items()
        ]

    def slideshow_fields(self):
        return [
            (label, self[f"media_{slot}"], self[f"upload_{slot}"])
            for slot, label in self.slideshow_slots.items()
        ]

    def calendar_fields(self):
        return [
            (slot.split("_", 1)[1], self[f"media_{slot}"], self[f"upload_{slot}"])
            for slot in self.calendar_slots
        ]

    def other_fields(self):
        image_fields = {"calendar_years"}
        for slot in self.upload_slots:
            image_fields.update((f"media_{slot}", f"upload_{slot}"))
        return [field for field in self.visible_fields() if field.name not in image_fields]

    def clean_calendar_years(self):
        raw = self.cleaned_data["calendar_years"]
        parts = [part.strip() for part in raw.split(",")] if raw else []
        if (len(parts) > 20 or len(set(parts)) != len(parts)
                or any(not re.fullmatch(r"[1-9][0-9]{3}", part) for part in parts)):
            raise forms.ValidationError("Enter up to 20 distinct four-digit years.")
        return sorted(map(int, parts))

    def clean(self):
        cleaned = super().clean()
        for slot in self.slots:
            media = cleaned.get(f"media_{slot}")
            if media and not cleaned.get(f"upload_{slot}") and not (media.alt_en and media.alt_ta):
                self.add_error(f"media_{slot}", "Add English and Tamil alt text in the media library.")
        return cleaned

    def content(self):
        content = {
            lang: {key: self.cleaned_data[f"{lang}_{key}"] for key in self.copy_fields}
            for lang in ("en", "ta")
        }
        if self.page.template == "home":
            content["calendar_years"] = self.cleaned_data["calendar_years"]
        return content

    def assets(self):
        return {
            slot: self.cleaned_data[f"media_{slot}"]
            for slot in self.slots
            if self.cleaned_data[f"media_{slot}"] and not self.cleaned_data.get(f"upload_{slot}")
        }


class SettingsForm(VersionForm):
    phone = forms.RegexField(PHONE_PATTERN, max_length=16, help_text="Include country code, for example +91.")
    whatsapp = forms.RegexField(PHONE_PATTERN, max_length=16)
    branch_phone = forms.RegexField(PHONE_PATTERN, max_length=16)
    map_url = forms.URLField(
        label="Google Maps link",
        max_length=2048,
        assume_scheme="https",
        widget=forms.TextInput(attrs={"inputmode": "url", "spellcheck": "false"}),
        help_text="Paste the link from Google Maps. HTTPS is added if you leave it out.",
    )
    copy_fields = {"brand_name": 120, "brand_sub": 160, "footer_brand": 120,
                   "address": 500, "seo_title": 120, "seo_description": 160}

    def __init__(self, *args, site, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.update({**site.values, "version": site.version})
        add_copy_fields(self, self.copy_fields, site.values)
        add_media_fields(self, ("logo", "social_image"), {
            "logo": site.logo_id, "social_image": site.social_image_id,
        })
        self.fields["media_logo"].help_text = "Shown in the site's header and footer."
        self.fields["media_social_image"].help_text = "Used in the preview when someone shares a link to the site."

    def clean_map_url(self):
        value = self.cleaned_data["map_url"]
        parsed = urlsplit(value)
        hosts = {"google.com", "www.google.com", "maps.google.com", "maps.app.goo.gl"}
        if (parsed.scheme != "https" or parsed.netloc.lower() not in hosts
                or (parsed.hostname in {"google.com", "www.google.com"} and not parsed.path.startswith("/maps"))):
            raise forms.ValidationError("Enter an HTTPS Google Maps link.")
        return value

    def clean_media_logo(self):
        logo = self.cleaned_data["media_logo"]
        if logo and not (logo.alt_en and logo.alt_ta):
            raise forms.ValidationError("Add English and Tamil alt text in the media library.")
        return logo

    def values(self):
        return {
            **{field: self.cleaned_data[field] for field in ("phone", "whatsapp", "branch_phone", "map_url")},
            **{lang: {key: self.cleaned_data[f"{lang}_{key}"] for key in self.copy_fields} for lang in ("en", "ta")},
        }


class MediaForm(forms.ModelForm):
    class Meta:
        model = Media
        fields = ("alt_en", "alt_ta")


class UploadForm(MediaForm):
    file = forms.FileField(widget=forms.FileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}))


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class GalleryUploadField(forms.FileField):
    def clean(self, data, initial=None):
        if not data:
            return []
        if len(data) > MAX_GALLERY_PHOTOS:
            raise forms.ValidationError(f"Select up to {MAX_GALLERY_PHOTOS} additional photos.")
        clean_file = super().clean
        return [clean_file(file) for file in data]


class ProductForm(forms.ModelForm):
    selected_image = forms.ModelChoiceField(
        Media.objects.filter(deleted_at__isnull=True).order_by("original_name", "pk"),
        label="Choose a cover photo from the media library", required=False,
    )
    upload = forms.FileField(
        label="Upload a cover photo", required=False,
        widget=forms.FileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
        help_text="JPG, PNG, or WebP up to 8 MiB. A new upload replaces the selected photo.",
    )
    gallery_uploads = GalleryUploadField(
        label="Upload more product photos", required=False,
        widget=MultipleImageInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
        help_text="Select multiple JPG, PNG, or WebP images, up to 8 MiB each.",
    )
    remove_photos = forms.ModelMultipleChoiceField(
        queryset=Media.objects.none(), widget=forms.CheckboxSelectMultiple, required=False,
        label="Remove photos from this product",
    )
    mrp = forms.DecimalField(label="MRP (₹)", min_value=0, max_digits=10, decimal_places=2, required=False)
    shop_price = forms.DecimalField(label="Shop price (₹)", min_value=0, max_digits=10, decimal_places=2, required=False)
    size_options = forms.CharField(
        label="Size options", max_length=900, required=False,
        help_text="Separate sizes with commas. For example: UK 6, UK 7, UK 8.",
    )
    unavailable_sizes = forms.CharField(
        label="Unavailable sizes", max_length=900, required=False,
        help_text="List sizes that are out of stock. Other listed sizes are available unless the whole product is out of stock.",
    )
    version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    intent = forms.ChoiceField(choices=[("save", "Save"), ("publish", "Publish")], widget=forms.HiddenInput)

    class Meta:
        model = Product
        fields = (
            "name_en", "name_ta", "brand", "colour", "audience", "variant_group",
            "description_en", "description_ta", "mrp", "shop_price", "stock", "size_details",
        )
        labels = {
            "name_en": "Product name (English)", "name_ta": "Product name (Tamil)",
            "description_en": "Description (English)", "description_ta": "Description (Tamil)",
            "stock": "Stock availability", "size_details": "Size guide and fit notes",
        }
        help_texts = {
            "variant_group": "Use the same code for versions of one product, for example daily-sandal-1030. Each version keeps its own photos, prices and sizes.",
            "size_details": "Shown in the Size guide on the product page.",
        }
        widgets = {
            "description_en": forms.Textarea(attrs={"rows": 4}),
            "description_ta": forms.Textarea(attrs={"rows": 4}),
            "size_details": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.update(version=self.instance.version, selected_image=self.instance.image_id)
        self.initial["size_options"] = ", ".join(size["label"] for size in self.instance.sizes)
        self.initial["unavailable_sizes"] = ", ".join(size["label"] for size in self.instance.sizes if not size["available"])
        self.gallery = list(self.instance.extra_photos.select_related("media")) if self.instance.pk else []
        if self.gallery:
            self.fields["remove_photos"].queryset = Media.objects.filter(pk__in=[photo.media_id for photo in self.gallery])
        else:
            self.fields.pop("remove_photos")
        self.order_fields([
            *self.Meta.fields, "size_options", "unavailable_sizes",
            "selected_image", "upload", "gallery_uploads", "remove_photos",
        ])

    def clean_variant_group(self):
        return self.cleaned_data["variant_group"].lower()

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("selected_image") and not cleaned.get("upload") and "upload" not in self.errors:
            self.add_error("upload", "Upload a photo or select one from the media library.")
        mrp, price = cleaned.get("mrp"), cleaned.get("shop_price")
        if mrp is not None and price is not None and price > mrp:
            self.add_error("shop_price", "Shop price must be at or below MRP.")
        removed = cleaned.get("remove_photos", ())
        if len(self.gallery) - len(removed) + len(cleaned.get("gallery_uploads", ())) > MAX_GALLERY_PHOTOS:
            self.add_error("gallery_uploads", f"Keep up to {MAX_GALLERY_PHOTOS} additional photos.")
        sizes = self.split_sizes(cleaned.get("size_options", ""))
        keys = {label.casefold() for label in sizes}
        unavailable = {label.casefold() for label in self.split_sizes(cleaned.get("unavailable_sizes", ""))}
        if len(sizes) > 30 or len(keys) != len(sizes) or any(len(label) > 28 for label in sizes):
            self.add_error("size_options", "Enter up to 30 unique sizes, each at most 28 characters.")
        if unavailable - keys:
            self.add_error("unavailable_sizes", "Unavailable sizes must also appear in Size options.")
        cleaned["sizes"] = [{"label": label, "available": label.casefold() not in unavailable} for label in sizes]
        return cleaned

    @staticmethod
    def split_sizes(text):
        return [label.strip() for label in re.split(r"[,\n]", text) if label.strip()]
