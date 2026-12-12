"""
Thumbnails for photos and videos (chat attachments and statuses).

Made in the background by ``manage.py scheduler`` (a few seconds after the
upload), never during the upload request: a big photo or video never slows
down sending. A thumbnail is a WebP of at most 480 px; a video's comes from
its frame at 0.5 s (ffmpeg). Works with the local disk and with object
storage (the file is read through Django's storage API). View once media
never gets a thumbnail.
"""

import io
import logging
import os
import shutil
import subprocess
import tempfile

from django.core.files.base import ContentFile

logger = logging.getLogger(__name__)

MAX_SIDE = 480
QUALITY = 70
BATCH = 25


def _webp_from_image_bytes(data):
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        image.save(out, "WEBP", quality=QUALITY, method=4)
        return out.getvalue()


def _frame_from_video(field_file):
    """JPEG bytes of the frame at 0.5 s (or the first frame), via ffmpeg."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not installed")
    workdir = tempfile.mkdtemp(prefix="thumb-")
    try:
        source = os.path.join(workdir, "in")
        with field_file.open("rb") as handle, open(source, "wb") as out:
            shutil.copyfileobj(handle, out, length=1024 * 1024)
        target = os.path.join(workdir, "frame.jpg")
        for seek in ("0.5", "0"):
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-ss", seek, "-i", source, "-frames:v", "1", "-q:v", "4", target],
                check=False,
                timeout=60,
                capture_output=True,
            )
            if os.path.exists(target) and os.path.getsize(target) > 0:
                with open(target, "rb") as frame:
                    return frame.read()
        raise RuntimeError("no frame")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def make_thumbnail(field_file, mime_type):
    """WebP bytes for a stored photo or video, or None for other files."""
    mime_type = (mime_type or "").lower()
    if mime_type.startswith("image/"):
        with field_file.open("rb") as handle:
            return _webp_from_image_bytes(handle.read())
    if mime_type.startswith("video/"):
        return _webp_from_image_bytes(_frame_from_video(field_file))
    return None


def _process(obj, field_file, mime_type):
    try:
        data = make_thumbnail(field_file, mime_type)
    except Exception as exc:  # damaged file, missing ffmpeg...
        logger.warning("thumbnail failed for %s #%s: %s", obj.__class__.__name__, obj.pk, exc)
        data = None
    if data:
        obj.thumbnail.save("thumb.webp", ContentFile(data), save=False)
        obj.save(update_fields=["thumbnail"])
        return True
    obj.thumbnail_failed = True
    obj.save(update_fields=["thumbnail_failed"])
    return False


def make_pending_thumbnails(batch=BATCH):
    """Thumbnail up to ``batch`` new photos/videos. Returns how many were made."""
    from django.db.models import Q

    from apps.status.models import Status

    from .models import Attachment

    made = 0
    visual = Q(mime_type__startswith="image/") | Q(mime_type__startswith="video/")
    attachments = (
        Attachment.objects.filter(visual, thumbnail="", thumbnail_failed=False, message__is_view_once=False)
        .exclude(file="")
        .exclude(mime_type__in=("image/gif", "image/svg+xml"))
        .order_by("-id")[:batch]
    )
    for attachment in attachments:
        made += _process(attachment, attachment.file, attachment.mime_type)
    statuses = (
        Status.objects.filter(thumbnail="", thumbnail_failed=False, status_type__in=("IMAGE", "VIDEO"))
        .exclude(media="")
        .exclude(media__isnull=True)
        .order_by("-id")[:batch]
    )
    for status_obj in statuses:
        mime = "video/mp4" if status_obj.status_type == "VIDEO" else "image/jpeg"
        made += _process(status_obj, status_obj.media, mime)
    return made
