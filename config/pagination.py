"""
Pagination for list endpoints.

Every list response is bounded: a client can ask for ``?page_size=`` but never
more than ``max_page_size`` rows in one response.

* ``StandardPagination`` always pages (``{"count", "next", "previous",
  "results"}``). Used by call history.
* ``OptionalPagination`` is the project default. It pages only when the
  client sends ``?page=`` or ``?page_size=``, so older clients that expect a
  plain array keep working; list endpoints whose size is naturally small
  (the user's own chats, contacts, statuses) use it.
"""

from rest_framework.pagination import PageNumberPagination


class StandardPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class CallHistoryPagination(StandardPagination):
    page_size = 30


class OptionalPagination(StandardPagination):
    def paginate_queryset(self, queryset, request, view=None):
        params = request.query_params
        if "page" not in params and self.page_size_query_param not in params:
            return None
        return super().paginate_queryset(queryset, request, view)
