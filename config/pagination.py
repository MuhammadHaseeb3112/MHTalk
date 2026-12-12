"""
Pagination for list endpoints.

Every list response is bounded: a client can ask for ``?page_size=`` but never
more than ``max_page_size`` rows in one response.

* ``StandardPagination`` always pages (``{"count", "next", "previous",
  "results"}``). Used by call history.
* ``OptionalPagination`` is the project default. It pages only when the
  client sends ``?page=`` or ``?page_size=``, so older clients that expect a
  plain array keep working. Without those parameters the array is still
  capped at ``UNPAGED_MAX`` rows (``X-Truncated: true`` when it was cut), so
  no list endpoint can return an unbounded response.
"""

from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

# Hard ceiling for any list returned without ?page= (contacts, chats, statuses...).
UNPAGED_MAX = 1000


class StandardPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class CallHistoryPagination(StandardPagination):
    page_size = 30


class OptionalPagination(StandardPagination):
    unpaged_max = UNPAGED_MAX

    def paginate_queryset(self, queryset, request, view=None):
        params = request.query_params
        self._unpaged = "page" not in params and self.page_size_query_param not in params
        if self._unpaged:
            rows = list(queryset[: self.unpaged_max + 1])
            self._truncated = len(rows) > self.unpaged_max
            return rows[: self.unpaged_max]
        return super().paginate_queryset(queryset, request, view)

    def get_paginated_response(self, data):
        if getattr(self, "_unpaged", False):
            # Same plain array older clients expect, just bounded.
            headers = {"X-Truncated": "true"} if self._truncated else {}
            return Response(data, headers=headers)
        return super().get_paginated_response(data)

    def get_paginated_response_schema(self, schema):
        return schema
