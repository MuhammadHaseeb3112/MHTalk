"""
Upload rules for photos, videos, voice notes, documents and status media.

The browser's ``Content-Type`` is whatever the client says, so the real type
is read from the file's first bytes ("magic numbers"). A photo must really be
a photo (and Pillow must be able to open it), a voice note must really be
audio, and so on. Sizes are limited per kind:

    MEDIA_MAX_IMAGE_MB    16   photos, stickers, profile / group pictures
    MEDIA_MAX_VIDEO_MB   100   videos (chat and status)
    MEDIA_MAX_AUDIO_MB    25   voice notes and audio files
    CHAT_MAX_UPLOAD_MB   100   documents

Executables and web pages are refused whatever their name says.
"""

from django.conf import settings
from rest_framework import serializers

HEAD_BYTES = 64

IMAGE, VIDEO, AUDIO, DOCUMENT = "image", "video", "audio", "document"

# Formats a browser can run as a page or a program: never accepted.
DANGEROUS_SIGNATURES = (b"MZ", b"\x7fELF", b"#!", b"<!DOCTYPE html", b"<html", b"<script", b"<?php")


def sniff(head):
    """Return (kind, label) for the first bytes of a file, or (None, None)."""
    if head.startswith(b"\xff\xd8\xff"):
        return IMAGE, "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return IMAGE, "png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return IMAGE, "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return IMAGE, "webp"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"avif"):
            return IMAGE, "heif"
        if brand in (b"M4A ", b"M4B "):
            return AUDIO, "m4a"
        return VIDEO, "mp4"  # isom, mp42, qt (mov), 3gp...
    if head.startswith(b"\x1aE\xdf\xa3"):
        # WebM/Matroska carries both: recorded voice notes are audio-only WebM.
        return VIDEO, "webm"
    if head.startswith(b"OggS"):
        return AUDIO, "ogg"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return AUDIO, "mp3"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return AUDIO, "wav"
    if head.startswith(b"fLaC"):
        return AUDIO, "flac"
    if head[:2] == b"\xff\xf1" or head[:2] == b"\xff\xf9":
        return AUDIO, "aac"
    if head.startswith(b"%PDF"):
        return DOCUMENT, "pdf"
    return None, None


def _read_head(upload):
    position = upload.tell() if hasattr(upload, "tell") else 0
    upload.seek(0)
    head = upload.read(HEAD_BYTES)
    upload.seek(position)
    return head if isinstance(head, bytes) else bytes(head or b"")


def limit_mb(kind):
    return {
        IMAGE: getattr(settings, "MEDIA_MAX_IMAGE_MB", 16),
        VIDEO: getattr(settings, "MEDIA_MAX_VIDEO_MB", 100),
        AUDIO: getattr(settings, "MEDIA_MAX_AUDIO_MB", 25),
    }.get(kind, getattr(settings, "CHAT_MAX_UPLOAD_MB", 100))


def validate_upload(upload, expected, field_label="file"):
    """
    Check an uploaded file against what it should be. ``expected`` is one of
    IMAGE, VIDEO, AUDIO, DOCUMENT, or a tuple of them. Returns the detected
    kind. Raises ``serializers.ValidationError`` with a friendly message.
    """
    expected = expected if isinstance(expected, tuple) else (expected,)
    size = getattr(upload, "size", 0) or 0
    if not size:
        raise serializers.ValidationError("The selected file is empty.")
    head = _read_head(upload)
    if head.lstrip()[:15].lower().startswith(tuple(sig.lower() for sig in DANGEROUS_SIGNATURES)):
        raise serializers.ValidationError("This file type is not allowed.")
    kind, label = sniff(head)
    if DOCUMENT in expected and kind not in expected:
        kind = DOCUMENT  # any other harmless file is fine as a document
    if kind not in expected:
        wanted = {IMAGE: "a photo", VIDEO: "a video", AUDIO: "an audio file", DOCUMENT: "a document"}
        raise serializers.ValidationError(f"This is not {' or '.join(wanted[item] for item in expected)}.")
    if size > limit_mb(kind) * 1024 * 1024:
        raise serializers.ValidationError(f"Maximum size for this file is {limit_mb(kind)} MB.")
    if kind == IMAGE and label != "heif":
        _check_image(upload)
    return kind


def _check_image(upload):
    """Pillow must be able to read it, and it must not be a decompression bomb."""
    from PIL import Image

    position = upload.tell()
    upload.seek(0)
    try:
        with Image.open(upload) as image:
            width, height = image.size
            if width * height > getattr(settings, "MEDIA_MAX_IMAGE_PIXELS", 50_000_000):
                raise serializers.ValidationError("This image is too large (too many pixels).")
            image.verify()
    except serializers.ValidationError:
        raise
    except Exception as exc:
        raise serializers.ValidationError("This image file is damaged or not supported.") from exc
    finally:
        upload.seek(position)
