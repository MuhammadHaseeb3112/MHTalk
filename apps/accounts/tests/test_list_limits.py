"""
12 Dec re-test: contacts must not do N+1 queries, and every list endpoint is
bounded (max_page_size 100 when paged, UNPAGED_MAX rows otherwise).
"""

from unittest import mock

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Contact, User
from config.pagination import OptionalPagination, StandardPagination

URL = "/api/accounts/contacts/"


def make_user(phone):
    return User.objects.create_user(phone_number=phone, password="StrongPass123!")


class ContactListQueryTests(TestCase):
    def setUp(self):
        self.me = make_user("+923000009000")
        self.me.profile.last_seen_privacy = "contacts"
        self.me.profile.save()
        self.client = APIClient()
        # A real JWT, as the app sends it (includes the user lookup).
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.me).access_token}")

    def add_contacts(self, start, count):
        for index in range(start, start + count):
            user = make_user(f"+92300100{index:04d}")
            profile = user.profile
            profile.last_seen_privacy = ("everyone", "contacts", "nobody")[index % 3]
            profile.photo_privacy = ("everyone", "contacts", "nobody")[(index + 1) % 3]
            profile.about_privacy = "contacts"
            profile.save()
            Contact.objects.create(owner=self.me, contact_user=user, name=f"Friend {index}")
            if index % 2:
                Contact.objects.create(owner=user, contact_user=self.me, name="Me")

    def count_queries(self):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        return len(captured.captured_queries), response

    def test_query_count_does_not_grow_with_contacts(self):
        self.add_contacts(0, 3)
        few, _ = self.count_queries()
        self.add_contacts(3, 60)
        many, response = self.count_queries()
        self.assertEqual(len(response.data), 63)
        self.assertEqual(few, many)  # no N+1
        self.assertLessEqual(many, 5)


class ListBoundsTests(TestCase):
    def setUp(self):
        self.me = make_user("+923000009100")
        self.client = APIClient()
        self.client.force_authenticate(self.me)
        for index in range(12):
            Contact.objects.create(owner=self.me, contact_user=make_user(f"+92300200{index:04d}"), name=f"C{index:02d}")

    def test_paged_contacts_respect_max_page_size(self):
        data = self.client.get(URL, {"page_size": 5000}).data
        self.assertEqual(data["count"], 12)
        self.assertEqual(len(data["results"]), 12)
        with mock.patch.object(OptionalPagination, "max_page_size", 5):
            data = self.client.get(URL, {"page_size": 5000}).data
        self.assertEqual(len(data["results"]), 5)
        self.assertIsNotNone(data["next"])

    def test_unpaged_list_is_still_capped(self):
        response = self.client.get(URL)
        self.assertIsInstance(response.data, list)  # old clients: plain array
        self.assertNotIn("X-Truncated", response)
        with mock.patch.object(OptionalPagination, "unpaged_max", 10):
            response = self.client.get(URL)
        self.assertEqual(len(response.data), 10)
        self.assertEqual(response["X-Truncated"], "true")

    def test_every_paginator_has_max_page_size(self):
        from django.conf import settings

        self.assertEqual(settings.REST_FRAMEWORK["DEFAULT_PAGINATION_CLASS"], "config.pagination.OptionalPagination")
        self.assertEqual(StandardPagination.max_page_size, 100)
        self.assertEqual(OptionalPagination.unpaged_max, 1000)
