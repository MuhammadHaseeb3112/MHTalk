"""
Security audit (12 Dec 2026): every room / message / call / status endpoint
answers 404 when the object does not exist and 403 when it exists but the
caller is not a participant (never a 200 with an empty list).
"""

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.calls.models import Call, CallParticipant
from apps.chat.choices import RoomType
from apps.chat.models import ChatRoom, Message, Participant
from apps.status.choices import StatusType, StatusVisibility
from apps.status.models import Status

MISSING = 987654


def make_user(phone):
    return User.objects.create_user(phone_number=phone, password="StrongPass123!")


def as_user(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


class RoomAndMessageMembershipTests(TestCase):
    def setUp(self):
        self.alice = make_user("+923000007001")
        self.bob = make_user("+923000007002")
        self.eve = make_user("+923000007009")  # outsider
        self.group = ChatRoom.objects.create(created_by=self.alice, room_type=RoomType.GROUP, name="Team")
        Participant.objects.create(room=self.group, user=self.alice, is_admin=True)
        Participant.objects.create(room=self.group, user=self.bob)
        self.message = Message.objects.create(room=self.group, sender=self.alice, content="hello")
        self.outsider = as_user(self.eve)
        self.member = as_user(self.bob)

    # (method, url template, body) - {room} / {message} / {user} are filled in.
    ROOM_ENDPOINTS = [
        ("get", "/api/chat/rooms/{room}/", None),
        ("get", "/api/chat/rooms/{room}/info/", None),
        ("get", "/api/chat/rooms/{room}/messages/", None),
        ("get", "/api/chat/rooms/{room}/messages/search/?q=hello", None),
        ("get", "/api/chat/rooms/{room}/media/", None),
        ("get", "/api/chat/rooms/{room}/pinned/", None),
        ("post", "/api/chat/rooms/{room}/read/", {}),
        ("post", "/api/chat/rooms/{room}/clear/", {}),
        ("delete", "/api/chat/rooms/{room}/delete/", None),
        ("post", "/api/chat/rooms/{room}/disappearing/", {"duration": 86400}),
        ("get", "/api/chat/rooms/{room}/permissions/", None),
        ("get", "/api/chat/rooms/{room}/invite-link/", None),
        ("post", "/api/chat/rooms/{room}/invite-link/reset/", {}),
        ("post", "/api/chat/rooms/{room}/leave/", {}),
        ("delete", "/api/chat/rooms/{room}/participants/{user}/", None),
        ("patch", "/api/chat/rooms/{room}/participants/{user}/admin/", {"is_admin": True}),
        ("post", "/api/chat/messages/", {"room": "{room}", "content": "hi"}),
        ("post", "/api/chat/rooms/mute/", {"room": "{room}", "duration": "8h"}),
        ("post", "/api/chat/rooms/archive/", {"room": "{room}", "is_archived": True}),
        ("post", "/api/chat/rooms/pin/", {"room": "{room}", "is_pinned": True}),
        ("post", "/api/chat/rooms/favorite/", {"room": "{room}", "is_favorite": True}),
        ("post", "/api/chat/messages/delete-for-everyone/", {"room": "{room}", "messages": [1]}),
    ]

    MESSAGE_ENDPOINTS = [
        ("get", "/api/chat/messages/{message}/info/", None),
        ("patch", "/api/chat/messages/{message}/", {"content": "edited"}),
        ("delete", "/api/chat/messages/{message}/delete/", None),
        ("post", "/api/chat/messages/{message}/poll/vote/", {"option_ids": [1]}),
        ("post", "/api/chat/messages/{message}/live-location/", {"stop": True}),
        ("get", "/api/chat/messages/{message}/view-once/", None),
        ("post", "/api/chat/messages/react/", {"message": "{message}", "emoji": "👍"}),
        ("post", "/api/chat/messages/pin/", {"message": "{message}"}),
        ("post", "/api/chat/messages/star/", {"message": "{message}"}),
        ("post", "/api/chat/messages/delete-for-me/", {"message": "{message}"}),
        ("post", "/api/chat/messages/forward/", {"message": "{message}", "room": "{room}"}),
    ]

    def call(self, client, method, template, body, room, message):
        def fill(value):
            if isinstance(value, str):
                return (
                    value.replace("{room}", str(room))
                    .replace("{message}", str(message))
                    .replace("{user}", str(self.bob.id))
                )
            return value

        url = fill(template)
        data = {key: fill(value) for key, value in (body or {}).items()} if body is not None else None
        for key, value in list((data or {}).items()):
            if isinstance(value, str) and value.isdigit() and key in ("room", "message"):
                data[key] = int(value)
        return getattr(client, method)(url, data, format="json")

    def check(self, endpoints, missing_room, missing_message):
        for method, template, body in endpoints:
            with self.subTest(endpoint=f"{method.upper()} {template}", case="missing"):
                response = self.call(self.outsider, method, template, body, missing_room, missing_message)
                self.assertEqual(response.status_code, 404, response.data)
            with self.subTest(endpoint=f"{method.upper()} {template}", case="outsider"):
                response = self.call(self.outsider, method, template, body, self.group.id, self.message.id)
                self.assertEqual(response.status_code, 403, response.data)

    def test_room_endpoints(self):
        self.check(self.ROOM_ENDPOINTS, MISSING, self.message.id)

    def test_message_endpoints(self):
        # A missing message inside a real room the outsider is not in: 404 first.
        self.check(self.MESSAGE_ENDPOINTS, self.group.id, MISSING)

    def test_messages_list_is_never_an_empty_200(self):
        self.assertEqual(self.outsider.get(f"/api/chat/rooms/{MISSING}/messages/").status_code, 404)
        self.assertEqual(self.outsider.get(f"/api/chat/rooms/{self.group.id}/messages/").status_code, 403)
        response = self.member.get(f"/api/chat/rooms/{self.group.id}/messages/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.data], [self.message.id])

    def test_deleted_group_is_404_for_members_too(self):
        ChatRoom.objects.filter(pk=self.group.pk).update(is_active=False)
        self.assertEqual(self.member.get(f"/api/chat/rooms/{self.group.id}/messages/").status_code, 404)

    def test_message_list_is_bounded(self):
        Message.objects.bulk_create(
            [Message(room=self.group, sender=self.alice, content=f"m{index}") for index in range(230)]
        )
        response = self.member.get(f"/api/chat/rooms/{self.group.id}/messages/")
        self.assertEqual(len(response.data), 200)
        response = self.member.get(f"/api/chat/rooms/{self.group.id}/messages/?limit=5000")
        self.assertEqual(len(response.data), 200)


class CallMembershipTests(TestCase):
    def setUp(self):
        self.alice = make_user("+923000007101")
        self.bob = make_user("+923000007102")
        self.eve = make_user("+923000007109")
        self.room = ChatRoom.objects.create(created_by=self.alice, room_type=RoomType.PRIVATE)
        Participant.objects.create(room=self.room, user=self.alice)
        Participant.objects.create(room=self.room, user=self.bob)
        self.call_obj = Call.objects.create(room=self.room, caller=self.alice, call_type="AUDIO", status="ONGOING")
        CallParticipant.objects.create(call=self.call_obj, user=self.alice)
        CallParticipant.objects.create(call=self.call_obj, user=self.bob)

    def test_call_actions(self):
        outsider = as_user(self.eve)
        for action in ("accept", "reject", "end", "hold", "resume"):
            with self.subTest(action=action):
                self.assertEqual(outsider.post(f"/api/calls/{MISSING}/{action}/").status_code, 404)
                self.assertEqual(outsider.post(f"/api/calls/{self.call_obj.id}/{action}/").status_code, 403)

    def test_start_call(self):
        outsider = as_user(self.eve)
        self.assertEqual(outsider.post("/api/calls/start/", {"room": MISSING, "call_type": "AUDIO"}).status_code, 404)
        self.assertEqual(outsider.post("/api/calls/start/", {"room": self.room.id, "call_type": "AUDIO"}).status_code, 403)

    def test_history_is_paginated_and_private(self):
        for _ in range(40):
            call = Call.objects.create(room=self.room, caller=self.alice, call_type="AUDIO", status="ENDED")
            CallParticipant.objects.create(call=call, user=self.alice)
        client = as_user(self.alice)
        first = client.get("/api/calls/history/").data
        self.assertEqual(first["count"], 41)
        self.assertEqual(len(first["results"]), 30)
        self.assertIsNotNone(first["next"])
        second = client.get("/api/calls/history/?page=2").data
        self.assertEqual(len(second["results"]), 11)
        self.assertIsNone(second["next"])
        # page_size is capped at max_page_size (100).
        self.assertEqual(len(client.get("/api/calls/history/?page_size=1000").data["results"]), 41)
        self.assertEqual(client.get("/api/calls/history/?page_size=1000").data["count"], 41)
        self.assertEqual(as_user(self.eve).get("/api/calls/history/").data["count"], 0)

    def test_page_size_cap(self):
        from config.pagination import CallHistoryPagination, OptionalPagination, StandardPagination

        for paginator in (StandardPagination, CallHistoryPagination, OptionalPagination):
            self.assertEqual(paginator.max_page_size, 100)


class StatusOwnershipTests(TestCase):
    def setUp(self):
        self.owner = make_user("+923000007201")
        self.eve = make_user("+923000007209")
        self.status_obj = Status.objects.create(
            user=self.owner, status_type=StatusType.TEXT, content="mine", visibility=StatusVisibility.CONTACTS
        )

    def test_owner_only_actions(self):
        outsider = as_user(self.eve)
        cases = [
            ("delete", "/api/status/{pk}/delete/", None),
            ("get", "/api/status/{pk}/viewers/", None),
            ("post", "/api/status/{pk}/privacy/", {"visibility": "everyone"}),
        ]
        for method, template, body in cases:
            with self.subTest(endpoint=template):
                missing = getattr(outsider, method)(template.format(pk=MISSING), body, format="json")
                self.assertEqual(missing.status_code, 404)
                other = getattr(outsider, method)(template.format(pk=self.status_obj.id), body, format="json")
                self.assertEqual(other.status_code, 403)
        self.assertEqual(as_user(self.owner).get(f"/api/status/{self.status_obj.id}/viewers/").status_code, 200)

    def test_invisible_status_cannot_be_viewed_or_reacted(self):
        outsider = as_user(self.eve)
        self.assertEqual(outsider.post(f"/api/status/{MISSING}/view/").status_code, 404)
        self.assertEqual(outsider.post(f"/api/status/{self.status_obj.id}/view/").status_code, 403)
        self.assertEqual(outsider.post(f"/api/status/{MISSING}/react/", {"emoji": "👍"}).status_code, 404)
        self.assertEqual(outsider.post(f"/api/status/{self.status_obj.id}/react/", {"emoji": "👍"}).status_code, 403)
