"""
No N+1 queries on any list endpoint: the number of SQL queries must not grow
with the number of chats, messages, contacts, statuses or calls.

Each endpoint is measured with a small data set, then again after a lot more
data was added; the two counts must be identical.
"""

from datetime import timedelta

from django.core.files.base import ContentFile
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Contact, User
from apps.calls.choices import CallStatus, CallType
from apps.calls.models import Call, CallParticipant
from apps.chat.choices import RoomType
from apps.chat.models import (
    Attachment,
    BlockedUser,
    ChatRoom,
    Message,
    MessageReceipt,
    Participant,
    Reaction,
    StarredMessage,
)
from apps.status.choices import StatusType, StatusVisibility
from apps.status.models import Status, StatusView

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)

ENDPOINTS = [
    "/api/chat/rooms/",
    "/api/chat/rooms/{room}/",
    "/api/chat/rooms/{room}/info/",
    "/api/chat/rooms/{room}/messages/",
    "/api/chat/rooms/{room}/messages/search/?q=hello",
    "/api/chat/rooms/{room}/media/",
    "/api/chat/rooms/{room}/media/?kind=docs",
    "/api/chat/rooms/{room}/pinned/",
    "/api/chat/media/",
    "/api/chat/messages/starred/",
    "/api/chat/messages/search/?q=hello",
    "/api/chat/users/blocked/",
    "/api/accounts/contacts/",
    "/api/accounts/contacts/?page=1",
    "/api/accounts/users/{friend}/common-groups/",
    "/api/status/contacts/",
    "/api/status/me/",
    "/api/status/{my_status}/viewers/",
    "/api/calls/history/",
    "/api/calls/missed/",
    "/api/calls/active/",
    "/api/calls/current/",
]


class ListEndpointQueryCountTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user(phone_number="+923000060000", password="x")
        self.client = APIClient()
        self.client.force_authenticate(self.me)
        self.counter = 0
        self.first_room = None
        self.friend = None
        self.my_status = Status.objects.create(
            user=self.me,
            status_type=StatusType.TEXT,
            content="mine",
            visibility=StatusVisibility.EVERYONE,
            expires_at=timezone.now() + timedelta(hours=20),
        )

    def user(self):
        self.counter += 1
        user = User.objects.create_user(phone_number=f"+92300007{self.counter:04d}", password="x")
        return user

    def grow(self, n):
        """Add n of everything: group chats, private chats, messages with
        attachments/reactions/stars/receipts, contacts, statuses, calls."""
        for _ in range(n):
            friend, other = self.user(), self.user()
            self.friend = self.friend or friend
            Contact.objects.create(owner=self.me, contact_user=friend, name=f"Friend {self.counter}")
            Contact.objects.create(owner=friend, contact_user=self.me, name="Me")
            for room_type in (RoomType.GROUP, RoomType.PRIVATE):
                room = ChatRoom.objects.create(created_by=self.me, room_type=room_type, name="Group")
                self.first_room = self.first_room or room
                Participant.objects.create(room=room, user=self.me, is_admin=True)
                Participant.objects.create(room=room, user=friend)
                if room_type == RoomType.GROUP:
                    Participant.objects.create(room=room, user=other)
                for index in range(3):
                    sender = (self.me, friend)[index % 2]
                    message = Message.objects.create(
                        room=room, sender=sender, content=f"hello https://example.com/{index}", is_pinned=index == 0
                    )
                    Attachment.objects.create(
                        message=message,
                        file=ContentFile(PNG, name="p.png"),
                        file_name="p.png",
                        mime_type="image/png" if index else "application/pdf",
                    )
                    Reaction.objects.create(message=message, user=friend, emoji="👍")
                    StarredMessage.objects.create(message=message, user=self.me)
                    MessageReceipt.objects.create(message=message, recipient=friend)
                call = Call.objects.create(
                    room=room, caller=friend, call_type=CallType.AUDIO, status=CallStatus.MISSED
                )
                CallParticipant.objects.create(call=call, user=self.me)
                CallParticipant.objects.create(call=call, user=friend)
            # The first group also gets a new member and more messages with
            # attachments, reactions, stars and receipts each round.
            Participant.objects.get_or_create(room=self.first_room, user=friend)
            for index in range(3):
                message = Message.objects.create(
                    room=self.first_room, sender=friend, content=f"hello again {index}", is_pinned=index == 0
                )
                Attachment.objects.create(
                    message=message,
                    file=ContentFile(PNG, name="q.png"),
                    file_name="q.png",
                    mime_type="image/png" if index else "application/pdf",
                )
                Reaction.objects.create(message=message, user=self.me, emoji="❤️")
                StarredMessage.objects.create(message=message, user=self.me)
                MessageReceipt.objects.create(message=message, recipient=self.me)
            Status.objects.create(
                user=friend,
                status_type=StatusType.TEXT,
                content="hi",
                visibility=StatusVisibility.CONTACTS,
                expires_at=timezone.now() + timedelta(hours=20),
            )
            StatusView.objects.create(status=self.my_status, viewer=friend)
            BlockedUser.objects.create(blocked_by=self.me, blocked_user=self.user())

    def measure(self):
        counts = {}
        for template in ENDPOINTS:
            url = template.format(room=self.first_room.id, friend=self.friend.id, my_status=self.my_status.id)
            with CaptureQueriesContext(connection) as captured:
                response = self.client.get(url)
            self.assertEqual(response.status_code, 200, f"{url}: {response.status_code}")
            counts[template] = len(captured.captured_queries)
        return counts

    def test_no_query_grows_with_data(self):
        self.grow(2)
        small = self.measure()
        self.grow(8)
        large = self.measure()
        grew = {url: (small[url], large[url]) for url in ENDPOINTS if large[url] != small[url]}
        self.assertEqual(grew, {}, f"N+1 queries (small, large): {grew}")
