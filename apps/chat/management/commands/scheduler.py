"""
Background jobs for the ``scheduler`` container, in one long-running process
(no new Python process every few seconds):

* every 10 s: thumbnails for new photos and videos (apps/chat/thumbnails.py);
* every 5 min: delete disappeared messages and spent view once media
  (``purge_expired_messages``).

    python manage.py scheduler            # run forever
    python manage.py scheduler --once     # one round of each job, then exit
"""

import logging
import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.chat.management.commands.purge_expired_messages import Command as PurgeCommand
from apps.chat.thumbnails import make_pending_thumbnails

logger = logging.getLogger("mhtalk.scheduler")

THUMBNAIL_EVERY = 10
PURGE_EVERY = 300


class Command(BaseCommand):
    help = "Run MHTalk's background jobs (thumbnails, expiry purge)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run each job once and exit.")

    def handle(self, *args, **options):
        self.running = True
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        last_purge = 0.0
        while self.running:
            started = time.monotonic()
            self.safely("thumbnails", self.thumbnails)
            if options["once"] or started - last_purge >= PURGE_EVERY:
                self.safely("purge", lambda: PurgeCommand().handle())
                last_purge = started
            if options["once"]:
                break
            self.sleep(THUMBNAIL_EVERY - (time.monotonic() - started))

    def thumbnails(self):
        while True:
            made = make_pending_thumbnails()
            if made:
                logger.info("made %s thumbnails", made)
            if made < 25 or not self.running:  # caught up
                return

    def safely(self, name, job):
        close_old_connections()
        try:
            job()
        except Exception:  # one failing round must not stop the scheduler
            logger.exception("scheduler job %s failed", name)
        finally:
            close_old_connections()

    def sleep(self, seconds):
        end = time.monotonic() + max(0.0, seconds)
        while self.running and time.monotonic() < end:
            time.sleep(0.5)

    def stop(self, *_):
        self.running = False
