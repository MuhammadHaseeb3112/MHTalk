"""
Messaging at scale: idempotent sends (even under a race), cursor pagination
of chat history, and the TURN fallback.
"""

from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.chat.choices import RoomType
from apps.chat.idempotency import create_once
from apps.chat.models import ChatRoom, Message, Participant


def make_user(phone):
    return User.objects.create_user(phone_number=phone, password="x")


class IdempotentSendTests(TestCase):
    def setUp(self):
        self.me = make_user("+923000095001")
        self.friend = make_user("+923000095002")
        self.room = ChatRoom.objects.create(created_by=self.me, room_type=RoomType.PRIVATE)
        Participant.objects.create(room=self.room, user=self.me)
        Participant.objects.create(room=self.room, user=self.friend)
        self.client = APIClient()
        self.client.force_authenticate(self.me)

    def send(self, client_id="c-1", text="hi"):
        return self.client.post(
            "/api/chat/messages/", {"room": self.room.id, "content": text, "client_message_id": client_id}, format="json"
        )

    def test_retry_returns_the_same_message(self):
        first, second = self.send(), self.send()
        self.assertEqual(first.status_code, 201)
        self.assertIn(second.status_code, (200, 201))
        self.assertEqual(first.data["data"]["id"], second.data["data"]["id"])
        self.assertEqual(Message.objects.filter(room=self.room).count(), 1)

    def test_race_on_the_unique_constraint_returns_the_winner(self):
        """Two workers pass the "already stored?" check at the same moment."""
        winner = Message.objects.create(room=self.room, sender=self.me, content="hi", client_message_id="race")
        calls = {"n": 0}

        def loser_create():
            calls["n"] += 1
            raise IntegrityError("duplicate key value violates unique constraint")

        with mock.patch("apps.chat.idempotency.find_existing", side_effect=[None, winner]):
            result = create_once(self.room.id, self.me, "race", loser_create)
        self.assertEqual(result.pk, winner.pk)
        self.assertEqual(calls["n"], 1)

    def test_voice_note_retry_is_not_stored_twice(self):
        def upload():
            audio = SimpleUploadedFile("v.webm", b"\x1aE\xdf\xa3" + b"0" * 200, content_type="audio/webm")
            return self.client.post(
                "/api/chat/messages/voice/",
                {"room": self.room.id, "audio": audio, "duration": 3, "client_message_id": "voice-1"},
                format="multipart",
            )

        first, second = upload(), upload()
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(Message.objects.filter(room=self.room).count(), 1)


class CursorPaginationTests(TestCase):
    def setUp(self):
        self.me = make_user("+923000096001")
        self.room = ChatRoom.objects.create(created_by=self.me, room_type=RoomType.GROUP, name="G")
        Participant.objects.create(room=self.room, user=self.me)
        Message.objects.bulk_create([Message(room=self.room, sender=self.me, content=f"m{i}") for i in range(25)])
        self.client = APIClient()
        self.client.force_authenticate(self.me)
        self.url = f"/api/chat/rooms/{self.room.id}/messages/"

    def test_walks_the_whole_history_without_gaps_or_repeats(self):
        seen, cursor, pages = [], None, 0
        while True:
            params = {"limit": 10, **({"cursor": cursor} if cursor else {})}
            response = self.client.get(self.url, params)
            self.assertEqual(response.status_code, 200)
            seen = [item["content"] for item in response.data] + seen
            pages += 1
            if response["X-Has-More"] != "true":
                self.assertNotIn("X-Next-Cursor", response)
                break
            cursor = response["X-Next-Cursor"]
        self.assertEqual(pages, 3)
        self.assertEqual(seen, [f"m{i}" for i in range(25)])

    def test_bad_cursor_is_ignored_and_before_still_works(self):
        newest = self.client.get(self.url, {"limit": 5, "cursor": "not-a-cursor"}).data
        self.assertEqual([m["content"] for m in newest], ["m20", "m21", "m22", "m23", "m24"])
        older = self.client.get(self.url, {"limit": 5, "before": newest[0]["id"]}).data
        self.assertEqual([m["content"] for m in older], ["m15", "m16", "m17", "m18", "m19"])


@override_settings(
    MHTALK_TURN_URLS=["turn:turn.example.test:3478?transport=udp"],
    MHTALK_TURN_SECRET="s3cret",
    MHTALK_TURN_TTL_SECONDS=3600,
    MHTALK_TURN_FALLBACK_URLS=["turns:relay.backup.test:443?transport=tcp"],
    MHTALK_TURN_FALLBACK_USERNAME="backup",
    MHTALK_TURN_FALLBACK_PASSWORD="pw",
    MHTALK_TURN_PROBE=True,
)
class TurnFallbackTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(make_user("+923000097001"))

    def urls(self, data):
        return [server["urls"] for server in data["ice_servers"]]

    def test_time_limited_credentials_and_fallback_when_up(self):
        with mock.patch("apps.calls.views.turn_reachable", return_value=True):
            data = self.client.get("/api/calls/ice-servers/").data
        turn = data["ice_servers"][1]
        expires = int(turn["username"].split(":")[0])
        import time

        self.assertAlmostEqual(expires - time.time(), 3600, delta=5)  # time-limited
        self.assertEqual(len(self.urls(data)), 3)  # STUN + ours + fallback
        self.assertTrue(data["turn_ok"])

    def test_dead_turn_server_is_left_out(self):
        with mock.patch("apps.calls.views.turn_reachable", return_value=False):
            data = self.client.get("/api/calls/ice-servers/").data
        self.assertEqual(self.urls(data)[1], ["turns:relay.backup.test:443?transport=tcp"])
        self.assertEqual(len(data["ice_servers"]), 2)
        self.assertFalse(data["turn_ok"])

    def test_probe_is_cached(self):
        from apps.calls.views import turn_reachable

        with mock.patch("socket.create_connection", side_effect=OSError) as connect:
            self.assertFalse(turn_reachable(["turn:turn.example.test:3478"]))
            self.assertFalse(turn_reachable(["turn:turn.example.test:3478"]))
        self.assertEqual(connect.call_count, 1)


class WebSocketIdempotencyTests(TransactionTestCase):
    """A frame re-sent after a reconnect (same client id) is stored once."""

    def setUp(self):
        self.me = make_user("+923000096101")
        self.friend = make_user("+923000096102")
        self.room = ChatRoom.objects.create(created_by=self.me, room_type=RoomType.PRIVATE)
        Participant.objects.create(room=self.room, user=self.me)
        Participant.objects.create(room=self.room, user=self.friend)

    def socket(self, user):
        from channels.testing import WebsocketCommunicator
        from rest_framework_simplejwt.tokens import AccessToken

        from config.asgi import application

        return WebsocketCommunicator(application, f"/ws/chat/{self.room.id}/?token={AccessToken.for_user(user)}")

    async def next_message(self, communicator):
        while True:
            frame = await communicator.receive_json_from(timeout=3)
            if frame.get("type") == "message":
                return frame["message"]

    async def test_resent_frame_is_not_duplicated(self):
        from asgiref.sync import sync_to_async

        sender, receiver = self.socket(self.me), self.socket(self.friend)
        self.assertTrue((await sender.connect())[0])
        self.assertTrue((await receiver.connect())[0])
        frame = {"content": "hello once", "message_type": "TEXT", "client_message_id": "ws-1"}
        await sender.send_json_to(frame)
        first = await self.next_message(receiver)
        await sender.disconnect()
        # Reconnect and send the same frame again (the app didn't see an ack).
        sender = self.socket(self.me)
        await sender.connect()
        await sender.send_json_to(frame)
        ack = await self.next_message(sender)
        self.assertEqual(ack["id"], first["id"])
        # The other person does not get the message a second time.
        extra = []
        while not await receiver.receive_nothing(timeout=0.5):
            extra.append(await receiver.receive_json_from())
        self.assertFalse([item for item in extra if item.get("type") == "message"])
        count = await sync_to_async(Message.objects.filter(room=self.room, content="hello once").count)()
        self.assertEqual(count, 1)
        await sender.disconnect()
        await receiver.disconnect()
