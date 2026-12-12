"""Small but real media files for upload tests (uploads are checked by content)."""

import io

from PIL import Image


def png_bytes(size=(2, 2), color=(0, 128, 255)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


PNG = png_bytes()
# EBML header of a WebM file: what the browser's voice recorder produces.
WEBM = b"\x1aE\xdf\xa3\x9fB\x86\x81\x01B\xf7\x81\x01B\xf2\x81\x04B\xf3\x81\x08B\x82\x84webm" + b"\x00" * 64
