"""Upload type/size checks by content, unique paths and background thumbnails."""

import shutil
import subprocess
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework import serializers
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.chat.choices import RoomType
from apps.chat.media import AUDIO, DOCUMENT, IMAGE, VIDEO, sniff, validate_upload
from apps.chat.models import Attachment, ChatRoom, Message, Participant
from apps.chat.tests.files import PNG, WEBM
from apps.chat.thumbnails import make_pending_thumbnails

MEDIA = tempfile.mkdtemp(prefix="mhtalk-media-test-")


def upload(name, data, content_type="application/octet-stream"):
    return SimpleUploadedFile(name, data, content_type=content_type)


class SniffAndLimitTests(TestCase):
    def test_real_type_wins_over_the_name_and_content_type(self):
        self.assertEqual(sniff(PNG[:64])[0], IMAGE)
        self.assertEqual(sniff(WEBM[:64])[0], VIDEO)
        self.assertEqual(sniff(b"%PDF-1.7 ...")[0], DOCUMENT)
        self.assertEqual(sniff(b"OggS\x00\x02")[0], AUDIO)
        # A web page renamed to .png and sent as image/png is refused.
        with self.assertRaises(serializers.ValidationError):
            validate_upload(upload("cat.png", b"<html><script>alert(1)</script>", "image/png"), IMAGE)
        # An .exe is refused even as a "document".
        with self.assertRaises(serializers.ValidationError):
            validate_upload(upload("report.pdf", b"MZ\x90\x00" + b"\x00" * 60, "application/pdf"), DOCUMENT)
        # A damaged image (PNG header, no picture) is refused.
        with self.assertRaises(serializers.ValidationError):
            validate_upload(upload("x.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png"), IMAGE)
        self.assertEqual(validate_upload(upload("p.png", PNG, "image/png"), IMAGE), IMAGE)
        self.assertEqual(validate_upload(upload("notes.txt", b"hello", "text/plain"), DOCUMENT), DOCUMENT)

    @override_settings(MEDIA_MAX_IMAGE_MB=0)
    def test_size_limit_per_kind(self):
        with self.assertRaisesMessage(serializers.ValidationError, "Maximum size"):
            validate_upload(upload("p.png", PNG, "image/png"), IMAGE)


@override_settings(MEDIA_ROOT=MEDIA)
class ThumbnailTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.me = User.objects.create_user(phone_number="+923000098001", password="x")
        self.room = ChatRoom.objects.create(created_by=self.me, room_type=RoomType.GROUP, name="G")
        Participant.objects.create(room=self.room, user=self.me)
        self.client = APIClient()
        self.client.force_authenticate(self.me)

    def send_photo(self, view_once=False):
        from apps.chat.tests.files import png_bytes

        response = self.client.post(
            "/api/chat/messages/upload/",
            {
                "room": self.room.id,
                "message_type": "IMAGE",
                "file": upload("holiday.png", png_bytes((1600, 900)), "image/png"),
                **({"view_once": "true"} if view_once else {}),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        return Attachment.objects.get(message_id=response.data["data"]["id"])

    def test_photo_gets_a_small_webp_thumbnail_and_a_unique_path(self):
        attachment = self.send_photo()
        self.assertRegex(attachment.file.name, r"^chat/attachments/[0-9a-f]{32}/holiday\.png$")
        self.assertEqual(attachment.file_name, "holiday.png")
        self.assertFalse(attachment.thumbnail)
        self.assertEqual(make_pending_thumbnails(), 1)
        attachment.refresh_from_db()
        from PIL import Image

        with attachment.thumbnail.open("rb") as handle, Image.open(handle) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(max(image.size), 480)
        data = self.client.get(f"/api/chat/rooms/{self.room.id}/messages/").data
        self.assertTrue(data[-1]["attachments"][0]["thumbnail"].endswith(".webp"))
        self.assertEqual(make_pending_thumbnails(), 0)  # nothing left to do

    def test_view_once_never_gets_a_thumbnail(self):
        attachment = self.send_photo(view_once=True)
        self.assertEqual(make_pending_thumbnails(), 0)
        attachment.refresh_from_db()
        self.assertFalse(attachment.thumbnail)

    def test_damaged_file_is_marked_and_not_retried(self):
        message = Message.objects.create(room=self.room, sender=self.me, message_type="IMAGE")
        attachment = Attachment.objects.create(
            message=message, file=ContentFile(b"not really", name="bad.png"), mime_type="image/png"
        )
        self.assertEqual(make_pending_thumbnails(), 0)
        attachment.refresh_from_db()
        self.assertTrue(attachment.thumbnail_failed)

    def test_video_thumbnail_from_a_frame(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        path = Path(MEDIA) / "clip.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=10", "-t", "1",
             "-pix_fmt", "yuv420p", str(path)],
            check=True,
        )
        message = Message.objects.create(room=self.room, sender=self.me, message_type="VIDEO")
        attachment = Attachment.objects.create(
            message=message, file=ContentFile(path.read_bytes(), name="clip.mp4"), mime_type="video/mp4"
        )
        self.assertEqual(make_pending_thumbnails(), 1)
        attachment.refresh_from_db()
        self.assertTrue(attachment.thumbnail.name.endswith(".webp"))

    def test_scheduler_runs_one_round(self):
        self.send_photo()
        # The real scheduler closes stale DB connections between rounds; inside
        # a test transaction that would close the test's own connection.
        with mock.patch("apps.chat.management.commands.scheduler.close_old_connections"):
            call_command("scheduler", "--once", stdout=StringIO())
        self.assertTrue(Attachment.objects.get().thumbnail)
