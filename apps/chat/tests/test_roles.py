"""Group roles: only admins manage members and other admins."""

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.chat.choices import RoomType
from apps.chat.models import ChatRoom, Participant


class GroupRoleTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(phone_number="+923000099001", password="x")
        self.member = User.objects.create_user(phone_number="+923000099002", password="x")
        self.other = User.objects.create_user(phone_number="+923000099003", password="x")
        self.room = ChatRoom.objects.create(created_by=self.admin, room_type=RoomType.GROUP, name="Team")
        Participant.objects.create(room=self.room, user=self.admin, is_admin=True)
        Participant.objects.create(room=self.room, user=self.member)
        Participant.objects.create(room=self.room, user=self.other)

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def promote(self, client, user, value=True):
        return client.patch(
            f"/api/chat/rooms/{self.room.id}/participants/{user.id}/admin/", {"is_admin": value}, format="json"
        )

    def remove(self, client, user):
        return client.delete(f"/api/chat/rooms/{self.room.id}/participants/{user.id}/")

    def test_member_cannot_promote_or_remove(self):
        member = self.as_user(self.member)
        self.assertEqual(self.promote(member, self.other).status_code, 403)
        self.assertEqual(self.remove(member, self.other).status_code, 403)
        self.assertTrue(Participant.objects.filter(room=self.room, user=self.other).exists())
        self.assertFalse(Participant.objects.get(room=self.room, user=self.other).is_admin)

    def test_admin_can_promote_then_new_admin_can_remove(self):
        admin = self.as_user(self.admin)
        self.assertEqual(self.promote(admin, self.member).status_code, 200)
        self.assertTrue(Participant.objects.get(room=self.room, user=self.member).is_admin)
        new_admin = self.as_user(self.member)
        self.assertIn(self.remove(new_admin, self.other).status_code, (200, 204))
        self.assertFalse(Participant.objects.filter(room=self.room, user=self.other).exists())

    def test_demoted_admin_loses_the_right(self):
        admin = self.as_user(self.admin)
        self.promote(admin, self.member)
        self.promote(admin, self.member, value=False)
        self.assertEqual(self.remove(self.as_user(self.member), self.other).status_code, 403)

    def test_outsider_gets_403_not_404(self):
        outsider = User.objects.create_user(phone_number="+923000099009", password="x")
        self.assertEqual(self.promote(self.as_user(outsider), self.member).status_code, 403)
