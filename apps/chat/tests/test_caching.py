"""Recent stickers/GIFs are cached per user and dropped on every write."""

import json

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.chat.choices import MessageType, RoomType
from apps.chat.gifs import GIF_PREFIX
from apps.chat.models import Attachment, ChatRoom, DeletedMessage, Message, Participant


class RecentCacheTests(TestCase):
    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user(phone_number="+923000081001", password="x")
        self.friend = User.objects.create_user(phone_number="+923000081002", password="x")
        self.room = ChatRoom.objects.create(created_by=self.me, room_type=RoomType.PRIVATE)
        Participant.objects.create(room=self.room, user=self.me)
        Participant.objects.create(room=self.room, user=self.friend)
        self.client = APIClient()
        self.client.force_authenticate(self.me)

    def gif(self, url):
        payload = json.dumps({"mp4": url, "still": "", "width": 1, "height": 1})
        return Message.objects.create(room=self.room, sender=self.friend, content=GIF_PREFIX + payload)

    def sticker(self, name):
        message = Message.objects.create(room=self.room, sender=self.friend, message_type=MessageType.STICKER)
        Attachment.objects.create(
            message=message, file=ContentFile(b"x", name=name), file_name=name, mime_type="image/webp", file_size=len(name)
        )
        return message

    def gifs(self):
        return [item["mp4"] for item in self.client.get("/api/chat/gifs/recent/").data["results"]]

    def test_second_read_comes_from_cache(self):
        self.gif("https://media.giphy.com/a.mp4")
        self.gifs()
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(self.gifs(), ["https://media.giphy.com/a.mp4"])
        self.assertEqual(len(captured.captured_queries), 0)

    def test_new_gif_invalidates_for_both_people(self):
        self.gif("https://media.giphy.com/a.mp4")
        self.assertEqual(self.gifs(), ["https://media.giphy.com/a.mp4"])
        friend = APIClient()
        friend.force_authenticate(self.friend)
        friend.get("/api/chat/gifs/recent/")
        self.gif("https://media.giphy.com/b.mp4")
        self.assertEqual(self.gifs(), ["https://media.giphy.com/b.mp4", "https://media.giphy.com/a.mp4"])
        self.assertEqual(len(friend.get("/api/chat/gifs/recent/").data["results"]), 2)

    def test_delete_for_everyone_and_for_me_invalidate(self):
        first = self.gif("https://media.giphy.com/a.mp4")
        second = self.gif("https://media.giphy.com/b.mp4")
        self.assertEqual(len(self.gifs()), 2)
        first.is_deleted = True
        first.save()
        self.assertEqual(self.gifs(), ["https://media.giphy.com/b.mp4"])
        DeletedMessage.objects.create(message=second, user=self.me)
        self.assertEqual(self.gifs(), [])

    def test_stickers_and_leaving_the_chat(self):
        self.sticker("one.webp")
        self.assertEqual(len(self.client.get("/api/chat/stickers/recent/").data["results"]), 1)
        self.sticker("two.webp")
        self.assertEqual(len(self.client.get("/api/chat/stickers/recent/").data["results"]), 2)
        Participant.objects.filter(room=self.room, user=self.me).delete()
        self.assertEqual(self.client.get("/api/chat/stickers/recent/").data["results"], [])
