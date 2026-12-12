"""
Copy uploaded files from the server disk into object storage.

Run once after turning on USE_S3_MEDIA (the database already stores relative
paths like chat/attachments/<id>/photo.jpg, so nothing in the database
changes: the same names now resolve to the bucket). Safe to re-run: files
already in the bucket are skipped. The local copies are left in place; delete
the media volume yourself once everything works.

    docker compose -f docker-compose.prod.yml --env-file .env.prod run --rm web \\
        python manage.py move_media_to_storage --source /app/media
"""

import os

from django.core.files import File
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Copy local media files into the configured (object) storage."

    def add_arguments(self, parser):
        parser.add_argument("--source", default="/app/media", help="Local media folder.")
        parser.add_argument("--dry-run", action="store_true", help="Only count the files.")

    def handle(self, *args, source, dry_run, **options):
        if not os.path.isdir(source):
            raise CommandError(f"{source} is not a folder")
        if default_storage.__class__.__name__ == "FileSystemStorage" and not dry_run:
            raise CommandError("USE_S3_MEDIA is off: the target would be the same disk.")
        copied = skipped = 0
        for folder, _dirs, files in os.walk(source):
            for name in files:
                path = os.path.join(folder, name)
                relative = os.path.relpath(path, source).replace(os.sep, "/")
                if relative.startswith(".") or name == ".keep":
                    continue
                if default_storage.exists(relative):
                    skipped += 1
                    continue
                if not dry_run:
                    with open(path, "rb") as handle:
                        saved = default_storage.save(relative, File(handle))
                    if saved != relative:
                        raise CommandError(f"storage renamed {relative} to {saved}; stopping")
                copied += 1
        verb = "would copy" if dry_run else "copied"
        self.stdout.write(f"{verb} {copied} file(s), {skipped} already in storage")
