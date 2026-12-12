"""
Upload paths with a fresh random folder per file.

A file URL then always means the same bytes, so it can be cached forever
("immutable") by browsers and the proxy, a re-uploaded profile photo never
shows the old picture from a cache, and names can't be guessed.
"""

import os
import uuid

from django.utils.deconstruct import deconstructible


@deconstructible
class UniquePath:
    def __init__(self, folder):
        self.folder = folder.strip("/")

    def __call__(self, instance, filename):
        name = os.path.basename(filename or "file")[-120:] or "file"
        return f"{self.folder}/{uuid.uuid4().hex}/{name}"

    def __eq__(self, other):
        return isinstance(other, UniquePath) and other.folder == self.folder
