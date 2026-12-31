from django.conf import settings
from django.db import models


class Page(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    template = models.CharField(max_length=8, choices=[("home", "Home"), ("standard", "Standard")])
    published_revision = models.ForeignKey(
        "PageRevision", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    def __str__(self):
        return self.slug


class PageRevision(models.Model):
    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name="revisions")
    number = models.PositiveIntegerField()
    content = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["page", "number"], name="page_revision_number")]


class Media(models.Model):
    storage_key = models.CharField(max_length=40, unique=True)
    original_name = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=32)
    byte_size = models.PositiveIntegerField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    alt_en = models.CharField(max_length=160, blank=True)
    alt_ta = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    deleted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.original_name


class Product(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        HIDDEN = "hidden", "Hidden"

    class Stock(models.TextChoices):
        UNSPECIFIED = "", "Not specified"
        AVAILABLE = "available", "In stock"
        UNAVAILABLE = "unavailable", "Out of stock"

    class Audience(models.TextChoices):
        MEN = "men", "Men"
        WOMEN = "women", "Women"
        KIDS = "kids", "Kids"
        UNISEX = "unisex", "Unisex"

    name_en = models.CharField(max_length=120)
    name_ta = models.CharField(max_length=120, blank=True)
    brand = models.CharField(max_length=80, blank=True)
    colour = models.CharField(max_length=50, blank=True)
    audience = models.CharField(max_length=6, choices=Audience.choices, blank=True)
    variant_group = models.SlugField(max_length=80, blank=True)
    description_en = models.TextField(max_length=2000, blank=True)
    description_ta = models.TextField(max_length=2000, blank=True)
    mrp = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    shop_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    stock = models.CharField(max_length=11, choices=Stock.choices, default=Stock.UNSPECIFIED, blank=True)
    size_details = models.TextField(max_length=1000, blank=True)
    sizes = models.JSONField(default=list, blank=True)
    image = models.ForeignKey(Media, on_delete=models.PROTECT, related_name="products")
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        indexes = [models.Index(fields=["status", "-published_at", "-id"], name="product_public_order")]

    @classmethod
    def published(cls):
        return cls.objects.filter(status=cls.Status.PUBLISHED).select_related("image").order_by("-published_at", "-pk")


class ProductPhoto(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="extra_photos")
    media = models.ForeignKey(Media, on_delete=models.PROTECT, related_name="product_photos")

    class Meta:
        ordering = ["pk"]
        constraints = [models.UniqueConstraint(fields=["product", "media"], name="product_photo_unique")]


class RevisionMedia(models.Model):
    revision = models.ForeignKey(PageRevision, on_delete=models.CASCADE, related_name="assets")
    slot = models.CharField(max_length=40)
    media = models.ForeignKey(Media, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["revision", "slot"], name="revision_media_slot")]


class SiteSettings(models.Model):
    values = models.JSONField()
    logo = models.ForeignKey(Media, null=True, on_delete=models.PROTECT, related_name="+")
    social_image = models.ForeignKey(Media, null=True, on_delete=models.PROTECT, related_name="+")
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name="one_site_settings_row")]


class AuditEvent(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=40)
    entity_type = models.CharField(max_length=24)
    entity_id = models.PositiveBigIntegerField()
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["entity_type", "entity_id", "created_at"], name="audit_entity_time")]


class LoginThrottle(models.Model):
    scope = models.CharField(max_length=8)
    key = models.CharField(max_length=150)
    window_started_at = models.DateTimeField(db_index=True)
    attempt_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["scope", "key"], name="login_scope_key")]
