import re
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from PIL import Image, ImageOps

FORMATS = {
    "JPEG": ({".jpg", ".jpeg"}, ".jpg", "image/jpeg"),
    "PNG": ({".png"}, ".png", "image/png"),
    "WEBP": ({".webp"}, ".webp", "image/webp"),
}
MAX_BYTES = 8 * 1024 * 1024
MAX_EDGE = 8192
MAX_PIXELS = 16_000_000
SLIDE_UPLOAD_MIB = 32
SLIDE_MAX_EDGE = 12000
SLIDE_MAX_PIXELS = 50_000_000
SLIDE_OUTPUT_EDGE = 1920


def read_image(upload, *, for_slideshow=False):
    max_bytes = SLIDE_UPLOAD_MIB * 1024 * 1024 if for_slideshow else MAX_BYTES
    max_edge = SLIDE_MAX_EDGE if for_slideshow else MAX_EDGE
    max_pixels = SLIDE_MAX_PIXELS if for_slideshow else MAX_PIXELS
    if upload.size > max_bytes:
        raise ValidationError(f"The image must be at most {max_bytes // (1024 * 1024)} MiB.")
    name = upload.name.replace("\\", "/").rsplit("/", 1)[-1]
    extension = Path(name).suffix.lower()
    try:
        with Image.open(upload) as source:
            if source.format not in FORMATS or extension not in FORMATS[source.format][0]:
                raise ValidationError("Use a JPEG, PNG, or WebP file with the matching extension.")
            if max(source.size) > max_edge or source.width * source.height > max_pixels:
                raise ValidationError(
                    f"The image exceeds the {max_edge}-pixel edge or {max_pixels // 1_000_000} megapixel limit."
                )
            if getattr(source, "is_animated", False):
                raise ValidationError("Choose a still image.")
            image_format = "WEBP" if for_slideshow else source.format
            if for_slideshow:
                source.thumbnail((SLIDE_OUTPUT_EDGE, SLIDE_OUTPUT_EDGE), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(source)
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            image = image.convert("RGBA" if has_alpha and image_format != "JPEG" else "RGB")
            image.info.clear()
            output = BytesIO()
            if for_slideshow:
                image.save(output, format=image_format, quality=85)
            else:
                image.save(output, format=image_format)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValidationError("The image could not be decoded.") from error
    content = output.getvalue()
    if len(content) > MAX_BYTES:
        raise ValidationError("The processed image exceeds 8 MiB. Resize it and try again.")
    _, suffix, mime = FORMATS[image_format]
    path = settings.UPLOAD_DIR / f"{uuid4().hex}{suffix}"
    return path, content, {
        "storage_key": path.name, "original_name": name[:255], "mime_type": mime,
        "byte_size": len(content), "width": image.width, "height": image.height,
    }


@contextmanager
def persist_image(prepared):
    path, content, fields = prepared
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("xb")
    try:
        with handle:
            handle.write(content)
        yield fields
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def image_response(media):
    if not re.fullmatch(r"[a-f0-9]{32}\.(?:jpg|png|webp)", media.storage_key):
        raise Http404
    try:
        handle = (settings.UPLOAD_DIR / media.storage_key).open("rb")
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(handle, content_type=media.mime_type, filename=media.storage_key)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response
